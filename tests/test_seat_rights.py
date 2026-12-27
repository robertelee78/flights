"""Synthetic seller entitlement and fee scenarios using the accepted layout graph."""
from copy import deepcopy
import unittest

from flights.layout import evaluate
from flights.seat_rights import RightsError, price, resolve
from test_layout import NOW, fixture


def record(status='included', fee_id=None, amount_minor=0):
    return dict(status=status, fee_id=fee_id, amount_minor=amount_minor)


def sample():
    payload = fixture()
    return evaluate(payload)['legs'][0], payload['context']


def evidence(kind='seat_rights', *, physical=False, **changes):
    leg, context = sample()
    scope = dict(ticket=None if physical else context['ticket'], segments=[leg['segment']],
                 party=[] if physical else context['party'], market=None if physical else context['market'],
                 access='public', travel_date=leg['date'], seller=None if physical else leg['seller'],
                 product=None if physical else leg['product'], flight_revision=leg['flight_revision'],
                 equipment_revision=leg['equipment_revision'], configuration=leg['configuration'], map_revision='map-1')
    if kind == 'seat_rights':
        value = dict(currency='USD', seats={seat['id']: record() for seat in leg['seat_graph']['nodes']})
    else:
        value = dict(selection='available', seats={seat['id']: 'available' for seat in leg['seat_graph']['nodes']})
    return dict(dict(id=kind, kind=kind, segment=leg['segment'], value=value,
                     unit='seat_entitlement' if kind == 'seat_rights' else 'seat_availability',
                     source_kind='operator' if physical else 'seller', locator='seller-map',
                     observed_at=NOW-10, scope=scope, confidence='confirmed'), **changes)


def resolved(items):
    leg, context = sample()
    return resolve(leg, context, items, NOW, 'USD')


class SeatRights(unittest.TestCase):
    def test_exact_sale_inclusion_is_zero_additional_cost_not_seat_authority(self):
        result = resolved([evidence()])
        self.assertEqual(result['gaps'], [])
        self.assertEqual(result['map_revision'], 'map-1')
        self.assertEqual(result['locator'], 'seller-map')
        self.assertEqual(result['observed_at'], NOW-10)
        self.assertEqual(price({'adult': '1D', 'child': '1G'}, result['seats'], 'USD'),
                         dict(total_minor=0, lines=[], gaps=[], selectable=True))

    def test_paid_pair_charges_one_exact_seller_line(self):
        item = evidence()
        for seat in ('1D', '1G'):
            item['value']['seats'][seat] = record('paid', 'pair-line', 9000)
        output = price({'adult': '1D', 'child': '1G'}, resolved([item])['seats'], 'USD')
        self.assertEqual(output, dict(total_minor=9000,
            lines=[dict(fee_id='pair-line', amount_minor=9000, currency='USD', seats=['1D', '1G'],
                        travelers=['adult', 'child'])], gaps=[], selectable=True))

    def test_distinct_lines_are_not_merged_by_equal_amount(self):
        item = evidence()
        item['value']['seats']['1D'] = record('paid', 'adult-line', 9000)
        item['value']['seats']['1G'] = record('paid', 'child-line', 9000)
        output = price({'adult': '1D', 'child': '1G'}, resolved([item])['seats'], 'USD')
        self.assertEqual(output['total_minor'], 18000)
        self.assertEqual([line['fee_id'] for line in output['lines']], ['adult-line', 'child-line'])

    def test_partner_operator_map_never_grants_seller_entitlement(self):
        result = resolved([evidence('seat_map', physical=True)])
        self.assertIn('seller-entitlement-unverified', result['gaps'])
        self.assertTrue(all(seat['status'] == 'unknown' for seat in result['seats'].values()))
        output = price({'adult': '1D', 'child': '1G'}, result['seats'], 'USD')
        self.assertIsNone(output['total_minor'])
        self.assertFalse(output['selectable'])

    def test_operator_cannot_claim_seller_rights_even_with_matching_sale_scope(self):
        result = resolved([evidence(source_kind='operator')])
        self.assertIn('seat-non-authoritative-source', result['gaps'])
        self.assertEqual(result['seats']['1D']['status'], 'unknown')

    def test_missing_map_is_unknown_not_occupied(self):
        result = resolved([])
        self.assertIn('seat-map-unverified', result['gaps'])
        self.assertIsNone(result['map_revision'])
        self.assertIsNone(result['observed_at'])
        self.assertIsNone(result['locator'])
        self.assertEqual(result['seats']['1D'], record('unknown', None, None))

    def test_omitted_seller_seat_is_unknown_not_free(self):
        item = evidence()
        del item['value']['seats']['1G']
        result = resolved([item])
        self.assertIn('seat-availability-unverified', result['gaps'])
        output = price({'adult': '1D', 'child': '1G'}, result['seats'], 'USD')
        self.assertIsNone(output['total_minor'])
        self.assertIn('unpriced-required-seat', output['gaps'])

    def test_locked_map_preserves_known_cost_without_selectability(self):
        seat_map, rights = evidence('seat_map', physical=True), evidence()
        seat_map['value']['selection'] = 'locked'
        for seat in ('1D', '1G'):
            rights['value']['seats'][seat] = record('paid', 'pair-line', 9000)
        result = resolved([seat_map, rights])
        self.assertIn('seat-selection-locked', result['gaps'])
        self.assertEqual(result['seats']['1D'], record('locked', 'pair-line', 9000))
        output = price({'adult': '1D', 'child': '1G'}, result['seats'], 'USD')
        self.assertEqual(output['total_minor'], 9000)
        self.assertFalse(output['selectable'])
        self.assertEqual(output['gaps'], ['seat-selection-locked'])

    def test_locked_included_seats_are_known_zero_but_not_selectable(self):
        item = evidence()
        item['value']['seats']['1D'] = record('locked')
        output = price({'adult': '1D'}, resolved([item])['seats'], 'USD')
        self.assertEqual(output['total_minor'], 0)
        self.assertFalse(output['selectable'])

    def test_locked_map_without_entitlement_is_not_priced_zero(self):
        item = evidence('seat_map', physical=True)
        item['value']['selection'] = 'locked'
        result = resolved([item])
        self.assertEqual(result['seats']['1D'], record('locked', None, None))
        output = price({'adult': '1D'}, result['seats'], 'USD')
        self.assertIsNone(output['total_minor'])
        self.assertIn('unpriced-required-seat', output['gaps'])

    def test_occupied_and_blocked_are_not_locked(self):
        item = evidence('seat_map', physical=True)
        item['value']['selection'] = 'locked'
        item['value']['seats'].update({'1D': 'occupied', '1G': 'blocked'})
        result = resolved([item])
        self.assertEqual(result['seats']['1D']['status'], 'occupied')
        self.assertEqual(result['seats']['1G']['status'], 'blocked')
        output = price({'adult': '1D', 'child': '1G'}, result['seats'], 'USD')
        self.assertFalse(output['selectable'])
        self.assertIn('seat-occupied', output['gaps'])
        self.assertIn('seat-blocked', output['gaps'])

    def test_physical_occupied_vetoes_seller_included(self):
        item = evidence('seat_map', physical=True)
        item['value']['seats']['1D'] = 'occupied'
        result = resolved([item, evidence()])
        self.assertIn('seat-availability-conflicting', result['gaps'])
        self.assertEqual(result['seats']['1D']['status'], 'occupied')
        self.assertFalse(price({'adult': '1D'}, result['seats'], 'USD')['selectable'])

    def test_scope_and_revision_changes_do_not_reuse_entitlement(self):
        changes = {'ticket': 'other-ticket', 'market': 'CA', 'access': 'sanitized', 'seller': 'XX',
                   'product': 'other-product', 'party': ['adult'], 'segments': ['other-leg'],
                   'travel_date': '2033-05-19', 'flight_revision': 'flight-2',
                   'equipment_revision': 'equipment-2', 'configuration': 'open'}
        for name, value in changes.items():
            with self.subTest(field=name):
                item = evidence()
                item['scope'][name] = value
                output = price({'adult': '1D'}, resolved([item])['seats'], 'USD')
                self.assertIsNone(output['total_minor'])
                self.assertFalse(output['selectable'])

    def test_party_order_is_not_a_scope_change(self):
        item = evidence()
        item['scope']['party'] = list(reversed(item['scope']['party']))
        self.assertEqual(resolved([item])['gaps'], [])

    def test_newer_map_revision_withdraws_old_entitlement(self):
        seat_map = evidence('seat_map', physical=True)
        seat_map['scope']['map_revision'] = 'map-2'
        result = resolved([seat_map, evidence()])
        self.assertEqual(result['map_revision'], 'map-2')
        self.assertIn('seat-map-revised', result['gaps'])
        self.assertEqual(result['seats']['1D']['status'], 'unknown')

    def test_newer_exact_scope_replaces_old_map_version(self):
        old, new = evidence(), evidence(id='new', observed_at=NOW-1)
        new['scope']['map_revision'] = 'map-2'
        new['value']['seats']['1D'] = record('paid', 'new-fee', 800)
        result = resolved([old, new])
        self.assertEqual(result['map_revision'], 'map-2')
        self.assertEqual(price({'adult': '1D'}, result['seats'], 'USD')['total_minor'], 800)

    def test_expired_newest_evidence_never_resurrects_old_inclusion(self):
        old = evidence(observed_at=NOW-100, valid_until=NOW+100)
        new = evidence(id='new', observed_at=NOW-10, valid_until=NOW)
        result = resolved([old, new])
        self.assertIn('seat-evidence-expired', result['gaps'])
        self.assertIsNone(result['map_revision'])
        self.assertEqual(result['seats']['1D']['status'], 'unknown')

    def test_newer_failed_map_version_does_not_revive_older_entitlement(self):
        for changes in ({'valid_until': NOW}, {'confidence': 'inferred'},
                        {'confidence': 'unknown', 'value': None}):
            with self.subTest(changes=changes):
                item = evidence('seat_map', physical=True, observed_at=NOW-1, **changes)
                item['scope']['map_revision'] = 'map-2'
                result = resolved([evidence(), item])
                self.assertIn('seat-map-revised', result['gaps'])
                self.assertIsNone(result['map_revision'])
                self.assertIsNone(price({'adult': '1D'}, result['seats'], 'USD')['total_minor'])

    def test_default_freshness_window_and_explicit_deadline_are_exclusive(self):
        for changes in ({'observed_at': NOW-900}, {'valid_until': NOW}):
            with self.subTest(changes=changes):
                result = resolved([evidence(**changes)])
                self.assertIn('seat-evidence-expired', result['gaps'])
                self.assertEqual(result['seats']['1D']['status'], 'unknown')
        result = resolved([evidence(observed_at=NOW-899)])
        self.assertEqual(result['seats']['1D']['status'], 'included')

    def test_zero_epoch_expiry_is_not_treated_as_missing(self):
        leg, context = sample()
        item = evidence(observed_at=0, valid_until=0)
        result = resolve(leg, context, [item], 0, 'USD')
        self.assertIn('seat-evidence-expired', result['gaps'])
        self.assertIsNone(result['map_revision'])

    def test_inferred_and_unknown_rights_cannot_grant_included_seats(self):
        for item in (evidence(confidence='inferred'), evidence(confidence='unknown', value=None)):
            with self.subTest(confidence=item['confidence']):
                result = resolved([item])
                self.assertEqual(result['seats']['1D']['status'], 'unknown')
                self.assertIsNone(result['map_revision'])

    def test_equal_time_disagreements_do_not_choose_convenient_inclusion(self):
        old, new = evidence(), evidence(id='conflict')
        new['value']['seats']['1D'] = record('blocked', None, None)
        result = resolved([old, new])
        self.assertIn('seller-entitlement-conflicting', result['gaps'])
        self.assertEqual(result['seats']['1D']['status'], 'unknown')
        self.assertIsNone(result['map_revision'])

    def test_inconsistent_current_map_versions_withhold_seller_rights(self):
        operator, seller = evidence('seat_map', physical=True), evidence('seat_map', id='seller-map')
        seller['scope']['map_revision'] = 'map-2'
        result = resolved([operator, seller, evidence()])
        self.assertIn('seat-map-conflicting', result['gaps'])
        self.assertIsNone(result['map_revision'])
        self.assertEqual(result['seats']['1D']['status'], 'unknown')

    def test_currency_mismatch_is_not_converted_or_treated_as_free(self):
        item = evidence()
        item['value']['currency'] = 'EUR'
        result = resolved([item])
        self.assertIn('seat-currency-mismatch', result['gaps'])
        self.assertIsNone(price({'adult': '1D'}, result['seats'], 'USD')['total_minor'])

    def test_unknown_additional_line_never_becomes_zero(self):
        item = evidence()
        item['value']['seats']['1D'] = record('paid', 'known', 1000)
        item['value']['seats']['1G'] = record('paid', 'unknown', None)
        output = price({'adult': '1D', 'child': '1G'}, resolved([item])['seats'], 'USD')
        self.assertIsNone(output['total_minor'])
        self.assertTrue(output['selectable'])
        self.assertEqual(output['gaps'], ['unpriced-required-seat'])
        self.assertEqual([line['amount_minor'] for line in output['lines']], [1000, None])

    def test_shared_known_line_can_complete_repeated_null_amount(self):
        item = evidence()
        item['value']['seats']['1D'] = record('paid', 'pair', 1500)
        item['value']['seats']['1G'] = record('paid', 'pair', None)
        result = resolved([item])
        self.assertEqual(result['seats']['1G']['amount_minor'], 1500)
        self.assertEqual(price({'adult': '1D', 'child': '1G'}, result['seats'], 'USD')['total_minor'], 1500)

    def test_only_assigned_fees_are_charged(self):
        item = evidence()
        item['value']['seats']['1A'] = record('paid', 'unselected', 1500)
        item['value']['seats']['1K'] = record('paid', 'unselected-unknown', None)
        output = price({'adult': '1D', 'child': '1G'}, resolved([item])['seats'], 'USD')
        self.assertEqual(output['total_minor'], 0)
        self.assertEqual(output['gaps'], [])
        self.assertEqual(output['lines'], [])

    def test_cross_cabin_seats_are_not_returned(self):
        payload = fixture()
        row = dict(number=9, cabin='economy', blocks=[['9A']])
        payload['plans'][0]['geometry']['rows'].append(row)
        payload['observations'][2]['value']['geometry']['rows'].append(deepcopy(row))
        leg = evaluate(payload)['legs'][0]
        self.assertEqual(leg['layout_state'], 'verified')
        item = evidence()
        item['value']['seats']['9A'] = record()
        result = resolve(leg, payload['context'], [item], NOW, 'USD')
        self.assertNotIn('9A', result['seats'])
        self.assertEqual(result['seats']['1D']['status'], 'included')

    def test_conflicting_shared_fee_amounts_are_refused_without_echo(self):
        item = evidence()
        item['value']['seats']['1D'] = record('paid', 'private-fee-code', 1000)
        item['value']['seats']['1G'] = record('paid', 'private-fee-code', 2000)
        with self.assertRaises(RightsError) as caught:
            resolved([item])
        self.assertNotIn('private-fee-code', str(caught.exception))
        with self.assertRaises(RightsError):
            price({'adult': '1D'}, item['value']['seats'], 'USD')

    def test_duplicate_assignment_is_refused(self):
        with self.assertRaises(RightsError):
            price({'adult': '1D', 'child': '1D'}, resolved([evidence()])['seats'], 'USD')

    def test_malformed_evidence_is_refused_not_silently_ignored(self):
        invalid = []
        item = evidence()
        item['scope']['email'] = 'private@example.invalid'
        invalid.append(item)
        item = evidence()
        item['locator'] = 'https://example.invalid/private'
        invalid.append(item)
        item = evidence()
        item['value']['seats']['99A'] = record()
        invalid.append(item)
        invalid.extend([evidence(observed_at=NOW+1), evidence(valid_until=NOW-11), evidence(unit='money')])
        for item in invalid:
            with self.subTest(case=item['id']):
                with self.assertRaises(RightsError) as caught:
                    resolved([item])
                self.assertNotIn('private@example.invalid', str(caught.exception))
                self.assertNotIn('https://', str(caught.exception))

    def test_duplicate_observations_and_budget_overflow_are_refused(self):
        with self.assertRaises(RightsError):
            resolved([evidence(), evidence()])
        with self.assertRaises(RightsError):
            resolved([None] * 1201)
        with self.assertRaises(RightsError):
            price({'traveler-' + str(i): '1D' for i in range(33)}, {}, 'USD')

    def test_invalid_prices_never_coerce_booleans_floats_or_negative_amounts(self):
        for amount in (True, 1.5, -1, 2**53):
            with self.subTest(amount=amount):
                item = evidence()
                item['value']['seats']['1D'] = record('paid', 'fee', amount)
                with self.assertRaises(RightsError):
                    resolved([item])
        for value in (record('included', None, None), record('paid', None, 10),
                      record('locked', None, 10), record('occupied', None, 0)):
            with self.subTest(value=value):
                with self.assertRaises(RightsError):
                    price({'adult': '1D'}, {'1D': value}, 'USD')

    def test_input_evidence_and_graph_are_not_mutated(self):
        leg, context = sample()
        item = evidence()
        before = deepcopy((leg, context, item))
        result = resolve(leg, context, [item], NOW, 'USD')
        price({'adult': '1D', 'child': '1G'}, result['seats'], 'USD')
        self.assertEqual((leg, context, item), before)


if __name__ == '__main__':
    unittest.main()
