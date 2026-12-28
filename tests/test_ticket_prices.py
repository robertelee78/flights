"""Synthetic whole-party seller arithmetic; no airline or traveler observations."""
from copy import deepcopy
import json
import unittest

from flights.quotes import QuoteError
from flights.ticket_prices import cash_ticket, evaluate


NOW = 1_900_000_000
OUT = '2030-05-01'
BACK = '2030-05-12'


def scenario():
    directions = {
        'outbound': [dict(id='o1', date=OUT, origin='AAA', destination='BBB',
                          operating='XX900', marketed=['XX900', 'ZZ900']),
                     dict(id='o2', date=OUT, origin='BBB', destination='CCC',
                          operating='YY100', marketed=['YY100'])],
        'return': [dict(id='r1', date=BACK, origin='CCC', destination='BBB',
                        operating='YY101', marketed=['YY101']),
                   dict(id='r2', date=BACK, origin='BBB', destination='AAA',
                        operating='XX901', marketed=['XX901'])],
    }
    party = [dict(traveler_ref='p1', kind='adult', ages={OUT: None, BACK: None}),
             dict(traveler_ref='p2', kind='child', ages={OUT: 9, BACK: 10})]
    design = dict(id='design1', tickets=[
        dict(id='longhaul', segments=['o1', 'r2'], shape='return', slices=[['o1'], ['r2']]),
        dict(id='feeder_out', segments=['o2'], shape='one_way', slices=[['o2']]),
        dict(id='feeder_back', segments=['r1'], shape='one_way', slices=[['r1']]),
    ], boundaries={'outbound': ['same_day_independent'], 'return': ['overnight_independent']})
    payload = dict(market='US', tickets=[offer(directions, party, ticket, amount)
                                       for ticket, amount in zip(design['tickets'], (100000, 10000, 9000))])
    seat = dict(id='seat_line', kind='seat', currency='USD', amount_minor=2500, quantity=2,
                included=False, applies_to=['p1', 'p2', 'o1', 'r2'], locator='seat_observation')
    included = dict(id='included_bag', kind='bag', currency='USD', amount_minor=None, quantity=2,
                    included=True, applies_to=['longhaul'], locator='bag_observation')
    payload['tickets'][0].update(fees=[seat, deepcopy(seat), included],
                                 required=['seat_line', 'included_bag'], displayed_minor=105000)
    bag = dict(id='bag_line', kind='bag', currency='USD', amount_minor=1000, quantity=1,
               included=False, applies_to=['feeder_out'], locator='regional_bag')
    payload['tickets'][1].update(fees=[bag], required=['bag_line'], displayed_minor=11000)
    return directions, party, design, payload


def offer(directions, party, ticket, amount, currency='USD'):
    flights = {leg['id']: leg for legs in directions.values() for leg in legs}
    days = {flights[ref]['date'] for ref in ticket['segments']}
    return dict(id=ticket['id'], segments=list(ticket['segments']), seller='XX', kind='airline',
                confidence='confirmed', locator='synthetic_observation', observed_at=NOW,
                currency=currency, party=[p['traveler_ref'] for p in party], available=len(party),
                base_minor=amount, displayed_minor=amount, taxes_included=True, fees=[], required=[],
                path='exact_offer_recipe',
                terms=dict(change='permitted', refund='restricted', bags='one', boarding='priority',
                           seats='paid', restrictions='none'),
                flight_evidence=[dict(id=ref, date=flights[ref]['date'], operating=flights[ref]['operating'],
                                      marketed=flights[ref]['marketed'][0], cabin='business', brand='flex',
                                      equipment='confirmed') for ref in ticket['segments']],
                party_ages={p['traveler_ref']: {day: p['ages'][day] for day in sorted(days)} for p in party},
                protection='protected', inventory_changed=False, mandatory_costs_complete=True)


class TicketPriceTests(unittest.TestCase):
    def setUp(self):
        self.directions, self.party, self.design, self.payload = scenario()

    def evaluate(self, now=NOW):
        return evaluate(self.directions, self.party, self.design, self.payload, now)

    def test_longhaul_return_and_two_feeders_hand_arithmetic(self):
        result = self.evaluate()
        self.assertEqual(result['total_minor'], 100000 + 2500 * 2 + 10000 + 1000 + 9000)
        self.assertEqual([row['shape'] for row in result['tickets']], ['return', 'one_way', 'one_way'])
        self.assertEqual([line['subtotal_minor'] for line in result['tickets'][0]['lines']], [5000, 0])
        self.assertEqual(result['native_subtotals'][0]['total_minor'], 125000)
        self.assertEqual(result['boundaries'], self.design['boundaries'])
        self.assertTrue(result['separate_ticket_exposure'])
        self.assertFalse(result['protection_across_purchases'])
        self.assertFalse(result['review_verified'])
        self.assertEqual(result['state'], 'current')
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_multi_city_ticket_is_whole_party_offer_not_segment_minima(self):
        ticket = dict(id='feeders', segments=['o2', 'r1'], shape='multi_city', slices=[['o2'], ['r1']])
        self.design['tickets'][1:] = [ticket]
        self.payload['tickets'][1:] = [offer(self.directions, self.party, ticket, 18000)]
        result = self.evaluate()
        self.assertEqual(result['total_minor'], 105000 + 18000)
        self.assertEqual(result['tickets'][1]['slices'], [['o2'], ['r1']])

    def test_protected_mixed_operator_direction_uses_seller_complete_amount(self):
        self.design['tickets'] = [dict(id='through', segments=['o1', 'o2', 'r1', 'r2'],
                                       shape='return', slices=[['o1', 'o2'], ['r1', 'r2']])]
        self.design['boundaries'] = dict(outbound=['protected'], return_=['overnight_protected'])
        self.design['boundaries']['return'] = self.design['boundaries'].pop('return_')
        self.payload['tickets'] = [offer(self.directions, self.party, self.design['tickets'][0], 128765)]
        result = self.evaluate()
        self.assertEqual(result['total_minor'], 128765)
        self.assertFalse(result['separate_ticket_exposure'])
        self.assertEqual(result['tickets'][0]['protection'], 'protected')

    def test_unpriced_regional_component_never_disappears_or_yields_total(self):
        self.payload['tickets'].pop(1)
        result = self.evaluate()
        self.assertIsNone(result['total_minor'])
        self.assertIn('missing_ticket_offer', result['reasons'])
        missing = result['tickets'][1]
        self.assertEqual(missing['segments'], ['o2'])
        self.assertIsNone(missing['currency'])
        self.assertIsNone(result['current_until'])
        self.assertEqual(result['native_subtotals'][0]['known_subtotal_minor'], 114000)
        self.assertFalse(result['lowest_total_eligible'])

    def test_null_total_preserves_partial_currency_but_blocks_complete_subtotal(self):
        self.payload['tickets'][1].update(base_minor=None, displayed_minor=None)
        result = self.evaluate()
        self.assertIsNone(result['total_minor'])
        native = result['native_subtotals'][0]
        self.assertIsNone(native['total_minor'])
        self.assertEqual(native['known_subtotal_minor'], 114000)
        self.assertFalse(native['complete'])

    def test_conflicting_fee_repeats_and_actual_scopes(self):
        self.payload['tickets'][0]['fees'][1]['quantity'] = 3
        result = self.evaluate()
        self.assertIn('conflicting_charge', result['reasons'])
        self.assertIsNone(result['total_minor'])
        self.payload['tickets'][0]['fees'][1]['quantity'] = 2
        # Same seller line label on a different ticket is not a shared charge.
        self.payload['tickets'][1]['fees'][0]['id'] = 'seat_line'
        self.payload['tickets'][1]['required'] = ['seat_line']
        self.assertEqual(self.evaluate()['total_minor'], 125000)
        self.payload['tickets'][1]['fees'][0]['applies_to'] = ['r2']
        with self.assertRaises(QuoteError):
            self.evaluate()

    def test_multiple_currencies_remain_native_no_payable_or_savings_total(self):
        self.payload['tickets'][2]['currency'] = 'EUR'
        result = self.evaluate()
        self.assertEqual([(r['currency'], r['total_minor']) for r in result['native_subtotals']],
                         [('EUR', 9000), ('USD', 116000)])
        self.assertIsNone(result['currency'])
        self.assertIsNone(result['total_minor'])
        self.assertFalse(result['savings_eligible'])
        self.assertFalse(result['lowest_total_eligible'])
        self.assertIn('mixed_currencies', result['reasons'])

    def add_fx(self):
        self.payload['tickets'][2]['currency'] = 'EUR'
        self.payload['fx'] = dict(currency='USD', rates=[dict(from_currency='EUR', to_currency='USD',
            numerator=11, denominator=10, kind='central_bank', locator='synthetic_reference_rate',
            observed_at=NOW, confidence='confirmed')])

    def test_sourced_indicative_fx_uses_minor_unit_rational_and_never_becomes_payable(self):
        self.add_fx()
        result = self.evaluate()
        converted = result['indicative_conversion']
        self.assertEqual(converted['total_minor'], 116000 + 9900)
        self.assertEqual(converted['label'], 'indicative_not_payable')
        self.assertFalse(converted['payable'])
        self.assertFalse(converted['savings_eligible'])
        self.assertIsNone(result['total_minor'])
        self.payload['tickets'][2].update(base_minor=5, displayed_minor=5)
        self.payload['fx']['rates'][0].update(numerator=1, denominator=2)
        self.assertEqual(self.evaluate()['indicative_conversion']['total_minor'], 116003)

    def test_fx_missing_stale_unsupported_or_partial_cannot_create_estimate(self):
        for change, reason in [({'kind': 'estimate'}, 'unconfirmed_fx_source'),
                               ({'observed_at': NOW - 86400}, 'stale_or_future_fx'),
                               ({'observed_at': NOW + 1}, 'stale_or_future_fx')]:
            with self.subTest(change=change):
                self.setUp()
                self.add_fx()
                self.payload['fx']['rates'][0].update(change)
                converted = self.evaluate()['indicative_conversion']
                self.assertIsNone(converted['total_minor'])
                self.assertIn(reason, converted['reasons'])
        self.payload['fx']['rates'] = []
        self.assertIn('missing_fx_rate', self.evaluate()['indicative_conversion']['reasons'])
        self.payload['tickets'].pop(1)
        self.assertIn('incomplete_native_totals', self.evaluate()['indicative_conversion']['reasons'])

    def test_full_party_ages_include_birthday_on_each_ticket_date(self):
        longhaul = self.payload['tickets'][0]
        longhaul['party_ages']['p2'][BACK] = 9
        result = self.evaluate()
        self.assertIn('party_age_mismatch', result['reasons'])
        self.assertIsNone(result['total_minor'])
        longhaul['party_ages']['p2'][BACK] = 10
        longhaul.update(party=['p1'], fees=[], required=[], displayed_minor=100000)
        result = self.evaluate()
        self.assertIn('insufficient_party_inventory', result['reasons'])
        self.assertIn('party_age_mismatch', result['reasons'])
        self.assertIsNone(result['total_minor'])

    def test_unknown_child_age_even_if_quoted_is_not_known_price(self):
        self.party[1]['ages'][OUT] = None
        for row in self.payload['tickets']:
            if OUT in row['party_ages']['p2']:
                row['party_ages']['p2'][OUT] = None
        result = self.evaluate()
        self.assertIn('unknown_party_age', result['reasons'])
        self.assertIsNone(result['total_minor'])

    def test_dated_operating_and_marketed_flight_identity_required(self):
        for change, reason in [({'operating': None}, 'missing_operating_identity'),
                               ({'marketed': None}, 'missing_marketed_identity'),
                               ({'operating': 'XX999'}, 'flight_identity_changed'),
                               ({'marketed': 'ZZ999'}, 'flight_identity_changed'),
                               ({'date': BACK}, 'flight_identity_changed'),
                               ({'equipment': 'unknown'}, 'equipment_gap'),
                               ({'cabin': 'economy'}, 'cabin_or_brand_gap'),
                               ({'brand': 'unknown'}, 'cabin_or_brand_gap')]:
            with self.subTest(change=change):
                original = deepcopy(self.payload['tickets'][0]['flight_evidence'][0])
                self.payload['tickets'][0]['flight_evidence'][0].update(change)
                result = self.evaluate()
                self.assertIn(reason, result['reasons'])
                self.assertIsNone(result['total_minor'])
                self.assertLessEqual(result['tickets'][0]['compare_until'], NOW)
                self.payload['tickets'][0]['flight_evidence'][0] = original
        self.payload['tickets'][0]['flight_evidence'][0]['marketed'] = 'ZZ900'
        self.assertEqual(self.evaluate()['total_minor'], 125000)

    def test_protection_applies_to_onward_connections_not_two_nonstops(self):
        for value, reason in [('unknown','unknown_protection'),('unprotected','unprotected_ticket')]:
            self.payload['tickets'][0]['protection'] = value
            self.assertEqual(self.evaluate()['total_minor'],125000)
            through = dict(id='both',segments=['o1','o2'],shape='one_way',slices=[['o1','o2']])
            price = offer(self.directions,self.party,through,10000)
            price['protection'] = value
            row = cash_ticket(self.directions,self.party,through,price,'US',NOW)
            self.assertIn(reason,row['reasons'])
            self.assertIsNone(row['total_minor'])

    def test_inventory_terms_path_mandatory_costs_and_seller_fail_closed(self):
        for change, reason in [({'available': 1}, 'insufficient_party_inventory'),
                               ({'available': None}, 'unknown_inventory'),
                               ({'inventory_changed': True}, 'inventory_changed'),
                               ({'inventory_changed': None}, 'unknown_inventory_change'),
                               ({'mandatory_costs_complete': False}, 'incomplete_mandatory_costs'),
                               ({'taxes_included': False}, 'tax_or_mandatory_charge_missing'),
                               ({'kind': 'agency'}, 'not_confirmed_airline_evidence'),
                               ({'requires_login': True}, 'requires_login'),
                               ({'confidence': 'unknown'}, 'not_confirmed_airline_evidence'),
                               ({'path': None}, 'no_exact_booking_path'),
                               ({'displayed_minor': None}, 'missing_displayed_total'),
                               ({'displayed_minor': 100001}, 'seller_total_changed'),
                               ({'required': ['absent']}, 'missing_supplement')]:
            with self.subTest(change=change):
                original = deepcopy(self.payload['tickets'][0])
                self.payload['tickets'][0].update(change)
                result = self.evaluate()
                self.assertIn(reason, result['reasons'])
                self.assertIsNone(result['total_minor'])
                self.payload['tickets'][0] = original
        self.payload['tickets'][0]['terms']['refund'] = 'unknown'
        self.assertIn('incomplete_terms', self.evaluate()['reasons'])
        self.payload['tickets'][0]['fees'][0]['amount_minor'] = None
        self.payload['tickets'][0]['fees'][1]['amount_minor'] = None
        self.assertIn('unknown_supplement', self.evaluate()['reasons'])

    def test_fee_currency_does_not_create_an_unjustified_native_total(self):
        self.payload['tickets'][1]['fees'][0]['currency'] = 'EUR'
        self.assertIn('currency_mismatch', self.evaluate()['reasons'])
        self.assertIsNone(self.evaluate()['total_minor'])

    def test_two_clocks_exact_boundaries_and_independent_seller_expiry(self):
        for age, state in [(899, 'current'), (900, 'as_observed'), (86399, 'as_observed'), (86400, 'stale')]:
            with self.subTest(age=age):
                result = self.evaluate(NOW + age)
                self.assertEqual(result['state'], state)
                self.assertEqual(result['total_minor'], None if state == 'stale' else 125000)
        self.payload['tickets'][1]['valid_until'] = NOW + 120
        result = self.evaluate()
        self.assertEqual(result['current_until'], NOW + 120)
        self.assertEqual(result['compare_until'], NOW + 120)
        self.assertEqual(result['tickets'][0]['current_until'], NOW + 900)
        self.assertEqual(self.evaluate(NOW + 120)['state'], 'stale')
        self.payload['tickets'][1]['invalidated'] = True
        self.assertIsNone(self.evaluate()['total_minor'])

    def test_future_observation_cannot_price_current_ticket(self):
        self.payload['tickets'][0]['observed_at'] = NOW + 1
        self.assertIn('future_observation', self.evaluate()['reasons'])
        self.assertIsNone(self.evaluate()['total_minor'])

    def test_reject_lost_or_duplicate_segment_extra_offer_and_wrong_order(self):
        for mutate in [lambda: self.payload['tickets'][0]['segments'].pop(),
                       lambda: self.payload['tickets'][0]['flight_evidence'].pop(),
                       lambda: self.design['tickets'][0]['segments'].reverse(),
                       lambda: self.design['tickets'].pop(),
                       lambda: self.payload['tickets'].append(deepcopy(self.payload['tickets'][0])),
                       lambda: self.payload['tickets'][0].update(id='unknown_ticket')]:
            with self.subTest(mutate=mutate), self.assertRaises(QuoteError):
                self.setUp()
                mutate()
                self.evaluate()

    def test_safe_schema_rejects_amounts_and_sensitive_locators(self):
        for change in [dict(base_minor=True), dict(base_minor=-1), dict(base_minor=1.5),
                       dict(locator='not an opaque label'), dict(path='https://invalid.example/offer'),
                       dict(available=True), dict(unexpected='value')]:
            with self.subTest(change=change), self.assertRaises(QuoteError):
                original = deepcopy(self.payload['tickets'][0])
                try:
                    self.payload['tickets'][0].update(change)
                    self.evaluate()
                finally:
                    self.payload['tickets'][0] = original

    def test_cash_component_reused_without_adding_other_tickets(self):
        original = deepcopy((self.directions, self.party, self.design, self.payload))
        result = cash_ticket(self.directions, self.party, self.design['tickets'][0],
                             self.payload['tickets'][0], 'US', NOW)
        self.assertEqual(result['total_minor'], 105000)
        self.assertEqual(result['currency'], 'USD')
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['current_until'], NOW + 900)
        self.assertEqual(result['compare_until'], NOW + 86400)
        self.assertEqual((self.directions, self.party, self.design, self.payload), original)
        missing = cash_ticket(self.directions, self.party, self.design['tickets'][0], None, 'US', NOW)
        self.assertIsNone(missing['total_minor'])
        self.assertEqual(missing['reasons'], ['missing_ticket_offer'])


if __name__ == '__main__':
    unittest.main()
