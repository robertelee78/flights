"""Synthetic consumer scenarios; no network, dispatch or real travel data."""
from copy import deepcopy
import json
import unittest

from flights.layout import LayoutError, evaluate


NOW = 2000000000


def segment(ref='leg', **changes):
    return dict(dict(id=ref, source='schedule', origin='BOS', destination='VIE', date='2033-05-18',
                     departure='2033-05-18T12:00-04:00', arrival='2033-05-19T06:00+02:00',
                     operating='XX101', marketed=['YY201'], stops=0), **changes)


def geometry(wide=False):
    blocks = [['1A', '1B'], ['1D', '1G'], ['1J', '1K']] if wide else [['1A'], ['1D', '1G'], ['1K']]
    return dict(rows=[dict(number=1, cabin='business', blocks=blocks)],
                edges=[dict(**{'from': '1D', 'to': '1G'}, kind='adjacency', value=True),
                       dict(**{'from': '1A', 'to': '1D'}, kind='aisle_separation', value=True),
                       dict(**{'from': '1D', 'to': '1G'}, kind='companion_eligibility', value=True),
                       dict(**{'from': '1D', 'to': '1G'}, kind='partition', value=False)],
                restrictions=[dict(id='age-rule', kind='minimum_age', seats=['1A'], value=12, unit='years')],
                markers=[], orientations={'1A': 'forward'})


def plan(ref='private', wide=False):
    return dict(id=ref, operator='XX', family='A350', subtype='A359', configuration=ref,
                geometry=geometry(wide), features={'business': dict(product_name=ref, seat_type='lie_flat',
                   direct_aisle_access=not wide, bed_length=dict(value=1980, unit='mm'), privacy_door=not wide)},
                source_kind='operator', locator='fleet-plan', observed_at=NOW-60, confidence='confirmed')


def sold(cabin='business', **changes):
    return dict(dict(cabin=cabin, booking_class='J', brand='flex', product_name='business',
                     seat_type='lie_flat', blocked_middle=False, first_kind=None,
                     boarding='priority', baggage='two-bags'), **changes)


def observation(kind, value, *, ref='leg', id=None, physical=False, **changes):
    scope = dict(ticket=None if physical else 'ticket', segments=[ref], party=[] if physical else ['adult', 'child'],
                 market=None if physical else 'US', access='public', travel_date='2033-05-18',
                 seller=None if physical else 'YY', product=None if physical else 'business-flex',
                 flight_revision='flight-1', equipment_revision='equipment-1')
    return dict(dict(id=id or kind, kind=kind, segment=ref, value=value,
                     unit={'cabin': 'cabin', 'equipment': 'aircraft', 'seat_map': 'seat_graph'}[kind],
                     source_kind='seller' if kind == 'cabin' else 'operator', locator='observation',
                     observed_at=NOW-10, scope=scope, confidence='confirmed'), **changes)


def fixture():
    aircraft = dict(family='A350', subtype='A359', configuration=None)
    return dict(segments=[segment()], journey=['leg'], now=NOW,
                context=dict(seller='YY', ticket='ticket', party=['adult', 'child'], market='US', access='public',
                             products={'leg': 'business-flex'}, flight_revisions={'leg': 'flight-1'},
                             equipment_revisions={'leg': 'equipment-1'}),
                plans=[plan(), plan('open', True)],
                observations=[observation('cabin', sold()), observation('equipment', aircraft, physical=True),
                              observation('seat_map', dict(aircraft, geometry=geometry()), physical=True)])


class Layout(unittest.TestCase):
    def test_empty_evidence_packet_reports_precise_gaps_not_unavailable_seats(self):
        data = fixture()
        data.update(observations=[], plans=[])
        result = evaluate(data)
        self.assertEqual(result['state'], 'conditional')
        self.assertEqual(result['legs'][0]['reasons'], ['dated-layout-unverified', 'sold-cabin-unverified'])
        self.assertEqual(result['inventory'], 'not-checked')

    def test_same_type_resolves_by_geometry_and_preserves_downstream_graph(self):
        data = fixture()
        original = deepcopy(data)
        result = evaluate(data)
        leg = result['legs'][0]
        self.assertEqual(result['state'], 'eligible')
        self.assertEqual((leg['configuration'], leg['alternatives']), ('private', ['private']))
        self.assertTrue(leg['features']['direct_aisle_access'])
        self.assertEqual(leg['features']['bed_length'], {'value': 1980, 'unit': 'mm'})
        graph = leg['seat_graph']
        self.assertEqual({seat['id'] for seat in graph['nodes']}, {'1A', '1D', '1G', '1K'})
        self.assertEqual(graph['restrictions'][0]['kind'], 'minimum_age')
        self.assertIn(dict(**{'from': '1D', 'to': '1G'}, kind='partition', value=False), graph['edges'])
        self.assertEqual(leg['cabin_count'], 1)
        self.assertEqual(leg['seat_count_by_cabin'], {'business': 4})
        self.assertEqual(result['seat_rights'], 'not-checked')
        self.assertEqual(data, original)
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_indistinguishable_variants_and_contradictory_maps_withhold_product_advantage(self):
        for variant in ('same-rows', 'conflict'):
            with self.subTest(variant=variant):
                data = fixture()
                if variant == 'same-rows':
                    data['plans'].append(plan('another-private'))
                else:
                    value = dict(family='A350', subtype='A359', configuration=None, geometry=geometry(True))
                    data['observations'].append(observation('seat_map', value, id='other-map', physical=True))
                leg = evaluate(data)['legs'][0]
                self.assertEqual(leg['state'], 'conditional')
                self.assertEqual(leg['layout_state'], 'ambiguous' if variant == 'same-rows' else 'conflicting')
                self.assertEqual(leg['features'], {})
                self.assertIsNone(leg['configuration'])

    def test_swap_with_same_type_withdraws_obsolete_direct_aisle_claim(self):
        data = fixture()
        self.assertTrue(evaluate(data)['legs'][0]['features']['direct_aisle_access'])
        data['context']['equipment_revisions']['leg'] = 'equipment-2'
        result = evaluate(data)
        self.assertEqual(result['state'], 'conditional')
        self.assertEqual(result['legs'][0]['features'], {})
        self.assertEqual({item['reason'] for item in result['unused_observations']}, {'equipment-revised'})
        aircraft = dict(family='A350', subtype='A359', configuration=None)
        updates = [observation('cabin', sold(), id='new-cabin'),
                   observation('equipment', aircraft, id='new-equipment', physical=True),
                   observation('seat_map', dict(aircraft, geometry=geometry(True)), id='new-map', physical=True)]
        for item in updates:
            item['scope']['equipment_revision'] = 'equipment-2'
        data['observations'].extend(updates)
        leg = evaluate(data)['legs'][0]
        self.assertEqual((leg['state'], leg['configuration']), ('eligible', 'open'))
        self.assertFalse(leg['features']['direct_aisle_access'])
        self.assertEqual(len(leg['seat_graph']['nodes']), 6)

    def test_short_economy_leg_rejects_whole_journey_even_when_other_leg_verified(self):
        data = fixture()
        data['segments'].append(segment('feeder', origin='VIE', destination='PRG', operating='XX202', marketed=['XX202'],
                                        date='2033-05-19', departure='2033-05-19T09:00+02:00',
                                        arrival='2033-05-19T10:00+02:00'))
        data['journey'].append('feeder')
        for key, value in (('products', 'business-flex'), ('flight_revisions', 'flight-1'), ('equipment_revisions', 'equipment-1')):
            data['context'][key]['feeder'] = value
        economy = observation('cabin', sold('economy', seat_type='standard'), ref='feeder', id='feeder-cabin')
        economy['scope']['travel_date'] = '2033-05-19'
        data['observations'].append(economy)
        result = evaluate(data)
        self.assertEqual(result['state'], 'rejected')
        self.assertEqual(result['legs'][0]['state'], 'eligible')
        self.assertIn('cabin-below-business', result['legs'][1]['reasons'])

    def test_blocked_middle_qualifies_as_standard_not_lie_flat_and_benefits_are_not_assumed(self):
        data = fixture()
        data['observations'][0]['value'] = sold(seat_type='standard', blocked_middle=True)
        data['plans'][0]['features']['business'] = dict(seat_type='standard')
        leg = evaluate(data)['legs'][0]
        self.assertEqual(leg['state'], 'eligible')
        self.assertTrue(leg['sold']['blocked_middle'])
        self.assertEqual(leg['features'], {'seat_type': 'standard'})
        self.assertNotIn('bed_length', leg['features'])
        data['observations'][0]['value']['boarding'] = None
        self.assertIn('blocked-middle-benefits-unverified', evaluate(data)['legs'][0]['reasons'])

    def test_map_missing_failed_expired_or_generic_type_is_not_a_verified_configuration(self):
        for variant in ('missing', 'unknown', 'expired', 'inferred', 'wrong-date', 'wrong-product'):
            with self.subTest(variant=variant):
                data = fixture()
                item = data['observations'][2]
                if variant == 'missing':
                    data['observations'].pop()
                elif variant == 'unknown':
                    item.update(value=None, confidence='unknown')
                elif variant == 'expired':
                    item['valid_until'] = NOW
                elif variant == 'inferred':
                    item['confidence'] = 'inferred'
                elif variant == 'wrong-date':
                    item['scope']['travel_date'] = '2033-05-19'
                else:
                    item['scope'].update(seller='YY', ticket='ticket', party=['adult', 'child'], market='US', product='other')
                leg = evaluate(data)['legs'][0]
                self.assertEqual(leg['state'], 'conditional')
                self.assertIsNone(leg['seat_graph'])
                self.assertEqual(leg['features'], {})
                self.assertNotIn('unavailable', json.dumps(leg))

    def test_codeshare_alias_uses_physical_identity_without_changing_seller_scope(self):
        data = fixture()
        data['segments'].append(segment('alias', marketed=['ZZ301']))
        data['journey'] = ['alias']
        data['observations'][0]['segment'] = 'alias'
        data['observations'][0]['scope']['segments'] = ['alias']
        leg = evaluate(data)['legs'][0]
        self.assertEqual(leg['segment'], 'leg')
        self.assertEqual(leg['marketed'], ['YY201', 'ZZ301'])
        self.assertEqual((leg['seller'], leg['state']), ('YY', 'eligible'))
        data['observations'][0]['scope']['seller'] = 'XX'
        self.assertIn('sold-cabin-unverified', evaluate(data)['legs'][0]['reasons'])

    def test_equipment_and_dated_map_disagreement_is_not_silently_resolved(self):
        data = fixture()
        data['observations'][1]['value']['configuration'] = 'open'
        leg = evaluate(data)['legs'][0]
        self.assertEqual(leg['layout_state'], 'conflicting')
        self.assertIn('equipment-layout-mismatch', leg['reasons'])
        self.assertEqual(leg['features'], {})
        self.assertIsNotNone(leg['observed_seat_graph'])

    def test_contradictory_partition_or_restriction_does_not_verify_a_product(self):
        for variant in ('partition', 'restriction'):
            with self.subTest(variant=variant):
                data = fixture()
                graph = data['observations'][2]['value']['geometry']
                if variant == 'partition':
                    graph['edges'][-1]['value'] = True
                else:
                    graph['restrictions'][0]['value'] = 16
                leg = evaluate(data)['legs'][0]
                self.assertEqual(leg['layout_state'], 'conflicting')
                self.assertEqual(leg['features'], {})
                self.assertIsNotNone(leg['observed_seat_graph'])

    def test_newer_equal_authority_wins_but_other_authority_conflict_is_visible(self):
        data = fixture()
        newer = deepcopy(data['observations'][2])
        newer.update(id='newer-map', observed_at=NOW-1)
        newer['value']['geometry'] = geometry(True)
        data['observations'].append(newer)
        result = evaluate(data)
        self.assertEqual(result['legs'][0]['configuration'], 'open')
        self.assertIn({'id': 'seat_map', 'reason': 'superseded'}, result['unused_observations'])
        peer = deepcopy(data['observations'][2])
        peer.update(id='seller-map', source_kind='seller')
        data['observations'].append(peer)
        self.assertEqual(evaluate(data)['legs'][0]['layout_state'], 'conflicting')
        data['observations'].reverse()
        reversed_result = evaluate(data)
        data['observations'].reverse()
        self.assertEqual(reversed_result, evaluate(data))

    def test_expiry_cannot_restore_a_superseded_cabin_or_map(self):
        for index in (0, 2):
            data = fixture()
            newer = deepcopy(data['observations'][index])
            newer.update(id='newer', observed_at=NOW-1, valid_until=NOW)
            if index == 0:
                newer['value'] = sold('economy', seat_type='standard')
            else:
                newer['value']['geometry'] = geometry(True)
            data['observations'].append(newer)
            result = evaluate(data)
            leg = result['legs'][0]
            self.assertEqual(result['state'], 'conditional')
            self.assertIn({'id':'newer', 'reason':'expired'}, result['unused_observations'])
            self.assertIn({'id':newer['kind'], 'reason':'superseded'}, result['unused_observations'])
            self.assertFalse(leg['features'])
            if index == 0:
                self.assertIsNone(leg['sold'])
            else:
                self.assertIsNone(leg['configuration'])

    def test_four_widebody_maps_fit_host_and_oversized_graph_refuses_explicitly(self):
        data = fixture()
        rows = [dict(number=n, cabin='business', blocks=[[f'{n}A'], [f'{n}D',f'{n}G'], [f'{n}K']])
                for n in range(1,83)]
        data['plans'][0]['geometry'] = data['observations'][2]['value']['geometry'] = dict(rows=rows)
        for i in range(1,4):
            ref = f'leg-{i}'
            data['segments'].append(segment(ref, operating=f'XX10{i+1}'))
            data['journey'].append(ref)
            for name in ('products','flight_revisions','equipment_revisions'):
                data['context'][name][ref] = data['context'][name]['leg']
            for obs in data['observations'][:3]:
                data['observations'].append(dict(obs, id=f"{obs['id']}-{i}", segment=ref,
                                                 scope=dict(obs['scope'], segments=[ref])))
        result = evaluate(data)
        self.assertEqual([leg['seat_count_by_cabin']['business'] for leg in result['legs']], [328]*4)
        self.assertLess(len(json.dumps(result)), 240000)
        for row in rows:
            row['blocks'] = [[f"{row['number']}{letter}" for letter in 'ABCDEFGHJK']]
        with self.assertRaisesRegex(LayoutError, 'Split by operating segment'):
            evaluate(data)

    def test_generic_equipment_can_be_completed_by_authoritative_subtype(self):
        data = fixture()
        data['observations'][1]['value']['subtype'] = None
        item = observation('equipment', dict(family='A350', subtype='A359', configuration=None), id='seller-equipment', physical=True)
        item['source_kind'] = 'seller'
        data['observations'].append(item)
        leg = evaluate(data)['legs'][0]
        self.assertEqual(leg['state'], 'eligible')
        self.assertEqual(leg['equipment']['subtype'], 'A359')

    def test_cabin_specific_amenities_never_leak_first_class_product_to_business(self):
        data = fixture()
        data['plans'][0]['features'] = {'first': dict(seat_type='suite', privacy_door=True)}
        leg = evaluate(data)['legs'][0]
        self.assertEqual(leg['state'], 'eligible')
        self.assertEqual(leg['features'], {})
        data['observations'][0]['value'] = sold('first', first_kind='domestic', seat_type=None)
        leg = evaluate(data)['legs'][0]
        self.assertIn('sold-cabin-not-in-layout', leg['reasons'])
        self.assertEqual(leg['state'], 'conditional')

    def test_malformed_units_graph_references_and_private_values_raise_safe_errors(self):
        cases = []
        bad = fixture(); bad['observations'][0]['unit'] = 'private@example.invalid'; cases.append(bad)
        bad = fixture(); bad['plans'][0]['geometry']['edges'][0]['to'] = 'missing-seat'; cases.append(bad)
        bad = fixture(); bad['plans'][0]['features']['business']['width'] = dict(value=20, unit='inches'); cases.append(bad)
        bad = fixture(); bad['observations'][0]['value'].update(blocked_middle=True); cases.append(bad)
        bad = fixture(); bad['segments'][0]['source'] = 'private@example.invalid'; cases.append(bad)
        bad = fixture(); bad['observations'][0]['observed_at'] = NOW+1; cases.append(bad)
        for bad in cases:
            with self.subTest(case=cases.index(bad)), self.assertRaises(LayoutError) as caught:
                evaluate(bad)
            self.assertNotIn('private@example.invalid', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
