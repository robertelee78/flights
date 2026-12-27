import copy
import hashlib
import json
import unittest

from flights.routes import RouteError, _segment
from flights.schedule_coverage import collect, STALE_AFTER_SECONDS


NOW = 1900000000
TRIP = dict(origin='AAA', destination='DDD', outbound='2030-05-01', return_date=None)
ZONES = dict(AAA='America/New_York', BBB='Europe/Paris', CCC='Europe/Paris', DDD='Asia/Tokyo')


def observation(number, site, kind, values=(), state='observed', reason='roster-observed', **target):
    query = dict(site=site, kind=kind, market='US', locale='en-US', **target)
    result = dict(state=state, reason=reason, results=list(values))
    if kind != 'schedule':
        result.update(advertised=len(values), exhausted=state == 'observed')
    return ('edge-' + hashlib.sha256(str(number).encode()).hexdigest(),
            dict(query=query, revision=1, adapter='schedule-v1', observed_at=NOW,
                 generation=1, result=result))


def edge(origin, destination, carriers=(), complete=False, **extra):
    return dict(kind='edge', origin=origin, destination=destination, carriers=list(carriers),
                carriers_complete=complete, **extra)


def lead(origin='AAA', destination='BBB', day='2030-05-01', departure='18:00',
         arrival_day='2030-05-02', arrival='07:00', duration=420, aliases=()):
    return dict(kind='schedule-lead', origin=origin, destination=destination, flight='XX101',
                departure=dict(local=f'{day}T{departure}', terminal_lead='T1'),
                arrival=dict(local=f'{arrival_day}T{arrival}', terminal_lead='T2'),
                aliases=list(aliases), equipment='Boeing 777', duration_minutes=duration,
                technical_stops=None)


def manual(ref, origin, destination, day='2030-05-01', departure=None, arrival=None):
    return dict(id=ref, source='manual', origin=origin, destination=destination, date=day,
                departure=departure, arrival=arrival, operating='ZZ101', marketed=[], stops=0)


class ScheduleCoverageTests(unittest.TestCase):
    def collect(self, observations=(), segments=(), zones=None, trip=None):
        return collect(TRIP if trip is None else trip, dict(observations), ZONES if zones is None else zones,
                       list(segments), NOW)

    def test_empty_inventory_starts_both_directions_without_cartesian_work(self):
        result = self.collect(trip=dict(TRIP, return_date='2030-05-10'))
        self.assertEqual(result['segments'], [])
        self.assertEqual(result['edges'], [])
        rosters = [g for g in result['gaps'] if g['work']['action'] == 'read-roster']
        self.assertEqual({(g['direction'], g['work']['site'], g['work']['kind'], g['airport']) for g in rosters}, {
            ('outbound', 'flightconnections', 'departures', 'AAA'),
            ('outbound', 'flightsfrom', 'departures', 'AAA'),
            ('outbound', 'flightconnections', 'arrivals', 'DDD'),
            ('return', 'flightconnections', 'departures', 'DDD'),
            ('return', 'flightsfrom', 'departures', 'DDD'),
            ('return', 'flightconnections', 'arrivals', 'AAA')})
        self.assertEqual({g['scope'] for g in rosters}, {'shorter'})
        self.assertEqual(len([g for g in result['gaps'] if g['reason'] == 'missing-service-day']), 2)

    def test_directed_asymmetry_and_union_manual_edges(self):
        obs = observation(1, 'flightconnections', 'departures', [edge('AAA', 'BBB')],
                          airport='AAA', city='alpha')
        result = self.collect([obs], [manual('m', 'BBB', 'DDD')], trip=dict(TRIP, return_date='2030-05-10'))
        self.assertEqual({(e['origin'], e['destination']) for e in result['edges']}, {('AAA', 'BBB'), ('BBB', 'DDD')})
        self.assertTrue(any(g.get('direction') == 'return' and g['reason'] == 'missing-departures'
                            and g.get('airport') == 'DDD' for g in result['gaps']))
        self.assertEqual(result['segments'], [])
        self.assertIn('m', next(e for e in result['edges'] if e['origin'] == 'BBB')['segment_ids'])

    def test_blocked_hub_reads_are_bridge_work_not_negative_or_cartesian(self):
        entries = [observation(1, 'flightconnections', 'departures', [edge('AAA', 'BBB'), edge('AAA', 'CCC')],
                               airport='AAA', city='alpha'),
                   observation(2, 'flightconnections', 'arrivals', [edge('EEE', 'DDD'), edge('FFF', 'DDD')],
                               airport='DDD', city='delta'),
                   observation(3, 'flightconnections', 'departures', state='blocked', reason='authentication-or-challenge',
                               airport='BBB', city='beta')]
        result = self.collect(entries)
        blocked = [g for g in result['gaps'] if g['reason'] == 'blocked-departures']
        self.assertEqual([(g['scope'], g['airport'], g['direction']) for g in blocked], [('bridge', 'BBB', 'outbound')])
        self.assertFalse(any(g['work'].get('origin') in ('BBB', 'CCC')
                             and g['work'].get('destination') in ('EEE', 'FFF') for g in result['gaps']))
        self.assertFalse(any(e['origin'] == 'BBB' for e in result['edges']))

    def test_season_notices_remain_scoped_claims_not_service_dates(self):
        entries = [observation(1, 'flightsfrom', 'departures', [edge('AAA', 'DDD', ['XY'], True,
                    season_notices=[dict(kind='begins_in', date_label='2030-06-01'),
                                    dict(kind='ending_at', date_label='05/01')])], airport='AAA')]
        result = self.collect(entries)
        self.assertEqual(result['edges'][0]['season_claims'][0]['date_label'], '2030-06-01')
        self.assertIn('season-unresolved', result['edges'][0]['gaps'])
        self.assertTrue(any(g['reason'] == 'season-unresolved' for g in result['gaps']))
        self.assertEqual(result['segments'], [])
        self.assertTrue(any(g['reason'] == 'missing-service-day' and g['date'] == TRIP['outbound']
                            for g in result['gaps']))

    def test_named_day_negative_does_not_remove_route_or_other_dates(self):
        entries = [observation(1, 'flightsfrom', 'departures', [edge('AAA', 'DDD', ['XY'], True)], airport='AAA'),
                   observation(2, 'flyteam', 'schedule', state='partial', reason='no-scheduled-flights',
                               origin='AAA', destination='DDD', date='2030-05-01')]
        result = self.collect(entries, trip=dict(TRIP, return_date='2030-05-10'))
        negative = next(g for g in result['gaps'] if g['reason'] == 'schedule-negative')
        self.assertEqual(negative['work']['date'], '2030-05-01')
        self.assertEqual(negative['work']['action'], 'crosscheck-schedule')
        self.assertEqual((negative['direction'], negative['scope']), ('outbound', 'shorter'))
        self.assertFalse(any(g['reason'] == 'missing-service-day' and g['date'] == '2030-05-01'
                             and g.get('origin') == 'AAA' for g in result['gaps']))
        self.assertTrue(any(g['reason'] == 'missing-service-day' and g.get('direction') == 'return'
                            for g in result['gaps']))
        self.assertEqual(len(result['edges']), 1)

    def test_utc_duration_rollover_and_provenance_do_not_certify_operator(self):
        entry = observation(1, 'flyteam', 'schedule', [lead(aliases=['YY202'])], state='partial',
                            reason='third-party-schedule', origin='AAA', destination='BBB', date='2030-05-01')
        result = self.collect([entry], [manual('onward', 'BBB', 'DDD', day='2030-05-02')])
        raw = result['segments'][0]
        self.assertEqual(raw['departure'], '2030-05-01T18:00-04:00')
        self.assertEqual(raw['arrival'], '2030-05-02T07:00+02:00')
        self.assertIsNone(raw['operating'])
        self.assertIsNone(raw['stops'])
        self.assertEqual(raw['marketed'], ['XX101', 'YY202'])
        _segment(raw)
        source = next(s for s in result['sources'] if s['kind'] == 'schedule')
        self.assertEqual(source['segment_ids'], [raw['id']])
        self.assertEqual(source['aliases'], ['YY202'])
        self.assertEqual(source['departure']['terminal_lead'], 'T1')
        self.assertEqual(source['equipment'], 'Boeing 777')
        days = {g['date'] for g in result['gaps'] if g['reason'] == 'missing-service-day'
                and g.get('origin') == 'BBB'}
        self.assertEqual(days, {'2030-05-02', '2030-05-03'})
        self.assertTrue(all(g['preceding_segment_id'] == raw['id'] for g in result['gaps']
                            if g['reason'] == 'missing-service-day' and g.get('origin') == 'BBB'))

    def test_manual_arrival_uses_validated_hub_zone_not_supplied_offset_day(self):
        result = self.collect(segments=[manual('first', 'AAA', 'BBB', departure='2030-05-01T18:00-04:00',
                                               arrival='2030-05-01T23:30Z'), manual('last', 'BBB', 'DDD')])
        self.assertEqual({g['date'] for g in result['gaps'] if g['reason'] == 'missing-service-day'
                          and g.get('origin') == 'BBB'}, {'2030-05-02', '2030-05-03'})

    def test_actual_middle_and_third_leg_days_are_bridge_work(self):
        result = self.collect(segments=[
            manual('first', 'AAA', 'BBB', departure='2030-05-01T08:00Z', arrival='2030-05-01T10:00Z'),
            manual('middle', 'BBB', 'CCC', departure='2030-05-01T11:00Z', arrival='2030-05-01T12:00Z'),
            manual('last', 'CCC', 'DDD')],
            zones=dict.fromkeys(('AAA', 'BBB', 'CCC', 'DDD'), 'UTC'))
        bridge = [g for g in result['gaps'] if g['reason'] == 'missing-service-day'
                  and g.get('origin') in ('BBB', 'CCC')]
        self.assertEqual({(g['origin'], g['destination'], g['date'], g['scope']) for g in bridge}, {
            ('BBB', 'CCC', '2030-05-01', 'bridge'), ('BBB', 'CCC', '2030-05-02', 'bridge'),
            ('CCC', 'DDD', '2030-05-01', 'bridge'), ('CCC', 'DDD', '2030-05-02', 'bridge')})
        self.assertTrue(all(g['preceding_segment_id'] == 'middle' for g in bridge if g['origin'] == 'CCC'))

    def test_missing_zone_and_duration_mismatch_preserve_holes(self):
        entry = observation(1, 'flyteam', 'schedule', [lead()], state='partial', reason='third-party-schedule',
                            origin='AAA', destination='BBB', date='2030-05-01')
        result = self.collect([entry], zones={})
        self.assertIsNone(result['segments'][0]['departure'])
        self.assertIsNone(result['segments'][0]['arrival'])
        self.assertTrue(any(g['reason'] == 'time-zone-missing' for g in result['gaps']))
        broken = copy.deepcopy(entry)
        broken[1]['result']['results'][0]['duration_minutes'] = 10
        result = self.collect([broken])
        self.assertIsNone(result['segments'][0]['departure'])
        self.assertTrue(any(g['reason'] == 'clock-duration-mismatch' for g in result['gaps']))

    def test_dst_fold_is_resolved_only_by_duration_and_gap_is_not_shifted(self):
        def run(day, dep, arr, duration):
            item = lead(day=day, departure=dep, arrival_day=day, arrival=arr, duration=duration)
            obs = observation(1, 'flyteam', 'schedule', [item], state='partial', reason='third-party-schedule',
                              origin='AAA', destination='BBB', date=day)
            return self.collect([obs], zones=dict(AAA='America/New_York', BBB='America/New_York'),
                                trip=dict(TRIP, outbound=day))
        resolved = run('2030-11-03', '01:30', '03:00', 90)
        self.assertEqual(resolved['segments'][0]['departure'], '2030-11-03T01:30-05:00')
        ambiguous = run('2030-11-03', '01:10', '01:40', 30)
        self.assertIsNone(ambiguous['segments'][0]['departure'])
        self.assertTrue(any(g['reason'] == 'clock-ambiguous' for g in ambiguous['gaps']))
        nonexistent = run('2030-03-10', '02:30', '04:00', 90)
        self.assertIsNone(nonexistent['segments'][0]['departure'])
        self.assertTrue(any(g['reason'] == 'clock-nonexistent' for g in nonexistent['gaps']))

    def test_hidden_carrier_requires_expansion_and_independent_crosscheck(self):
        initial = observation(1, 'flightsfrom', 'departures', [edge('AAA', 'DDD', ['AA'])], state='partial',
                              reason='carrier-overflow', airport='AAA')
        expanded = observation(2, 'flightsfrom', 'carriers', [edge('AAA', 'DDD', ['AA', 'ZZ'], True)],
                               origin='AAA', destination='DDD')
        checked = observation(3, 'flightconnections', 'carriers', [edge('AAA', 'DDD', ['AA', 'ZZ'], True)],
                              origin='AAA', destination='DDD')
        initial_result = self.collect([initial])
        self.assertIn('carrier-list-incomplete', initial_result['edges'][0]['gaps'])
        result = self.collect([initial, expanded, checked])
        self.assertEqual(result['edges'][0]['carriers'], ['AA', 'ZZ'])
        self.assertNotIn('carrier-list-incomplete', result['edges'][0]['gaps'])
        self.assertFalse(any(g['reason'] == 'carrier-crosscheck-missing' for g in result['gaps']))

    def test_stale_and_partial_observations_are_preserved_but_not_complete(self):
        entry = observation(1, 'flightconnections', 'departures', [edge('AAA', 'DDD')], airport='AAA', city='alpha')
        entry[1]['observed_at'] -= STALE_AFTER_SECONDS + 1
        result = self.collect([entry])
        self.assertTrue(result['sources'][0]['stale'])
        self.assertTrue(any(g['reason'] == 'stale-departures' for g in result['gaps']))
        self.assertEqual(result['edges'][0]['destination'], 'DDD')

    def test_large_aliases_and_edge_provenance_are_lossless_bounded_rows(self):
        aliases = [f'XY{n}' for n in range(1, 200)]
        entries = [observation(1, 'flyteam', 'schedule', [lead(aliases=aliases)], state='partial',
                               reason='third-party-schedule', origin='AAA', destination='BBB', date='2030-05-01')]
        entries += [observation(i, 'flightsfrom', 'carriers', [edge('AAA', 'BBB', ['AA'], True)],
                                origin='AAA', destination='BBB') for i in range(2, 90)]
        result = self.collect(entries)
        self.assertEqual({a for s in result['sources'] if s['kind'] == 'schedule' for a in s['aliases']}, set(aliases))
        self.assertEqual(len({r for e in result['edges'] for r in e['refs']}), len(entries))
        for raw in result['segments']:
            self.assertLessEqual(len(raw['id']), 48)
            _segment(raw)
        self.assertEqual(len({s['id'] for s in result['segments']}), len(result['segments']))
        for name in ('sources', 'edges', 'gaps'):
            for row in result[name]:
                self.assertLess(len(json.dumps(row).encode()), 100 * 1024)

    def test_invalid_wrappers_untrusted_fields_and_zones_are_sanitized(self):
        entry = observation(1, 'flightsfrom', 'departures', [edge('AAA', 'DDD')], airport='AAA')
        malformed = []
        for field, value in [('adapter', 'https://private.invalid'), ('observed_at', True)]:
            obs = copy.deepcopy(entry)
            obs[1][field] = value
            malformed.append(dict([obs]))
        malformed.extend([{entry[0]: {'observation': entry[1]}}, {1: entry[1]},
                          {entry[0]: dict(entry[1], unexpected={'private': 'detail'})}])
        obs = copy.deepcopy(entry)
        obs[1]['result']['results'][0]['unexpected'] = 'private'
        malformed.append(dict([obs]))
        for value in malformed:
            with self.subTest(value=value), self.assertRaises(RouteError) as caught:
                collect(TRIP, value, ZONES, [], NOW)
            self.assertNotIn('private', str(caught.exception))
        for zone in ('Not/AZone', '../private'):
            with self.assertRaises(RouteError):
                self.collect(zones={'AAA': zone})
        with self.assertRaises(RouteError):
            self.collect(segments=[manual('same', 'AAA', 'DDD'), manual('same', 'BBB', 'DDD')])

    def test_inputs_are_not_mutated_and_raw_ids_are_repeatable(self):
        entries = [observation(1, 'flyteam', 'schedule', [lead()], state='partial', reason='third-party-schedule',
                               origin='AAA', destination='BBB', date='2030-05-01')]
        before = copy.deepcopy(entries)
        one, two = self.collect(entries), self.collect(entries)
        self.assertEqual(one, two)
        self.assertEqual(entries, before)


if __name__ == '__main__':
    unittest.main()
