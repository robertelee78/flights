from copy import deepcopy
import json
import unittest

from flights.quotes import QuoteError
from flights.savings import evaluate, validate_refund


NOW = 1_900_000_000


def quote(total, observed_at=NOW):
    return dict(id='offer', total_minor=total, currency='USD', observed_at=observed_at,
                current_until=observed_at+900, state='eligible', payment_basis='cash',
                comparison=dict(party_key='party-digest', policy_revision='policy-digest', market='US',
                                restrictions='terms-digest', cabins=['business'], extras=['bags', 'seats'],
                                protection='protected', ticket_shape='through', fit='fit-verified', nights=7,
                                dates=['2031-01-01', '2031-01-08'],
                                route=[['AAA', 'BBB', 'XX1'], ['BBB', 'AAA', 'XX2']],
                                endpoints=[['AAA', 'BBB'], ['BBB', 'AAA']], flexible=False))


def watch(scope='unbooked'):
    return dict(scope=scope, baseline=quote(10000, NOW-1000))


def refund(**changes):
    return dict(dict(currency='USD', observed_at=NOW, current_until=NOW+900, rules_verified=True,
                     mode='cash', gross_minor=10000, net_minor=None, fees_minor=0,
                     lost_extras_minor=0, credit_accepted=False, credit_value_minor=None), **changes)


class Savings(unittest.TestCase):
    def test_threshold_is_inclusive_with_integer_arithmetic(self):
        for total, active in [(7501, False), (7500, True), (7499, True)]:
            with self.subTest(total=total):
                result = evaluate(watch(), quote(total), NOW)
                self.assertEqual(result['eligible'], active)
                self.assertEqual(result['savings_minor'], 10000-total)
                self.assertEqual(result['events'][0]['state'], 'active' if active else 'recovered')
        spec = watch()
        spec['baseline']['total_minor'] = 10001
        self.assertFalse(evaluate(spec, quote(7501), NOW)['eligible'])
        self.assertTrue(evaluate(spec, quote(7500), NOW)['eligible'])

    def test_refund_fees_and_lost_extras_are_incremental_only(self):
        for evidence in (refund(gross_minor=10000, fees_minor=500),
                         refund(gross_minor=None, net_minor=9500, fees_minor=500),
                         refund(gross_minor=10000, net_minor=9500, fees_minor=500)):
            result = evaluate(watch('purchased'), quote(7000), NOW, evidence)
            self.assertTrue(result['eligible'])
            self.assertEqual(result['savings_minor'], 2500)
        result = evaluate(watch('purchased'), quote(7000), NOW,
                          refund(gross_minor=10000, fees_minor=500, lost_extras_minor=1))
        self.assertEqual(result['savings_minor'], 2499)
        self.assertFalse(result['eligible'])

    def test_unverified_or_missing_refund_is_not_recovery(self):
        for evidence in [None, refund(rules_verified=False), refund(fees_minor=None),
                         refund(lost_extras_minor=None), refund(gross_minor=None),
                         refund(observed_at=NOW-901, current_until=NOW+100),
                         refund(observed_at=NOW+1, current_until=NOW+100),
                         refund(current_until=NOW+1)]:
            clock = NOW+1 if evidence is not None and evidence['current_until'] == NOW+1 else NOW
            with self.subTest(evidence=evidence):
                result = evaluate(watch('purchased'), quote(7000), clock, evidence)
                self.assertEqual(result['events'], [])
                self.assertIsNone(result['savings_minor'])

    def test_credit_requires_accepted_net_valuation(self):
        evidence = refund(mode='credit', gross_minor=10000, fees_minor=500,
                          credit_accepted=True, credit_value_minor=9000)
        result = evaluate(watch('purchased'), quote(6500), NOW, evidence)
        self.assertEqual(result['savings_minor'], 2500)
        self.assertTrue(result['eligible'])
        for changes in [dict(credit_accepted=False, credit_value_minor=None),
                        dict(credit_accepted=True, credit_value_minor=None)]:
            self.assertEqual(evaluate(watch('purchased'), quote(6500), NOW,
                                      dict(evidence, **changes))['events'], [])

    def test_refund_validation_rejects_malformed_or_inconsistent_amounts(self):
        for changes in [dict(unexpected=1), dict(fees_minor=True), dict(net_minor=1.2),
                        dict(lost_extras_minor=-1), dict(gross_minor=400, fees_minor=500),
                        dict(net_minor=9999, fees_minor=2), dict(mode='points'),
                        dict(currency='usd'), dict(rules_verified=1), dict(current_until=NOW),
                        dict(mode='credit', credit_value_minor=9000),
                        dict(mode='credit', credit_accepted=True, credit_value_minor=10001),
                        dict(credit_accepted=True)]:
            with self.subTest(changes=changes), self.assertRaises(QuoteError):
                validate_refund(refund(**changes))
        self.assertIsNone(validate_refund(refund()))
        self.assertIsNone(validate_refund(refund(gross_minor=None, net_minor=None, fees_minor=None)))

    def test_refund_cannot_exceed_paid_baseline(self):
        for evidence in [refund(gross_minor=10001), refund(gross_minor=None, net_minor=10000, fees_minor=1)]:
            with self.assertRaises(QuoteError):
                evaluate(watch('purchased'), quote(7500), NOW, evidence)

    def test_zero_or_missing_baseline_disables_trigger(self):
        for amount in [0, None]:
            spec = watch()
            spec['baseline']['total_minor'] = amount
            result = evaluate(spec, quote(0), NOW)
            self.assertFalse(result['eligible'])
            self.assertEqual(result['events'], [])
            self.assertIsNone(result['savings_minor'])

    def test_unknown_replacement_or_currency_mismatch_is_not_recovery(self):
        for change in [dict(total_minor=None), dict(currency='EUR'), dict(payment_basis='award')]:
            self.assertEqual(evaluate(watch(), dict(quote(7500), **change), NOW)['events'], [])
        self.assertEqual(evaluate(watch('purchased'), quote(7500), NOW,
                                  refund(currency='EUR'))['events'], [])

    def test_cash_or_quote_state_must_be_verified_on_both_sides(self):
        for side in ['baseline', 'new']:
            for changes in [dict(payment_basis='mixed'), dict(state='conditional'), dict(state='rejected')]:
                spec, new = watch(), quote(7500)
                (spec['baseline'] if side == 'baseline' else new).update(changes)
                self.assertEqual(evaluate(spec, new, NOW)['events'], [])

    def test_stale_future_and_replayed_evidence_never_recover(self):
        for observed, deadline, clock in [(NOW-900, NOW+1, NOW), (NOW, NOW+1, NOW+1),
                                          (NOW+1, NOW+900, NOW), (NOW-1000, NOW+900, NOW)]:
            new = dict(quote(7500), observed_at=observed, current_until=deadline)
            self.assertEqual(evaluate(watch(), new, clock)['events'], [])
        spec = dict(watch(), savings_observed_at=NOW)
        self.assertEqual(evaluate(spec, quote(7500), NOW)['reason'], 'non-newer-observation')
        spec['savings_observed_at'] = NOW+1
        self.assertEqual(evaluate(spec, quote(7500), NOW)['events'], [])
        spec['savings_observed_at'] = NOW-1
        self.assertTrue(evaluate(spec, quote(7500), NOW)['eligible'])

    def test_last_sample_never_replaces_pinned_baseline(self):
        spec = dict(watch(), savings_observed_at=NOW-1)
        before = deepcopy(spec)
        self.assertEqual(evaluate(spec, quote(7400), NOW)['savings_minor'], 2600)
        self.assertEqual(spec, before)
        self.assertEqual(evaluate(spec, quote(8000, NOW+1), NOW+1)['savings_minor'], 2000)

    def test_every_hard_comparison_basis_is_required(self):
        changes = dict(party_key='different-party', policy_revision='new-policy', market='CA',
                       restrictions='other-terms', cabins=['first'], extras=['bags'], protection='independent',
                       ticket_shape='separate', fit='layout-capable', nights=8)
        for key, value in changes.items():
            with self.subTest(key=key):
                new = quote(0)
                new['comparison'][key] = value
                result = evaluate(watch(), new, NOW)
                self.assertEqual(result['events'], [])
                self.assertIsNone(result['savings_minor'])

    def test_dictionary_key_and_extra_order_do_not_change_result(self):
        spec, new = watch(), quote(7500)
        expected = evaluate(spec, new, NOW)
        new['comparison'] = dict(reversed(list(new['comparison'].items())))
        new['comparison']['extras'].reverse()
        new = dict(reversed(list(new.items())))
        self.assertEqual(evaluate(spec, new, NOW), expected)

    def test_unknown_hard_basis_is_not_like_for_like_even_if_equal(self):
        for key in ['restrictions', 'party_key', 'policy_revision', 'market', 'ticket_shape']:
            spec, new = watch(), quote(7500)
            spec['baseline']['comparison'][key] = new['comparison'][key] = 'unknown'
            self.assertEqual(evaluate(spec, new, NOW)['events'], [])
        spec, new = watch(), quote(7500)
        spec['baseline']['comparison']['extras'] = new['comparison']['extras'] = ['unknown']
        self.assertEqual(evaluate(spec, new, NOW)['events'], [])

    def test_changed_dates_require_both_flexibility_authorizations(self):
        for old_flexible, new_flexible, eligible in [(False, False, False), (True, False, False),
                                                       (False, True, False), (True, True, True)]:
            spec, new = watch(), quote(7500)
            spec['baseline']['comparison']['flexible'] = old_flexible
            new['comparison'].update(flexible=new_flexible, dates=['2031-01-02', '2031-01-09'])
            result = evaluate(spec, new, NOW)
            self.assertEqual(result['eligible'], eligible)
            if eligible:
                self.assertTrue(result['events'][0]['detail']['different_itinerary'])

    def test_flexible_dates_preserve_duration_and_known_nights(self):
        for dates, nights in [(['2031-01-02', '2031-01-10'], 7),
                              (['2031-01-02', '2031-01-09'], None)]:
            spec, new = watch(), quote(7500)
            spec['baseline']['comparison'].update(flexible=True, nights=nights)
            new['comparison'].update(flexible=True, dates=dates, nights=nights)
            self.assertEqual(evaluate(spec, new, NOW)['events'], [])

    def test_different_route_is_a_flexible_alternative_not_original_price_cut(self):
        spec, new = watch(), quote(7500)
        spec['baseline']['comparison']['flexible'] = True
        new['comparison'].update(flexible=True,
            route=[['AAA', 'CCC', 'YY1'], ['CCC', 'BBB', 'YY2'], ['BBB', 'AAA', 'YY3']],
            cabins=['business'])
        result = evaluate(spec, new, NOW)
        self.assertTrue(result['eligible'])
        self.assertTrue(result['events'][0]['detail']['different_itinerary'])
        new['comparison']['flexible'] = False
        self.assertEqual(evaluate(spec, new, NOW)['events'], [])

    def test_explicit_endpoints_support_asymmetric_round_trip_connections(self):
        spec, new = watch(), quote(7500)
        spec['baseline']['comparison'].update(flexible=True,
            route=[['AAA', 'CCC', 'XX1'], ['CCC', 'BBB', 'XX2'],
                   ['BBB', 'DDD', 'XX3'], ['DDD', 'AAA', 'XX4']])
        new['comparison'].update(flexible=True,
            route=[['AAA', 'EEE', 'YY1'], ['EEE', 'BBB', 'YY2'],
                   ['BBB', 'FFF', 'YY3'], ['FFF', 'AAA', 'YY4']])
        self.assertTrue(evaluate(spec, new, NOW)['eligible'])

    def test_one_way_flexible_alternative_preserves_approved_endpoints(self):
        spec, new = watch(), quote(7500)
        for value in [spec['baseline']['comparison'], new['comparison']]:
            value.update(dates=['2031-01-01'], endpoints=[['AAA', 'BBB']], nights=0,
                         route=[['AAA', 'BBB', 'XX1']], flexible=True)
        new['comparison'].update(dates=['2031-01-02'],
                                 route=[['AAA', 'CCC', 'YY1'], ['CCC', 'BBB', 'YY2']])
        self.assertTrue(evaluate(spec, new, NOW)['eligible'])
        new['comparison'].update(endpoints=[['AAA', 'DDD']],
                                 route=[['AAA', 'DDD', 'YY1']])
        self.assertEqual(evaluate(spec, new, NOW)['events'], [])

    def test_flexible_route_preserves_destination_not_just_round_trip_home(self):
        spec, new = watch(), quote(7500)
        spec['baseline']['comparison']['flexible'] = True
        new['comparison'].update(flexible=True, route=[['AAA', 'CCC', 'XX1'], ['CCC', 'AAA', 'XX2']],
                                 endpoints=[['AAA', 'CCC'], ['CCC', 'AAA']])
        self.assertEqual(evaluate(spec, new, NOW)['events'], [])

    def test_original_itinerary_is_labeled_accurately(self):
        result = evaluate(watch(), quote(7500), NOW)
        self.assertFalse(result['events'][0]['detail']['different_itinerary'])

    def test_recovery_and_recurrence_are_qualified_without_internal_dedup(self):
        spec = watch()
        states = [evaluate(spec, quote(amount, NOW+i), NOW+i)['events'][0]['state']
                  for i, amount in enumerate([7500, 7500, 8000, 7500])]
        self.assertEqual(states, ['active', 'active', 'recovered', 'active'])
        result = evaluate(spec, quote(11000), NOW)
        self.assertEqual(result['savings_minor'], -1000)
        self.assertEqual(result['events'][0]['state'], 'recovered')

    def test_events_contain_only_safe_summary_fields(self):
        spec, new = watch(), quote(7500)
        spec['baseline']['id'] = 'private-baseline'
        new['id'] = 'private-new'
        rendered = json.dumps(evaluate(spec, new, NOW)['events'])
        for private in ['private-baseline', 'private-new', 'party-digest', 'XX1', 'AAA', '2031-01-01', 'terms-digest']:
            self.assertNotIn(private, rendered)

    def test_malformed_money_time_and_comparison_are_rejected(self):
        for change in [dict(unexpected=True), dict(total_minor=True), dict(total_minor=1.2), dict(total_minor=-1),
                       dict(total_minor=2**53), dict(currency='usd'), dict(observed_at=False),
                       dict(current_until=NOW), dict(state='verified'), dict(id='https://invalid.example')]:
            with self.subTest(change=change), self.assertRaises(QuoteError):
                evaluate(watch(), dict(quote(7500), **change), NOW)
        for change in [dict(unexpected=True), dict(extras=['bags', 'bags']), dict(flexible=1),
                       dict(cabins=[]), dict(dates=['2031-02-30']), dict(nights=True),
                       dict(route=[['AAA', 'BBB']]), dict(endpoints=None),
                       dict(route=[['AAA', 'BBB', 'XX1'], ['CCC', 'AAA', 'XX2']]),
                       dict(route=[['AAA', 'AAA', 'XX1']]),
                       dict(route=[['AAA', 'CCC', 'XX1'], ['CCC', 'AAA', 'XX2'],
                                   ['AAA', 'BBB', 'XX3'], ['BBB', 'AAA', 'XX4']])]:
            new = quote(7500)
            new['comparison'].update(change)
            with self.subTest(change=change), self.assertRaises(QuoteError):
                evaluate(watch(), new, NOW)


if __name__ == '__main__':
    unittest.main()
