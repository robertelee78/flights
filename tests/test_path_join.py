"""Synthetic, independent reference sets for the dated physical-path join."""
from datetime import datetime
import itertools
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import unittest
from unittest.mock import patch

from flights.path_join import Graph
from flights.routes import RouteError


TRIP = dict(origin='AAA', destination='DDD', outbound='2030-05-01', return_date='2030-05-10')


def leg(ref, origin, destination, departure, arrival, **extra):
    number = ''.join(character for character in ref if character.isdigit()) or '1'
    item = dict(id=ref, source='schedule', origin=origin, destination=destination,
                date=departure[:10], departure=departure, arrival=arrival,
                operating='XX' + number[-4:], marketed=[], stops=0)
    return dict(item, **extra)


def lead(refs, direction='outbound', source='independent'):
    return dict(direction=direction, source=source, segments=refs)


def raw_map(graph):
    return {observation['id']: ref for ref, flight in graph.flights.items()
            for observation in flight['observations']}


def collect(graph, size=17, cursor=None):
    rows = []
    for _ in range(100000):
        page, cursor = graph.walk(cursor, size)
        rows.extend(page)
        if cursor is None:
            return rows
        cursor = json.loads(json.dumps(cursor))
    raise AssertionError('Path traversal did not finish')


def projected(graph, rows):
    primary = {ref: min(observation['id'] for observation in flight['observations'])
               for ref, flight in graph.flights.items()}
    return {(row['direction'], tuple(primary[ref] for ref in row['segments'])):
            (row['state'], tuple(row['reasons'])) for row in rows}


def reference(trip, observations):
    """Tiny exhaustive oracle; intentionally does not use the production join.

    Fully observed, alias-free test graphs only. Cartesian brute force here is
    small and deliberately independent of the indexed traversal under test.
    """
    result = set()
    directions = [('outbound', trip['origin'], trip['destination'], trip['outbound'])]
    if trip['return_date'] is not None:
        directions.append(('return', trip['destination'], trip['origin'], trip['return_date']))
    for direction, start, end, day in directions:
        for count in (1, 2, 3):
            for path in itertools.product(observations, repeat=count):
                if path[0]['origin'] != start or path[-1]['destination'] != end or path[0]['date'] != day:
                    continue
                if any(a['destination'] != b['origin'] for a, b in zip(path, path[1:])):
                    continue
                airports = [start] + [item['destination'] for item in path]
                if len(set(airports)) != len(airports):
                    continue
                valid = True
                for first, onward in zip(path, path[1:]):
                    arrival = datetime.fromisoformat(first['arrival'].replace('Z', '+00:00'))
                    departure = datetime.fromisoformat(onward['departure'].replace('Z', '+00:00'))
                    if first['arrival'].endswith('Z'):
                        arrival = arrival.astimezone(departure.tzinfo)
                    if not 0 <= (departure.date() - arrival.date()).days <= 1:
                        valid = False
                if valid:
                    result.add((direction, tuple(item['id'] for item in path)))
    return result


class PathJoin(unittest.TestCase):
    def test_complete_directed_reference_hidden_carriers_and_mixed_bridges(self):
        segments = [
            leg('direct1', 'AAA', 'DDD', '2030-05-01T05:00Z', '2030-05-01T07:00Z'),
            leg('first2', 'AAA', 'BBB', '2030-05-01T06:00Z', '2030-05-01T08:00Z'),
            leg('hidden3', 'AAA', 'BBB', '2030-05-01T06:15Z', '2030-05-01T08:15Z', operating='ZZ99'),
            leg('last4', 'BBB', 'DDD', '2030-05-01T12:00Z', '2030-05-01T14:00Z'),
            leg('bridge5', 'BBB', 'CCC', '2030-05-01T09:00Z', '2030-05-01T10:00Z', operating='YY10'),
            leg('last6', 'CCC', 'DDD', '2030-05-01T11:00Z', '2030-05-01T13:00Z', operating='WW20'),
            leg('unrelated7', 'EEE', 'DDD', '2030-05-01T12:00Z', '2030-05-01T13:00Z'),
            leg('reverse8', 'CCC', 'BBB', '2030-05-01T09:00Z', '2030-05-01T10:00Z'),
            leg('return9', 'DDD', 'AAA', '2030-05-10T08:00Z', '2030-05-10T10:00Z'),
            leg('return10', 'DDD', 'EEE', '2030-05-10T08:00Z', '2030-05-10T10:00Z'),
            leg('return11', 'EEE', 'AAA', '2030-05-10T11:00Z', '2030-05-10T13:00Z'),
            leg('return12', 'EEE', 'FFF', '2030-05-10T11:00Z', '2030-05-10T12:00Z'),
            leg('return13', 'FFF', 'AAA', '2030-05-10T13:00Z', '2030-05-10T14:00Z'),
        ]
        graph = Graph(TRIP, segments, [])
        rows = collect(graph, 2)
        actual = projected(graph, rows)
        self.assertEqual(set(actual), reference(TRIP, segments))
        self.assertEqual(len(actual), len(rows))
        self.assertTrue(all(value == ('candidate', ()) for value in actual.values()))
        self.assertIn(('outbound', ('hidden3', 'bridge5', 'last6')), actual)
        self.assertNotIn(('return', ('last6', 'bridge5', 'first2')), actual)
        self.assertIn(('return', ('return10', 'return12', 'return13')), actual)
        self.assertTrue(all(row['connections'] == len(row['segments']) - 1 for row in rows))
        self.assertTrue(all(set(row) == {'id', 'direction', 'segments', 'connections', 'state', 'reasons', 'through'}
                            for row in rows))
        for row in rows:
            self.assertRegex(row['id'], r'^path-[0-9a-f]{32,64}$')

    def test_independent_exhaustive_reference_with_cycles_and_arbitrary_chronology(self):
        airports = ('AAA', 'BBB', 'CCC', 'DDD', 'EEE')
        for seed in range(5):
            generator = random.Random(seed)
            segments = []
            for index in range(18):
                origin, destination = generator.sample(airports, 2)
                day = generator.choice(('2030-05-01', '2030-05-02', '2030-05-10'))
                hour = generator.randrange(1, 20)
                segments.append(leg('r' + str(index), origin, destination,
                                    f'{day}T{hour:02d}:00Z', f'{day}T{hour + 1:02d}:00Z'))
            graph = Graph(TRIP, segments, [])
            rows = collect(graph, seed + 1)
            actual = projected(graph, rows)
            self.assertEqual(set(actual), reference(TRIP, segments))
            self.assertEqual(len(actual), len(rows))
            observations = {item['id']: item for item in segments}
            for (_, refs), (state, reasons) in actual.items():
                path = [observations[ref] for ref in refs]
                backwards = any(datetime.fromisoformat(b['departure']) <= datetime.fromisoformat(a['arrival'])
                                for a, b in zip(path, path[1:]))
                self.assertEqual(state, 'rejected' if backwards else 'candidate')
                self.assertEqual(reasons, ('onward-not-after-arrival',) if backwards else ())

    def test_large_exact_reference_pagination_reloads_and_no_truncation(self):
        # An independently constructed reference bigger than the old observation,
        # route-count, and serialized-response caps. No through lead defines it.
        groups = {}
        specs = [
            ('a', 8, 'AAA', 'BBB', '2030-05-01T05:00Z', '2030-05-01T06:00Z'),
            ('b', 8, 'BBB', 'CCC', '2030-05-01T07:00Z', '2030-05-01T08:00Z'),
            ('c', 24, 'CCC', 'DDD', '2030-05-01T09:00Z', '2030-05-01T10:00Z'),
            ('d', 40, 'BBB', 'DDD', '2030-05-01T08:00Z', '2030-05-01T10:00Z'),
            ('e', 35, 'AAA', 'DDD', '2030-05-01T08:00Z', '2030-05-01T10:00Z'),
            ('f', 5, 'DDD', 'EEE', '2030-05-10T08:00Z', '2030-05-10T10:00Z'),
            ('g', 24, 'EEE', 'AAA', '2030-05-10T11:00Z', '2030-05-10T13:00Z'),
            ('z', 410, 'RRR', 'SSS', '2030-05-10T11:00Z', '2030-05-10T13:00Z'),
        ]
        segments = []
        for prefix, count, origin, destination, departure, arrival in specs:
            groups[prefix] = [prefix + str(index) for index in range(count)]
            segments.extend(leg(ref, origin, destination, departure, arrival, operating='XX' + str(index + 1))
                            for index, ref in enumerate(groups[prefix]))
        expected = {('outbound', (ref,)) for ref in groups['e']}
        expected.update(('outbound', refs) for refs in itertools.product(groups['a'], groups['d']))
        expected.update(('outbound', refs) for refs in itertools.product(groups['a'], groups['b'], groups['c']))
        expected.update(('return', refs) for refs in itertools.product(groups['f'], groups['g']))
        graph = Graph(TRIP, segments, [])
        cursor, rows, pages = None, [], 0
        while True:
            page, cursor = graph.walk(cursor, 23)
            self.assertLessEqual(len(page), 23)
            rows.extend(page)
            pages += 1
            if cursor is None:
                break
            cursor = json.loads(json.dumps(cursor))
            self.assertLess(len(json.dumps(cursor)), 1000)
            if pages % 19 == 0:
                reordered = list(reversed(segments))
                graph = Graph(dict(TRIP), reordered, [])
        self.assertGreater(pages, 40)
        self.assertGreater(len(json.dumps(rows)), 240000)
        self.assertEqual(set(projected(graph, rows)), expected)
        self.assertEqual(len(rows), len(expected))
        self.assertTrue(all(row['state'] == 'candidate' for row in rows))

    def test_day_window_overnight_offsets_and_seasonal_exceptions(self):
        segments = [
            leg('first1', 'AAA', 'BBB', '2030-05-01T22:00-07:00', '2030-05-03T04:00+14:00'),
            leg('same2', 'BBB', 'DDD', '2030-05-03T06:00+14:00', '2030-05-03T08:00+14:00'),
            leg('next3', 'BBB', 'DDD', '2030-05-04T06:00+14:00', '2030-05-04T08:00+14:00'),
            leg('late4', 'BBB', 'DDD', '2030-05-05T06:00+14:00', '2030-05-05T08:00+14:00'),
            leg('early5', 'BBB', 'DDD', '2030-05-02T06:00+14:00', '2030-05-02T08:00+14:00'),
            leg('before6', 'BBB', 'DDD', '2030-05-03T03:00+14:00', '2030-05-03T05:00+14:00'),
            leg('return7', 'DDD', 'AAA', '2030-05-10T08:00Z', '2030-05-10T09:00Z'),
            # Advertised nearby days do not invent service on the actual anchor.
            leg('season8', 'AAA', 'DDD', '2030-04-30T08:00Z', '2030-04-30T09:00Z'),
            leg('exception9', 'AAA', 'DDD', '2030-05-02T08:00Z', '2030-05-02T09:00Z'),
            leg('wrong10', 'BBB', 'DDD', '2030-05-10T08:00Z', '2030-05-10T09:00Z'),
        ]
        graph = Graph(TRIP, segments, [lead(['first1', 'late4'])])
        actual = projected(graph, collect(graph, 1))
        self.assertEqual(set(actual), reference(TRIP, segments) | {('outbound', ('first1', 'late4'))})
        self.assertEqual(actual['outbound', ('first1', 'same2')], ('candidate', ()))
        self.assertEqual(actual['outbound', ('first1', 'next3')], ('candidate', ()))
        self.assertEqual(actual['outbound', ('first1', 'before6')], ('rejected', ('onward-not-after-arrival',)))
        self.assertEqual(actual['outbound', ('first1', 'late4')], ('rejected', ('outside-onward-window',)))
        self.assertNotIn(('outbound', ('first1', 'wrong10')), actual)

    def test_utc_arrival_local_date_conversion_and_daylight_offset_changes(self):
        segments = [
            leg('utc1', 'AAA', 'BBB', '2030-05-01T00:00Z', '2030-05-01T23:30Z'),
            leg('east2', 'BBB', 'DDD', '2030-05-02T03:00+02:00', '2030-05-02T05:00+02:00'),
            leg('east3', 'BBB', 'DDD', '2030-05-03T03:00+02:00', '2030-05-03T05:00+02:00'),
            leg('west4', 'BBB', 'DDD', '2030-04-30T23:00-12:00', '2030-05-01T01:00-12:00'),
            leg('west5', 'BBB', 'DDD', '2030-05-01T13:00-12:00', '2030-05-01T15:00-12:00'),
            leg('far6', 'BBB', 'DDD', '2030-05-04T03:00+14:00', '2030-05-04T05:00+14:00'),
            leg('dst7', 'AAA', 'CCC', '2030-05-01T04:00Z', '2030-05-01T23:30+01:00'),
            leg('dst8', 'CCC', 'DDD', '2030-05-02T02:00+02:00', '2030-05-02T04:00+02:00'),
        ]
        graph = Graph(TRIP, segments, [])
        actual = projected(graph, collect(graph))
        self.assertEqual(set(actual), reference(TRIP, segments))
        self.assertEqual(actual['outbound', ('utc1', 'east3')], ('candidate', ()))
        self.assertEqual(actual['outbound', ('utc1', 'west5')], ('candidate', ()))
        self.assertEqual(actual['outbound', ('dst7', 'dst8')], ('candidate', ()))
        self.assertNotIn(('outbound', ('utc1', 'far6')), actual)

    def test_explicit_invalid_paths_retained_and_alias_through_union(self):
        segments = [
            leg('a1', 'AAA', 'BBB', '2030-05-01T05:00Z', '2030-05-01T06:00Z'),
            leg('a2', 'BBB', 'CCC', '2030-05-01T07:00Z', '2030-05-01T08:00Z'),
            leg('a3', 'CCC', 'DDD', '2030-05-01T09:00Z', '2030-05-01T10:00Z'),
            leg('swap4', 'EEE', 'DDD', '2030-05-01T07:00Z', '2030-05-01T08:00Z'),
            leg('cycle5', 'BBB', 'AAA', '2030-05-01T07:00Z', '2030-05-01T08:00Z'),
            leg('direct6', 'AAA', 'DDD', '2030-05-01T09:00Z', '2030-05-01T10:00Z'),
            leg('three7', 'CCC', 'EEE', '2030-05-01T09:00Z', '2030-05-01T10:00Z'),
            leg('three8', 'EEE', 'DDD', '2030-05-01T11:00Z', '2030-05-01T12:00Z'),
            leg('technical9', 'AAA', 'DDD', '2030-05-01T09:00Z', '2030-05-01T10:00Z', stops=1),
            leg('wrong10', 'AAA', 'DDD', '2030-05-02T09:00Z', '2030-05-02T10:00Z'),
        ]
        segments.append(dict(segments[0], id='alias11', source='overflow', marketed=['YY999']))
        through = [lead(['a1', 'a2', 'a3']), lead(['alias11', 'a2', 'a3'], source='other'),
                   lead(['a1', 'swap4']), lead(['a1', 'cycle5', 'direct6']),
                   lead(['a1', 'a2', 'three7', 'three8']), lead(['wrong10']),
                   lead(['a2', 'a3'])]
        graph = Graph(TRIP, segments, through)
        rows = collect(graph, 3)
        actual = projected(graph, rows)
        self.assertEqual(actual['outbound', ('a1', 'a2', 'a3')], ('candidate', ()))
        self.assertIn('airport-change', actual['outbound', ('a1', 'swap4')][1])
        self.assertIn('cycle', actual['outbound', ('a1', 'cycle5', 'direct6')][1])
        self.assertIn('extra-connection', actual['outbound', ('a1', 'a2', 'three7', 'three8')][1])
        self.assertIn('technical-stop', actual['outbound', ('technical9',)][1])
        self.assertIn('wrong-departure-day', actual['outbound', ('wrong10',)][1])
        self.assertIn('wrong-endpoints', actual['outbound', ('a2', 'a3')][1])
        physical = graph.flights[raw_map(graph)['a1']]
        self.assertEqual(physical['marketed'], ['YY999'])
        combined = next(row for row in rows if row['segments'] == [raw_map(graph)[ref] for ref in ('a1', 'a2', 'a3')])
        self.assertEqual(combined['through'], through[:2])
        self.assertEqual(len({row['id'] for row in rows}), len(rows))
        # No inferred cycle or four-flight route, only the explicit records.
        self.assertEqual(sum('cycle' in row['reasons'] for row in rows), 1)
        self.assertEqual(sum(row['connections'] > 2 for row in rows), 1)

    def test_unknowns_remain_distinct_and_conflicts_remain_unresolved(self):
        base = leg('known1', 'AAA', 'DDD', '2030-05-01T05:00Z', '2030-05-01T06:00Z')
        segments = [base,
                    dict(base, id='operator2', operating=None),
                    dict(base, id='operator3', operating=None),
                    dict(base, id='time4', departure=None, arrival=None),
                    dict(base, id='time5', departure=None, arrival=None),
                    dict(base, id='stop6', operating='YY22', stops=None),
                    dict(base, id='conflict7', source='other', arrival='2030-05-01T07:00Z', stops=1)]
        graph = Graph(TRIP, segments, [])
        rows = collect(graph, 1)
        self.assertEqual(len(graph.flights), 6)
        self.assertEqual(len(rows), 6)
        mapping = raw_map(graph)
        self.assertEqual(mapping['known1'], mapping['conflict7'])
        self.assertNotEqual(mapping['operator2'], mapping['operator3'])
        self.assertNotEqual(mapping['time4'], mapping['time5'])
        self.assertTrue(all(row['state'] == 'unresolved' for row in rows))
        by_ref = {row['segments'][0]: row for row in rows}
        self.assertEqual(by_ref[mapping['known1']]['reasons'], ['conflicting-observations'])
        self.assertEqual(graph.flights[mapping['known1']]['conflicts'], ['arrival', 'stops'])
        self.assertIn('operator-unknown', by_ref[mapping['operator2']]['reasons'])
        self.assertIn('time-unknown', by_ref[mapping['time4']]['reasons'])
        self.assertIn('stop-count-unknown', by_ref[mapping['stop6']]['reasons'])

    def test_conflicting_arrival_windows_and_unknowns_do_not_join_return_rosters(self):
        segments = [
            leg('first1', 'AAA', 'BBB', '2030-05-01T05:00Z', '2030-05-01T08:00Z'),
            leg('first2', 'AAA', 'BBB', '2030-05-01T05:00Z', '2030-05-03T08:00Z', operating='XX1'),
            leg('unknown3', 'AAA', 'CCC', '2030-05-01T05:00Z', None),
            leg('same4', 'BBB', 'DDD', '2030-05-01T10:00Z', '2030-05-01T12:00Z'),
            leg('conflict5', 'BBB', 'DDD', '2030-05-04T10:00Z', '2030-05-04T12:00Z'),
            leg('unknown6', 'CCC', 'DDD', '2030-05-02T10:00Z', '2030-05-02T12:00Z'),
            leg('return7', 'CCC', 'DDD', '2030-05-10T10:00Z', '2030-05-10T12:00Z'),
        ]
        graph = Graph(TRIP, segments, [])
        actual = projected(graph, collect(graph))
        self.assertEqual(set(actual), {('outbound', ('first1', 'same4')),
                                       ('outbound', ('first1', 'conflict5')),
                                       ('outbound', ('unknown3', 'unknown6'))})
        self.assertTrue(all(state == 'unresolved' for state, _ in actual.values()))

    def test_stability_source_order_alias_additions_and_fresh_process(self):
        segments = [
            leg('first1', 'AAA', 'BBB', '2030-05-01T05:00Z', '2030-05-01T06:00Z'),
            leg('last2', 'BBB', 'DDD', '2030-05-01T07:00Z', '2030-05-01T08:00Z'),
            leg('direct3', 'AAA', 'DDD', '2030-05-01T09:00Z', '2030-05-01T10:00Z'),
        ]
        through = [lead(['first1', 'last2'])]
        graph = Graph(TRIP, segments, through)
        original = collect(graph, 1)
        shuffled = list(segments)
        random.Random(42).shuffle(shuffled)
        self.assertEqual(original, collect(Graph(TRIP, shuffled, through), 100))
        alias = dict(segments[0], id='aaaAlias', source='overflow', marketed=['ZZ99'],
                     departure='2030-05-01T07:00+02:00')
        extended = Graph(TRIP, [alias, *shuffled], through)
        self.assertEqual(set(graph.flights), set(extended.flights))
        self.assertEqual({row['id'] for row in original}, {row['id'] for row in collect(extended)})
        first, cursor = graph.walk(None, 1)
        script = ('import json,sys; from flights.path_join import Graph; '
                  'v=json.load(sys.stdin); g=Graph(v[0],v[1],v[2]); '
                  'print(json.dumps(g.walk(v[3],1)))')
        root = Path(__file__).resolve().parents[1]
        result = subprocess.check_output([sys.executable, '-B', '-c', script], cwd=root,
                                         input=json.dumps([TRIP, shuffled, through, cursor]), text=True,
                                         env=dict(os.environ, PYTHONHASHSEED='random'))
        self.assertEqual(json.loads(result), json.loads(json.dumps(graph.walk(cursor, 1))))
        self.assertEqual(first + collect(Graph(TRIP, shuffled, through), 2, cursor), original)

    def test_sparse_dead_ends_are_bounded_and_cursor_does_not_replay(self):
        segments = [leg('first1', 'AAA', 'BBB', '2030-05-01T05:00Z', '2030-05-01T06:00Z')]
        segments.extend(leg('dead' + str(index), 'BBB', 'CCC', '2030-05-01T07:00Z',
                            '2030-05-01T08:00Z', operating='YY' + str(index + 1))
                        for index in range(300))
        graph = Graph(TRIP, segments, [])
        cursor, visits, pages = None, [], 0
        while True:
            validating_prefix = bool(cursor and cursor['path'])
            with patch.object(graph, '_simple', wraps=graph._simple) as inspect:
                page, cursor = graph.walk(cursor, 1)
                # Cursor validation examines at most one existing prefix as well.
                self.assertLessEqual(inspect.call_count, 65)
                calls = inspect.call_args_list[1:] if validating_prefix else inspect.call_args_list
                visits.extend(tuple(call.args[0]) for call in calls if len(call.args[0]) == 2)
            self.assertEqual(page, [])
            pages += 1
            if cursor is None:
                break
            cursor = json.loads(json.dumps(cursor))
        self.assertGreater(pages, 1)
        self.assertEqual(len(visits), 300)
        self.assertEqual(len(set(visits)), 300)

    def test_snapshot_ownership_empty_oneway_and_invalid_inputs(self):
        trip = dict(TRIP, return_date=None)
        item = leg('direct1', 'AAA', 'DDD', '2030-05-01T05:00Z', '2030-05-01T06:00Z')
        through = [lead(['direct1'])]
        graph = Graph(trip, [item], through)
        item['marketed'].append('YY99')
        through[0]['segments'].append('direct1')
        rows = collect(graph)
        self.assertEqual(rows[0]['through'][0]['segments'], ['direct1'])
        self.assertEqual(next(iter(graph.flights.values()))['marketed'], [])
        rows[0]['through'][0]['segments'].append('direct1')
        self.assertEqual(collect(graph)[0]['through'][0]['segments'], ['direct1'])
        self.assertEqual(Graph(trip, [], []).walk(None, 1), ([], None))
        self.assertTrue(all(row['direction'] == 'outbound' for row in rows))
        clean = leg('direct1', 'AAA', 'DDD', '2030-05-01T05:00Z', '2030-05-01T06:00Z')
        bad_graphs = [
            (dict(trip, origin='bad text'), [clean], []),
            (dict(trip, destination='AAA'), [clean], []),
            (dict(trip, outbound='bad date'), [clean], []),
            (dict(trip, return_date='2030-04-30'), [clean], []),
            (dict(trip, extra=True), [clean], []),
            (trip, {}, []), (trip, [], {}), (trip, [None], []),
            (trip, [dict(clean, id=['bad'])], []),
            (trip, [dict(clean, id='x' * 49)], []),
            (trip, [dict(clean, source='bad text')], []),
            (trip, [dict(clean, departure='bad clock')], []),
            (trip, [dict(clean, arrival='2030-05-01T04:00Z')], []),
            (trip, [dict(clean, date='2030-05-02')], []),
            (trip, [dict(clean, stops=True)], []),
            (trip, [dict(clean, marketed='XX1')], []),
            (trip, [clean, clean], []),
            (trip, [clean], [lead(['missing'])]),
            (trip, [clean], [lead(['direct1'], direction='return')]),
            (trip, [clean], [lead([])]),
            (trip, [clean], [lead(['direct1'] * 13)]),
            (trip, [clean], [lead(['direct1'], source='bad text')]),
            (trip, [clean], [dict(lead(['direct1']), direction=[])]),
        ]
        for arguments in bad_graphs:
            with self.subTest(arguments=arguments), self.assertRaises(RouteError) as raised:
                Graph(*arguments)
            self.assertNotIn('bad text', str(raised.exception))
        for limit in (0, -1, 1001, True, None, '1'):
            with self.subTest(limit=limit), self.assertRaises(RouteError):
                graph.walk(None, limit)

    def test_invalid_and_foreign_cursors_are_sanitized(self):
        segments = [leg('one1', 'AAA', 'DDD', '2030-05-01T05:00Z', '2030-05-01T06:00Z'),
                    leg('two2', 'AAA', 'DDD', '2030-05-01T07:00Z', '2030-05-01T08:00Z')]
        graph = Graph(TRIP, segments, [])
        _, cursor = graph.walk(None, 1)
        invalid = [[], 'secret-text', {}, dict(cursor, graph='secret-text'),
                   dict(cursor, direction=-1), dict(cursor, direction=True),
                   dict(cursor, stack=[[0, -1]]), dict(cursor, stack=[[999999, 0]]),
                   dict(cursor, stack=[[0, 999999]]), dict(cursor, stack=[[True, 0]]),
                   dict(cursor, path=['unknown']), dict(cursor, through=1),
                   dict(cursor, phase='invalid'), dict(cursor, version=True),
                   dict(cursor, extra=True), dict(cursor, phase='through')]
        for bad in invalid:
            with self.subTest(cursor=bad), self.assertRaises(RouteError) as raised:
                graph.walk(bad, 1)
            self.assertNotIn('secret-text', str(raised.exception))
        changed = Graph(TRIP, [dict(segments[0], source='other'), segments[1]], [])
        with self.assertRaises(RouteError):
            changed.walk(cursor, 1)


if __name__ == '__main__':
    unittest.main()
