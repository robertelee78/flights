"""Synthetic multi-program award economics; no live or personal observations."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import unittest

from flights.awards import evaluate
from flights.quotes import QuoteError


NOW = 1_900_000_000
DAY = '2030-05-01'
VERIFIED = datetime.fromtimestamp(NOW, timezone.utc).date().isoformat()
DELTA = 'delta_skymiles'
VIRGIN = 'virgin_atlantic_flying_club'


def evidence(source='airline'):
    return dict(source_kind=source, locator='synthetic_source', observed_at=NOW,
                verified_on=VERIFIED, valid_until=NOW + 3600, confidence='confirmed',
                terms='synthetic_terms_v1', status='current')


def edge(ref, kind, origin, destination):
    return dict(id=ref, kind=kind, **{'from': origin, 'to': destination}, market='US',
                **evidence('bank' if kind == 'bank_transfer' else 'airline'))


def scenario():
    directions = {'outbound': [dict(id='long', date=DAY, operating='XX900', marketed=['ZZ900'],
                                       origin='AAA', destination='BBB'),
                               dict(id='regional', date=DAY, operating='YY100', marketed=['YY100'],
                                    origin='BBB', destination='CCC')]}
    party = [dict(traveler_ref='p1', kind='adult', ages={DAY: None}),
             dict(traveler_ref='p2', kind='child', ages={DAY: 9})]
    design = dict(id='synthetic_design', tickets=[
        dict(id='t1', segments=['long'], shape='one_way', slices=[['long']]),
        dict(id='t2', segments=['regional'], shape='one_way', slices=[['regional']])],
        boundaries={'outbound': ['same_day_independent']})
    edges = [edge('dx', 'redemption', DELTA, 'XX'), edge('dy', 'redemption', DELTA, 'YY'),
             edge('vx', 'redemption', VIRGIN, 'XX'), edge('vy', 'redemption', VIRGIN, 'YY'),
             edge('ad', 'bank_transfer', 'amex_membership_rewards', DELTA),
             edge('av', 'bank_transfer', 'amex_membership_rewards', VIRGIN),
             edge('as', 'bank_transfer', 'amex_membership_rewards', 'synthetic_air'),
             edge('sx', 'redemption', 'synthetic_air', 'XX')]
    coverage = [dict(scope=scope, members=members, complete=True, **evidence(source))
                for scope, members, source in (
                    ('delta_redemption', ['XX', 'YY'], 'airline'),
                    ('virgin_redemption', ['XX', 'YY'], 'airline'),
                    ('amex_airline_transfer', [DELTA, VIRGIN, 'synthetic_air'], 'bank'))]
    roster = dict(market='US', edges=edges, coverage=coverage, gaps=[])
    cash = cash_offer(directions, party, design['tickets'][1], 12000)
    award = award_entry(directions, party, design['tickets'][0], DELTA, 'dx', 60001)
    return directions, party, design, dict(market='US', roster=roster,
        offers=[award, dict(ticket_id='t2', payment='cash', offer=cash)])


def cash_offer(directions, party, ticket, amount):
    flights = {leg['id']: leg for legs in directions.values() for leg in legs}
    return dict(id=ticket['id'], segments=ticket['segments'][:], seller='synthetic_seller',
                kind='airline', locator='synthetic_offer', observed_at=NOW, confidence='confirmed',
                currency='USD', party=[p['traveler_ref'] for p in party], available=2,
                base_minor=amount, displayed_minor=amount, taxes_included=True, fees=[], required=[],
                path='synthetic_exact_offer', terms=dict(change='restricted', refund='restricted',
                bags='one', boarding='priority', seats='included', restrictions='none'),
                flight_evidence=[dict(id=ref, date=DAY, operating=flights[ref]['operating'],
                marketed=flights[ref]['marketed'][0], cabin='business', brand='synthetic_brand',
                equipment='confirmed') for ref in ticket['segments']],
                party_ages={p['traveler_ref']: {DAY: p['ages'][DAY]} for p in party},
                protection='protected', inventory_changed=False, mandatory_costs_complete=True)


def award_entry(directions, party, ticket, program, edge_id, points):
    offer = cash_offer(directions, party, ticket, 7500)
    offer['seller'] = program
    return dict(ticket_id=ticket['id'], payment='award', offer=offer, program=program,
                inventory_program=program, points=points, displayed_points=points,
                cash_charges=[dict(id='tax', kind='tax', currency='USD', amount_minor=2000),
                              dict(id='surcharge', kind='carrier_surcharge', currency='USD', amount_minor=5000),
                              dict(id='fee', kind='other', currency='USD', amount_minor=500)],
                charge_coverage=dict(tax=True, carrier_surcharge=True, other=True),
                terms_changed=False, redemption_edges=[dict(segment=ref, edge_id=edge_id)
                                                      for ref in ticket['segments']])


def funding():
    return dict(edge_id='ad', ratio=dict(bank_units=3, program_units=2), increment=1000,
                minimum=10000, eligible=True, promotion='none',
                delay=dict(min_seconds=60, max_seconds=172800),
                fees=[dict(currency='USD', fixed_minor=100, per_increment_minor=5)],
                **evidence('bank'))


class AwardTests(unittest.TestCase):
    def setUp(self):
        self.directions, self.party, self.design, self.payload = scenario()

    def run_awards(self, now=NOW):
        return evaluate(self.directions, self.party, self.design, self.payload, now)

    def test_malformed_charge_kind_is_a_quote_refusal(self):
        for value in (['tax'], {'tax':True}):
            self.payload['offers'][0]['cash_charges'][0]['kind'] = value
            with self.assertRaisesRegex(QuoteError,'Unknown award cash charge kind'):
                self.run_awards()

    def test_mixed_award_longhaul_cash_regional_keeps_cash_categories_and_units(self):
        original = deepcopy((self.directions, self.party, self.design, self.payload))
        result = self.run_awards()
        self.assertEqual(result['payment_basis'], 'mixed')
        self.assertEqual(result['native_cash_totals'], [dict(unit='USD', known_subtotal=19500,
            total=19500, complete=True, tickets=['t1', 't2'])])
        self.assertEqual(result['native_points_totals'][0]['total'], 60001)
        self.assertEqual(result['tickets'][0]['cash_charges'][1]['kind'], 'carrier_surcharge')
        self.assertTrue(result['roster']['complete_within_scope'])
        self.assertFalse(result['savings_eligible'])
        self.assertFalse(result['cross_basis_dominance'])
        self.assertFalse(result['transaction_authority'])
        self.assertEqual(result['state'], 'current')
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual((self.directions, self.party, self.design, self.payload), original)

    def test_two_programs_on_identical_partner_flight_are_independent_inventory(self):
        delta = self.run_awards()
        entry = self.payload['offers'][0]
        entry.update(program=VIRGIN, inventory_program=VIRGIN, points=40000, displayed_points=40000)
        entry['offer']['seller'] = VIRGIN
        entry['redemption_edges'][0]['edge_id'] = 'vx'
        virgin = self.run_awards()
        self.assertEqual(virgin['native_points_totals'][0]['unit'], VIRGIN)
        self.assertNotEqual(delta['comparison_class'], virgin['comparison_class'])
        entry['inventory_program'] = DELTA
        self.assertIn('program_inventory_mismatch', self.run_awards()['reasons'])
        entry['inventory_program'] = VIRGIN
        entry['offer']['available'] = 1
        self.assertIsNone(self.run_awards()['native_points_totals'][0]['total'])

    def test_cash_only_basis_cannot_share_an_award_comparison_class(self):
        mixed = self.run_awards()
        self.payload['offers'][0] = dict(ticket_id='t1', payment='cash',
            offer=cash_offer(self.directions, self.party, self.design['tickets'][0], 100000))
        cash = self.run_awards()
        self.assertEqual(cash['payment_basis'], 'cash')
        self.assertEqual(cash['native_points_totals'], [])
        self.assertEqual(cash['native_cash_totals'][0]['total'], 112000)
        self.assertNotEqual(cash['comparison_class'], mixed['comparison_class'])
        self.assertFalse(cash['cross_basis_dominance'])

    def test_award_only_multiple_programs_never_sum_or_convert_points(self):
        self.payload['offers'][1] = award_entry(self.directions, self.party,
            self.design['tickets'][1], VIRGIN, 'vy', 30000)
        result = self.run_awards()
        self.assertEqual(result['payment_basis'], 'award')
        self.assertEqual([(p['unit'], p['total']) for p in result['native_points_totals']],
                         [(DELTA, 60001), (VIRGIN, 30000)])
        self.assertNotIn('total_points', result)
        self.assertFalse(result['cross_program_sum'])

    def test_current_amex_airline_program_is_supported_without_baked_partner_list(self):
        self.payload['offers'][0] = award_entry(self.directions, self.party,
            self.design['tickets'][0], 'synthetic_air', 'sx', 55000)
        result = self.run_awards()
        self.assertEqual(result['native_points_totals'][0]['total'], 55000)
        self.assertIn('synthetic_air', result['roster']['programs'])
        self.payload['roster']['edges'][-2]['status'] = 'changed'
        self.assertIn('program_outside_current_roster', self.run_awards()['reasons'])

    def test_missing_roster_scope_and_source_gaps_never_claim_complete(self):
        self.payload['roster']['coverage'].pop()
        self.payload['roster']['gaps'] = ['public_directory_blocked']
        result = self.run_awards()
        self.assertEqual(result['coverage_gaps'], ['amex_airline_transfer', 'public_directory_blocked'])
        self.assertFalse(result['roster']['complete_within_scope'])
        self.assertEqual(result['native_points_totals'][0]['total'], 60001)

    def test_earning_transfer_marketing_and_chart_are_not_redemption_inventory(self):
        for field, value in [('kind', 'earning'), ('kind', 'bank_transfer'), ('to', 'ZZ'),
                             ('confidence', 'inferred'), ('status', 'incompatible'),
                             ('terms', 'unknown'), ('market', 'GB'), ('valid_until', NOW),
                             ('valid_until', None)]:
            with self.subTest(field=field, value=value):
                _, _, _, fresh = scenario()
                self.payload = fresh
                self.payload['roster']['edges'][0][field] = value
                result = self.run_awards()
                self.assertIn('missing_current_redemption_relationship', result['reasons'])
                self.assertIsNone(result['native_points_totals'][0]['total'])
                self.assertIn('delta_redemption', result['coverage_gaps'])

    def test_incomplete_changed_and_login_only_award_evidence_blocks_whole_party_total(self):
        changes = [('available', 1, 'insufficient_party_inventory'),
                   ('available', None, 'unknown_inventory'), ('requires_login', True, 'requires_login'),
                   ('inventory_changed', True, 'inventory_changed'),
                   ('mandatory_costs_complete', None, 'incomplete_mandatory_costs'),
                   ('displayed_minor', 9999, 'seller_total_changed'),
                   ('path', None, 'no_exact_booking_path')]
        for field, value, reason in changes:
            with self.subTest(field=field):
                self.payload = scenario()[3]
                self.payload['offers'][0]['offer'][field] = value
                result = self.run_awards()
                self.assertIn(reason, result['reasons'])
                self.assertIsNone(result['native_points_totals'][0]['total'])
                self.assertIsNone(result['native_cash_totals'][0]['total'])

    def test_age_flight_cabin_and_seat_scope_are_exact(self):
        offer = self.payload['offers'][0]['offer']
        offer['party_ages']['p2'][DAY] = 10
        self.assertIn('party_age_mismatch', self.run_awards()['reasons'])
        offer['party_ages']['p2'][DAY] = 9
        offer['flight_evidence'][0]['operating'] = 'XX901'
        self.assertIn('flight_identity_changed', self.run_awards()['reasons'])
        offer['flight_evidence'][0]['operating'] = 'XX900'
        offer['flight_evidence'][0]['cabin'] = 'economy'
        self.assertIn('cabin_or_brand_gap', self.run_awards()['reasons'])
        offer['flight_evidence'][0]['cabin'] = 'business'
        offer['fees'] = [dict(id='seat', kind='seat', currency='USD', amount_minor=500,
            quantity=2, included=False, applies_to=['regional'], locator='synthetic_seat')]
        offer['required'] = ['seat']
        with self.assertRaises(QuoteError):
            self.run_awards()

    def test_seat_extras_count_once_beyond_separately_disclosed_award_cash_charges(self):
        offer = self.payload['offers'][0]['offer']
        fee = dict(id='seat', kind='seat', currency='USD', amount_minor=500,
            quantity=2, included=False, applies_to=['p1', 'p2', 'long'], locator='synthetic_seat')
        offer.update(fees=[fee, deepcopy(fee)], required=['seat'], displayed_minor=8500)
        result = self.run_awards()
        self.assertEqual(result['native_cash_totals'][0]['total'], 20500)
        self.assertEqual(result['tickets'][0]['cash_charges'][0]['amount_minor'], 2000)
        self.assertEqual(result['tickets'][0]['lines'][0]['subtotal_minor'], 1000)

    def test_missing_or_changed_award_cash_charge_is_not_zero(self):
        award = self.payload['offers'][0]
        award['charge_coverage']['carrier_surcharge'] = None
        self.assertIn('missing_cash_charge_coverage', self.run_awards()['reasons'])
        award['charge_coverage']['carrier_surcharge'] = True
        award['cash_charges'][1]['amount_minor'] = None
        self.assertIn('missing_cash_charge', self.run_awards()['reasons'])
        award['cash_charges'][1]['amount_minor'] = 4000
        self.assertIn('cash_charge_total_mismatch', self.run_awards()['reasons'])
        award['cash_charges'][1]['amount_minor'] = 5000
        award['cash_charges'].append(deepcopy(award['cash_charges'][0]))
        self.assertEqual(self.run_awards()['native_cash_totals'][0]['total'], 19500)
        award['cash_charges'][-1]['amount_minor'] = 100
        self.assertIn('conflicting_cash_charge', self.run_awards()['reasons'])

    def test_points_changed_terms_changed_and_missing_component(self):
        entry = self.payload['offers'][0]
        entry['displayed_points'] = 50000
        self.assertIn('points_changed', self.run_awards()['reasons'])
        entry['displayed_points'] = 60001
        entry['terms_changed'] = True
        self.assertIn('changed_terms', self.run_awards()['reasons'])
        self.payload['offers'].pop(1)
        result = self.run_awards()
        self.assertEqual(result['payment_basis'], 'unknown')
        self.assertIn('missing_ticket_offer', result['reasons'])
        self.assertIsNone(result['current_until'])
        self.assertEqual(result['tickets'][1]['segments'], ['regional'])
        self.assertIsNone(result['native_cash_totals'][0]['total'])
        self.assertFalse(result['native_cash_totals'][0]['complete'])

    def test_mixed_currencies_preserve_native_cash_without_conversion(self):
        self.payload['offers'][1]['offer']['currency'] = 'EUR'
        result = self.run_awards()
        self.assertEqual([(r['unit'], r['total']) for r in result['native_cash_totals']],
                         [('EUR', 12000), ('USD', 7500)])
        self.assertNotIn('total_minor', result)

    def test_funding_ceil_ratio_minimum_increment_fees_delay_and_no_balance(self):
        self.payload['transfers'] = [funding()]
        result = self.run_awards()
        item = result['funding'][0]
        self.assertEqual(item['bank_points'], 91000)
        self.assertEqual(item['funded_program_points'], 60666)
        self.assertEqual(item['fee_totals'], [dict(currency='USD', total_minor=555)])
        self.assertTrue(item['transfer_delay_risk'])
        self.assertTrue(item['irreversible_risk'])
        self.assertFalse(item['balances_assumed'])
        self.assertFalse(item['availability_guaranteed'])
        self.payload['transfers'][0]['minimum'] = 100001
        self.assertEqual(self.run_awards()['funding'][0]['bank_points'], 101000)

    def test_zero_point_award_needs_no_bank_transfer_or_funding_fees(self):
        self.payload['offers'][0].update(points=0, displayed_points=0)
        self.payload['transfers'] = [funding()]
        item = self.run_awards()['funding'][0]
        self.assertEqual(item['bank_points'], 0)
        self.assertEqual(item['funded_program_points'], 0)
        self.assertEqual(item['fee_totals'], [])

    def test_unknown_ineligible_stale_incompatible_funding_never_assumes_terms(self):
        for key, value, reason in [('ratio', None, 'unknown_ratio'),
                ('increment', None, 'unknown_increment'), ('minimum', None, 'unknown_minimum'),
                ('eligible', None, 'unknown_eligibility'), ('eligible', False, 'ineligible'),
                ('promotion', None, 'unknown_promotion'), ('promotion', 'unknown', 'unknown_promotion'),
                ('promotion', 'conflicting', 'unknown_promotion'), ('terms', 'other_terms', 'incompatible_terms'),
                ('valid_until', NOW, 'stale'), ('valid_until', None, 'unknown_validity'),
                ('status', 'changed', 'changed_terms')]:
            with self.subTest(key=key, value=value):
                data = funding()
                data[key] = value
                self.payload['transfers'] = [data]
                item = self.run_awards()['funding'][0]
                self.assertIn(reason, item['reasons'])
                self.assertIsNone(item['bank_points'])
        data = funding()
        data['delay']['max_seconds'] = None
        data['fees'][0]['fixed_minor'] = None
        self.payload['transfers'] = [data]
        item = self.run_awards()['funding'][0]
        self.assertIn('unknown_transfer_timing', item['reasons'])
        self.assertIn('unknown_transfer_fee', item['reasons'])
        self.assertIsNone(item['bank_points'])

    def test_inventory_clock_and_relationship_clock_bound_results(self):
        self.payload['roster']['edges'][0]['valid_until'] = NOW + 100
        self.assertEqual(self.run_awards()['current_until'], NOW + 100)
        self.assertIn('missing_current_redemption_relationship', self.run_awards(NOW + 100)['reasons'])
        self.payload = scenario()[3]
        self.assertEqual(self.run_awards(NOW + 900)['state'], 'as_observed')
        self.assertIn('stale', self.run_awards(NOW + 3600)['roster']['edges'][0]['reasons'])
        self.assertIn('stale', self.run_awards(NOW + 86400)['reasons'])
        self.payload['transfers'] = [funding()]
        item = self.run_awards(NOW + 900)['funding'][0]
        self.assertIn('transfer_terms_not_current', item['reasons'])
        self.assertIsNone(item['bank_points'])

    def test_duplicate_partitions_split_party_wrong_order_and_unsafe_inputs_rejected(self):
        original = deepcopy(self.design)
        self.design['tickets'][1]['segments'] = ['long']
        self.design['tickets'][1]['slices'] = [['long']]
        with self.assertRaises(QuoteError):
            self.run_awards()
        self.design = original
        self.payload['offers'][0]['offer']['party'] = ['p1']
        self.assertIn('insufficient_party_inventory', self.run_awards()['reasons'])
        self.payload['roster']['edges'][0]['locator'] = 'https://example.invalid/private'
        with self.assertRaises(QuoteError):
            self.run_awards()


if __name__ == '__main__':
    unittest.main()
