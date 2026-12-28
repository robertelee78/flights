import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import network, partitions, routes
from flights.storage import Storage
from test_routes import leg
from test_storage import IsolatedProtection


def request(payload, key='a', operation='partitions', **scope):
    return dict(schema='flights/v1', operation=operation, run_id='synthetic', revision=1,
                request_id=key, payload=payload, **scope)


class Partitions(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / 'private'
        self.store = self.enterContext(Storage(root=self.root, protection=IsolatedProtection()))
        self.serial = 0
        self.trip = dict(origin='BOS', destination='VIE', outbound='2028-05-01', return_date='2028-05-12')

    def call(self, payload):
        self.serial += 1
        return partitions.run(self.store, request(payload, str(self.serial)))

    def opened(self, segments, outbound, inbound=None, through=None):
        trip = dict(self.trip, return_date=self.trip['return_date'] if inbound else None)
        data = dict(action='open', trip=trip, segments=segments, through=through or [])
        self.serial += 1
        self.handle = network.run(self.store, request(data, str(self.serial), operation='network'))['network_id']
        db = self.store.connection
        physical = [json.loads(row[0]) for row in db.execute(
            "SELECT payload FROM network_rows WHERE network=? AND section='flights'", (self.handle,))]
        self.refs = {'XX' + observation['id']: flight['id']
                     for flight in physical for observation in flight['observations']}
        paths = [json.loads(row[0]) for row in db.execute(
            "SELECT payload FROM network_rows WHERE network=? AND section='paths'", (self.handle,))]
        selected = {'outbound': outbound}
        if inbound:
            selected['return'] = inbound
        self.paths = {name: next(path['id'] for path in paths if path['direction'] == name and
                                 path['segments'] == [self.refs['XX' + ref] for ref in raw])
                      for name, raw in selected.items()}
        self.dates = sorted({flight['date'] for flight in physical if flight['id'] in
                             {self.refs['XX' + ref] for refs in selected.values() for ref in refs}})
        self.party = [dict(traveler_ref='p1', kind='adult', ages={day: None for day in self.dates}),
                      dict(traveler_ref='p2', kind='child', ages={day: 8 for day in self.dates})]
        self.plan_data = dict(action='plan', network_id=self.handle, paths=self.paths, party=self.party,
                              include_reserve=True, nights={'outbound': [], **({'return': []} if inbound else {})})
        return paths

    def plan(self, **changes):
        result = self.call({**self.plan_data, **changes})
        self.plan_id = result['plan_id']
        return result

    def rows(self, offset=0):
        rows = []
        while offset is not None:
            page = self.call(dict(action='page', plan_id=self.plan_id, offset=offset))
            self.assertLessEqual(len(page['rows']), 40)
            self.assertLess(len(json.dumps(page)), 200000)
            rows.extend(page['rows'])
            offset = page['next_offset']
        return rows

    def two_sided(self):
        return [leg('1', 'BOS', 'FRA', '2028-05-01T18:00-04:00', '2028-05-02T07:00+02:00'),
                leg('2', 'FRA', 'VIE', '2028-05-02T10:00+02:00', '2028-05-02T11:00+02:00', operating='ZZ2'),
                leg('3', 'VIE', 'FRA', '2028-05-12T10:00+02:00', '2028-05-12T11:00+02:00'),
                leg('4', 'FRA', 'BOS', '2028-05-12T14:00+02:00', '2028-05-12T17:00-04:00')]

    def test_exact_all_contiguous_pairings_include_nested_return_and_open_jaw(self):
        segments = self.two_sided()
        self.opened(segments, ['1', '2'], ['3', '4'])
        self.plan()
        rows = self.rows()
        raw = {canonical: operating[2:] for operating, canonical in self.refs.items()}
        actual = {tuple(sorted(tuple(raw[ref] for ref in ticket['segments']) for ticket in row['tickets']))
                  for row in rows}
        expected = {
            (('1', '2'), ('3', '4')), (('1', '2', '3', '4'),),
            (('1', '2'), ('3',), ('4',)), (('1', '2', '3'), ('4',)), (('1', '2', '4'), ('3',)),
            (('1',), ('2',), ('3', '4')), (('1', '3', '4'), ('2',)), (('1',), ('2', '3', '4')),
            (('1',), ('2',), ('3',), ('4',)), (('1', '3'), ('2',), ('4',)),
            (('1', '4'), ('2',), ('3',)), (('1',), ('2', '3'), ('4',)),
            (('1',), ('2', '4'), ('3',)), (('1', '3'), ('2', '4')), (('1', '4'), ('2', '3')),
        }
        self.assertEqual(actual, expected)
        nested = next(row for row in rows if {tuple(raw[ref] for ref in ticket['segments']) for ticket in row['tickets']}
                      == {('1', '4'), ('2', '3')})
        self.assertEqual([ticket['shape'] for ticket in nested['tickets']], ['return', 'return'])
        self.assertEqual(nested['boundaries'], {'outbound': ['same_day_independent'], 'return': ['same_day_independent']})
        open_jaw = next(ticket for row in rows for ticket in row['tickets']
                        if [raw[ref] for ref in ticket['segments']] == ['1', '2', '4'])
        self.assertEqual(open_jaw['shape'], 'multi_city')
        self.assertEqual(open_jaw['slices'], [[self.refs['XX1'], self.refs['XX2']], [self.refs['XX4']]])
        self.assertTrue(all(row['protection'] == 'design-only' and row['state'] == 'conditional' for row in rows))
        with patch.object(partitions, 'Storage', return_value=self.store):
            inspected = partitions.execute(request(dict(action='inspect', plan_id=self.plan_id, design_id=nested['id'])))
        self.assertEqual(inspected['design']['id'], nested['id'])

    def test_mixed_vectors_and_asymmetric_return_keep_overnight_flags(self):
        segments = [leg('1', 'BOS', 'JFK', '2028-05-01T08:00-04:00', '2028-05-01T09:00-04:00'),
                    leg('2', 'JFK', 'FRA', '2028-05-01T14:00-04:00', '2028-05-02T05:00+02:00'),
                    leg('3', 'FRA', 'VIE', '2028-05-03T08:00+02:00', '2028-05-03T09:00+02:00'),
                    leg('4', 'VIE', 'BOS', '2028-05-12T10:00+02:00', '2028-05-12T13:00-04:00')]
        self.opened(segments, ['1', '2', '3'], ['4'])
        self.plan(nights={'outbound': [1]})
        rows = self.rows()
        self.assertEqual({tuple(row['boundaries']['outbound']) for row in rows}, {
            ('protected', 'overnight_protected'), ('same_day_independent', 'overnight_protected'),
            ('protected', 'overnight_independent'), ('same_day_independent', 'overnight_independent')})
        mixed = next(row for row in rows if row['boundaries']['outbound'] ==
                     ['same_day_independent', 'overnight_protected'])
        self.assertEqual(mixed['boundaries']['return'], [])
        self.assertEqual(mixed['pricing_checks']['outbound']['protection'], 'overnight_independent')
        self.assertIn('hotel-and-ground-feasibility-unverified', mixed['gaps'])
        continuous = next(row for row in rows if len(row['tickets']) == 1)
        self.assertEqual(continuous['tickets'][0]['shape'], 'multi_city')
        self.assertEqual(len(continuous['tickets'][0]['slices']), 3)

    def test_same_airport_overnight_and_known_airport_swap_never_eligible(self):
        segments = [leg('1', 'BOS', 'JFK', '2028-05-01T08:00-04:00', '2028-05-01T09:00-04:00'),
                    leg('2', 'JFK', 'VIE', '2028-05-02T10:00-04:00', '2028-05-03T01:00+02:00'),
                    leg('3', 'EWR', 'VIE', '2028-05-02T10:00-04:00', '2028-05-03T01:00+02:00')]
        through = [dict(direction='outbound', source='synthetic', segments=['1', '3'])]
        paths = self.opened(segments, ['1', '2'], through=through)
        self.plan()
        self.assertTrue(all('hotel-and-ground-feasibility-unverified' in r['gaps'] for r in self.rows()))
        self.plan(nights={'outbound': [0]})
        rows = self.rows()
        self.assertEqual({tuple(row['boundaries']['outbound']) for row in rows},
                         {('overnight_protected',), ('overnight_independent',)})
        self.assertTrue(all(row['price_eligible'] for row in rows))
        swapped = next(path for path in paths if 'airport-change' in path['reasons'])
        self.plan(paths={'outbound': swapped['id']})
        for row in self.rows():
            self.assertEqual(row['state'], 'rejected')
            self.assertFalse(row['price_eligible'])
            with self.assertRaises(routes.RouteError):
                partitions.resolve(self.store, request({}), self.plan_id, row['id'])

    def test_short_midnight_transfer_cannot_become_a_hotel_exception(self):
        segments = [leg('1', 'BOS', 'JFK', '2028-05-01T21:00-04:00', '2028-05-01T23:30-04:00'),
                    leg('2', 'JFK', 'VIE', '2028-05-02T00:15-04:00', '2028-05-02T15:00+02:00')]
        self.opened(segments, ['1','2'])
        for nights, label in (([], 'same_day_independent'), ([0], 'overnight_independent')):
            self.plan(nights={'outbound':nights})
            split = next(row for row in self.rows() if row['boundaries']['outbound']==[label])
            self.assertFalse(split['price_eligible'])
            self.assertIn('independent-below-120-minutes', split['reasons'])

    def test_independent_floor_inclusive_and_no_ceiling(self):
        for minute, state in (('10:59', 'rejected'), ('11:00', 'conditional'), ('14:00', 'conditional')):
            with self.subTest(departure=minute):
                self.trip['outbound'] = '2028-05-01'
                segments = [leg('1', 'BOS', 'JFK', '2028-05-01T08:00-04:00', '2028-05-01T09:00-04:00'),
                            leg('2', 'JFK', 'VIE', '2028-05-01T' + minute + '-04:00', '2028-05-02T06:00+02:00')]
                if hasattr(self, 'handle'):
                    self.store.connection.execute('DELETE FROM network_heads WHERE run_id=?', ('synthetic',))
                self.opened(segments, ['1', '2'])
                self.plan()
                row = next(row for row in self.rows() if row['boundaries']['outbound'] == ['same_day_independent'])
                self.assertEqual(row['state'], state)
                self.assertEqual(row['price_eligible'], state != 'rejected')
                if state == 'rejected':
                    self.assertIn('independent-below-120-minutes', row['reasons'])
                    self.plan(nights={'outbound': [0]})
                    for invalid_night in self.rows():
                        self.assertFalse(invalid_night['price_eligible'])
                        self.assertIn('night-not-supported-by-clocks', invalid_night['reasons'])

    def test_missing_clock_stays_conditional_and_intentional_night_is_a_design(self):
        segments = [leg('1', 'BOS', 'JFK', '2028-05-01T08:00-04:00', None),
                    leg('2', 'JFK', 'VIE', '2028-05-01T14:00-04:00', '2028-05-02T06:00+02:00')]
        self.opened(segments, ['1', '2'])
        self.plan()
        row = next(row for row in self.rows() if row['boundaries']['outbound'] == ['same_day_independent'])
        self.assertEqual(row['state'], 'conditional')
        self.assertIn('time-unknown', row['reasons'])
        self.assertIn('entry-baggage-transfer-and-cutoffs-unverified', row['gaps'])
        self.plan(nights={'outbound': [0]})
        rows = self.rows()
        self.assertEqual({tuple(row['boundaries']['outbound']) for row in rows},
                         {('overnight_protected',), ('overnight_independent',)})
        protected = next(row for row in rows if len(row['tickets']) == 1)
        self.assertEqual(protected['tickets'][0]['shape'], 'multi_city')
        self.assertIn('hotel-and-ground-feasibility-unverified', protected['gaps'])

    def test_plan_replay_conflict_and_invalid_page_or_design(self):
        self.opened([leg('1', 'BOS', 'VIE', '2028-05-01T16:00-04:00', '2028-05-02T07:00+02:00')], ['1'])
        envelope = request(self.plan_data, 'persistent-request')
        first = partitions.run(self.store, envelope)
        replay = partitions.run(self.store, envelope)
        self.assertEqual(replay, {**first, 'historical': True})
        with self.assertRaises(routes.RouteError):
            partitions.run(self.store, {**envelope, 'payload': {**self.plan_data, 'include_reserve': False}})
        self.plan_id = first['plan_id']
        for offset in (-1, True, 2, '0'):
            with self.subTest(offset=offset), self.assertRaises(routes.RouteError):
                self.call(dict(action='page', plan_id=self.plan_id, offset=offset))
        with self.assertRaises(routes.RouteError):
            self.call(dict(action='inspect', plan_id=self.plan_id, design_id='design-unknown'))
        row = self.rows()[0]
        self.assertEqual(row['boundaries'], {'outbound': []})
        self.assertEqual(row['tickets'][0]['shape'], 'one_way')
        self.assertEqual(row['pricing_checks']['outbound']['protection'], 'protected')
        network.run(self.store,request(dict(action='extend',network_id=self.handle,zones={'BOS':'America/New_York'}),
                                       'refresh','network'))
        self.assertEqual(partitions.run(self.store,envelope),replay)
        with self.assertRaises(routes.RouteError):
            partitions.resolve(self.store,request({}),self.plan_id,row['id'])

    def test_whole_party_dates_identity_and_shape_validation(self):
        segments = [leg('1', 'BOS', 'FRA', '2028-05-01T18:00-04:00', '2028-05-02T07:00+02:00'),
                    leg('2', 'FRA', 'VIE', '2028-05-03T08:00+02:00', '2028-05-03T09:00+02:00')]
        self.opened(segments, ['1', '2'])
        self.party[1]['ages']['2028-05-03'] = 9
        self.plan()
        row = self.rows()[0]
        directions, party, _ = partitions.resolve(self.store, request({}, operation='ticket-prices'), self.plan_id, row['id'])
        self.assertEqual([flight['date'] for flight in directions['outbound']], ['2028-05-01', '2028-05-03'])
        self.assertEqual(party[1]['ages'], {'2028-05-01': 8, '2028-05-03': 9})
        bad_parties = [[], self.party + [self.party[0]],
                       [dict(traveler_ref='p1', kind='adult', ages={'2028-05-01': None})],
                       [dict(traveler_ref='p1', kind='child', ages={day: 8 for day in self.dates})],
                       [dict(traveler_ref='p1', kind='adult', ages={day: True for day in self.dates})],
                       [self.party[0], dict(self.party[1], ages={'2028-05-01': 8, '2028-05-03': 7})]]
        for party in bad_parties:
            with self.subTest(party=party), self.assertRaises(routes.RouteError):
                self.plan(party=party)
        for changes in (dict(paths={}), dict(paths={'outbound': self.paths['outbound'], 'return': self.paths['outbound']}),
                        dict(nights={'outbound': [1]}), dict(nights={'outbound': [False]}),
                        dict(nights={'outbound': [0, 0]}), dict(include_reserve=1)):
            with self.subTest(changes=changes), self.assertRaises(routes.RouteError):
                self.plan(**changes)

    def test_child_turning_adult_retains_actual_ages_without_splitting_party(self):
        self.opened([leg('1', 'BOS', 'VIE', '2028-05-01T16:00-04:00', '2028-05-02T07:00+02:00'),
                     leg('2', 'VIE', 'BOS', '2028-05-12T12:00+02:00', '2028-05-12T15:00-04:00')],
                    ['1'], ['2'])
        self.party[1]['ages'] = {'2028-05-01': 17, '2028-05-12': 18}
        self.plan()
        row = self.rows()[0]
        _, party, _ = partitions.resolve(self.store, request({}), self.plan_id, row['id'])
        self.assertEqual(party[1], self.party[1])
        with self.assertRaises(routes.RouteError):
            self.plan(party=[self.party[0], dict(self.party[1], ages={'2028-05-01': 18, '2028-05-12': 18})])

    def test_return_before_outbound_arrival_is_retained_but_never_priced(self):
        self.trip['return_date'] = '2028-05-02'
        segments = [leg('1', 'BOS', 'VIE', '2028-05-01T18:00-04:00', '2028-05-02T10:00+02:00'),
                    leg('2', 'VIE', 'BOS', '2028-05-02T08:00+02:00', '2028-05-02T11:00-04:00')]
        self.opened(segments, ['1'], ['2'])
        self.plan()
        rows = self.rows()
        for row in rows:
            self.assertEqual(row['state'], 'rejected')
            self.assertIn('return-not-after-outbound', row['reasons'])
            self.assertFalse(row['price_eligible'])

    def test_resolve_rechecks_reserve_and_hard_exclusions_before_seller(self):
        segments = [leg('1', 'BOS', 'JFK', '2028-05-01T08:00-04:00', '2028-05-01T09:00-04:00'),
                    leg('2', 'JFK', 'FRA', '2028-05-01T14:00-04:00', '2028-05-02T05:00+02:00'),
                    leg('3', 'FRA', 'VIE', '2028-05-02T08:00+02:00', '2028-05-02T09:00+02:00'),
                    leg('4', 'BOS', 'VIE', '2028-05-01T16:00-04:00', '2028-05-02T06:00+02:00')]
        paths = self.opened(segments, ['1', '2', '3'])
        self.plan(include_reserve=False)
        row = next(row for row in self.rows() if row['boundaries']['outbound'] == ['protected', 'protected'])
        self.assertFalse(row['price_eligible'])
        self.assertEqual(row['pricing_checks']['outbound']['reason'], 'shorter-unresolved')
        with self.assertRaises(routes.RouteError):
            partitions.resolve(self.store, request({}), self.plan_id, row['id'])
        shorter = next(path for path in paths if path['connections'] == 0)
        assessment = dict(action='assess', network_id=self.handle, path_id=shorter['id'], protection='protected',
                          finding='excluded', evidence='synthetic-cabin-failure')
        network.run(self.store, request(assessment, 'exclude-shorter', operation='network'))
        with self.store.transaction():
            directions, party, current = partitions.resolve(self.store, request({}), self.plan_id, row['id'])
        self.assertEqual(len(directions['outbound']), 3)
        self.assertEqual(party, self.party)
        self.assertTrue(current['price_eligible'])
        assessment['path_id'] = self.paths['outbound']
        network.run(self.store, request(assessment, 'exclude-selected', operation='network'))
        with self.assertRaises(routes.RouteError):
            partitions.resolve(self.store, request({}), self.plan_id, row['id'])

    def test_paging_restart_determinism_binding_and_scope(self):
        segments = [leg('1', 'BOS', 'JFK', '2028-05-01T08:00-04:00', '2028-05-01T09:00-04:00'),
                    leg('2', 'JFK', 'FRA', '2028-05-01T14:00-04:00', '2028-05-02T05:00+02:00'),
                    leg('3', 'FRA', 'VIE', '2028-05-02T08:00+02:00', '2028-05-02T09:00+02:00'),
                    leg('4', 'VIE', 'FRA', '2028-05-12T08:00+02:00', '2028-05-12T09:00+02:00'),
                    leg('5', 'FRA', 'JFK', '2028-05-12T12:00+02:00', '2028-05-12T15:00-04:00'),
                    leg('6', 'JFK', 'BOS', '2028-05-12T18:00-04:00', '2028-05-12T19:00-04:00')]
        self.opened(segments, ['1', '2', '3'], ['4', '5', '6'])
        planned = self.plan()
        first = self.call(dict(action='page', plan_id=self.plan_id))
        self.assertIsNotNone(first['next_offset'])
        self.store.close()
        self.store = self.enterContext(Storage(root=self.root, protection=IsolatedProtection()))
        rows = first['rows'] + self.rows(first['next_offset'])
        self.assertEqual(len(rows), planned['design_count'])
        self.assertEqual(len({row['id'] for row in rows}), planned['design_count'])
        all_refs = set(self.refs.values())
        for row in rows:
            refs = [ref for ticket in row['tickets'] for ref in ticket['segments']]
            self.assertEqual(set(refs), all_refs)
            self.assertEqual(len(refs), len(all_refs))
        repeated = self.plan(paths=dict(reversed(list(self.paths.items()))))
        self.assertEqual(repeated['plan_id'], planned['plan_id'])
        self.assertEqual([row['id'] for row in self.rows()], [row['id'] for row in rows])
        chosen = rows[0]['id']
        for payload in ({'paths': {'outbound': self.paths['return'], 'return': self.paths['outbound']}},
                        {'network_id': 'net-unknown'}, {'party': [self.party[0]]}):
            with self.assertRaises(routes.RouteError):
                partitions.resolve(self.store, request(payload), self.plan_id, chosen)
        for scope in (dict(run_id='other'), dict(revision=2)):
            req = request({})
            req.update(scope)
            with self.assertRaises(routes.RouteError):
                partitions.resolve(self.store, req, self.plan_id, chosen)
        network.run(self.store, request(dict(action='extend', network_id=self.handle), 'extend', operation='network'))
        with self.assertRaises(routes.RouteError):
            partitions.resolve(self.store, request({}), self.plan_id, chosen)


if __name__ == '__main__':
    unittest.main()
