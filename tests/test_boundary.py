"""Synthetic independent-boundary payloads; sample() is ready for operation boundary."""
import copy
import datetime as dt
import unittest

from flights.boundary import BoundaryError, evaluate
from flights.transfers import evaluate as protected_transfer
from test_transfer import sample as protected_sample


OBSERVED = 1807340400


def sample():
    """Return a complete sanitized payload for the CLI's boundary operation."""
    intent = {'request': {
        'origin': 'AAA', 'destination': 'BBB', 'outbound_date': '2027-04-10',
        'trip_type': 'one_way', 'date_mode': 'exact', 'anchor_kind': 'home_departure',
        'point_of_sale': 'US', 'currency': 'USD',
        'party': [{'traveler_ref': 'adult-a', 'age_outbound': 40}],
        'required_bags': {'checked_per_traveler': 1, 'cabin_per_traveler': 1},
    }}
    events = {side: {'segment': segment, 'flight_revision': 'r1', 'travel_date': '2027-04-10',
                     'airport': 'CCC', 'at': clock, 'zone': 'UTC'}
              for side, segment, clock in (
                  ('arrival', 'leg-a', '2027-04-10T08:00:00+00:00'),
                  ('departure', 'leg-b', '2027-04-10T10:00:00+00:00'))}
    payload = {'intent': intent, 'evaluated_at': '2027-04-10T07:30:00Z',
               'boundary': {'id': 'independent-a', 'direction': 'outbound',
                            'arrival_ticket': 'ticket-a', 'departure_ticket': 'ticket-b',
                            'date_pair': ['2027-04-10'], 'comparison_class': 'business-independent', **events},
               'evidence': {}}
    values = {
        'arrival_type': ('international', 'arrival_type', 'airport', None),
        'arrival_terminal': ('T3', 'terminal', 'airport', 'dated_flight_detail'),
        'departure_terminal': ('T3', 'terminal', 'airport', 'dated_flight_detail'),
        'arrival_operator': ('XX', 'carrier', 'operator', None),
        'departure_operator': ('YY', 'carrier', 'operator', None),
        'minimum_minutes': (120, 'minutes', 'airport', None),
        'bag_disposition': ('reclaim_recheck', 'bag_disposition', 'operator', None),
        'mandatory_reclaim': (True, 'boolean', 'border', None),
        'new_check_in': (True, 'boolean', 'operator', None),
        'airside': (False, 'boolean', 'airport', None),
        'entry_eligible': (True, 'boolean', 'border', None),
        'border_control': (True, 'boolean', 'border', None),
        'security_screening': (True, 'boolean', 'airport', None),
        'ground_movement': ('landside', 'movement', 'airport', None),
        'check_in_cutoff_minutes': (45, 'minutes', 'operator', None),
        'bag_drop_cutoff_minutes': (40, 'minutes', 'operator', None),
        'boarding_cutoff_minutes': (20, 'minutes', 'operator', None),
    }
    for step, minutes in (('deplane', 10), ('border', 15), ('reclaim', 15), ('movement', 10),
                          ('check_in', 5), ('recheck', 5), ('security', 15), ('gate', 10)):
        values[step + '_minutes'] = (minutes, 'minutes', 'airport', 'conservative_step_time')
    for field, (value, unit, source, reason) in values.items():
        payload['evidence'][field] = fact(payload, field, value, unit, source, reason)
    return payload


def fact(payload, field, value, unit, source, reason=None):
    boundary = payload['boundary']
    side = field.split('_', 1)[0] if field in {
        'arrival_terminal', 'departure_terminal', 'arrival_operator', 'departure_operator'} else None
    sides = [side] if side else ['arrival', 'departure']
    events = [boundary[name] for name in sides]
    result = {'value': value, 'unit': unit, 'source_kind': source,
              'locator': 'synthetic-' + field, 'observed_at': OBSERVED, 'confidence': 'confirmed',
              'scope': {'boundary': boundary['id'], 'direction': boundary['direction'],
                        'tickets': [boundary[name + '_ticket'] for name in sides],
                        'segments': [event['segment'] for event in events], 'party': ['adult-a'],
                        'market': 'US', 'access': 'sanitized', 'travel_date': events[0]['travel_date'],
                        'flight_revisions': {event['segment']: event['flight_revision'] for event in events}}}
    if reason:
        result['reason'] = reason
    return result


def codes(result, key='reasons'):
    return {item['code'] for item in result[key]}


def duration(payload, minutes):
    arrival = dt.datetime.fromisoformat(payload['boundary']['arrival']['at'])
    payload['boundary']['departure']['at'] = (arrival + dt.timedelta(minutes=minutes)).isoformat()


def policy(payload, field, value, *, scope='airport', strength='hard'):
    target = {'kind': scope}
    if scope == 'airport':
        target['airport'] = 'CCC'
    rules = payload['intent'].setdefault('policy', {'revision': 'policy-r1', 'rules': []})['rules']
    rules.append({'id': 'rule-' + field, 'field': field, 'value': value,
                  'scope': target, 'direction': 'both', 'strength': strength})


class BoundaryTests(unittest.TestCase):
    def test_mandatory_reclaim_is_a_real_timeline_cost_not_a_veto(self):
        payload = sample()
        original = copy.deepcopy(payload)
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'confirmed')
        self.assertEqual(result['boundary_type'], 'same_day_independent')
        self.assertFalse(result['protected'])
        self.assertFalse(result['preparation_authorized'])
        self.assertFalse(result['eligible_for_protected_handoff'])
        self.assertTrue(result['traveler_choice_required'])
        self.assertTrue(result['one_at_a_time_handoffs_required'])
        self.assertEqual(result['required_step_seconds'], 85 * 60)
        self.assertEqual(result['usable_delay_margin_seconds'], 15 * 60)
        timeline = {row['step']: row for row in result['timeline']}
        self.assertEqual(timeline['check_in']['completed_at_utc'], '2027-04-10T08:55:00+00:00')
        self.assertEqual(timeline['recheck']['completed_at_utc'], '2027-04-10T09:00:00+00:00')
        self.assertEqual(timeline['gate']['completed_at_utc'], '2027-04-10T09:25:00+00:00')
        self.assertIn('reclaim_and_recheck_required', codes(result, 'risks'))
        self.assertIn('independent_tickets_no_missed_connection_protection', codes(result, 'risks'))
        self.assertEqual(payload, original)
        self.assertEqual(result, evaluate(copy.deepcopy(payload)))

    def test_empty_evidence_is_an_explicit_conditional_not_a_negative(self):
        payload = sample()
        payload['evidence'] = {}
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'conditional')
        self.assertEqual(result['summary']['conditional'], 1)
        self.assertEqual(result['summary']['supplied_observations'], 0)
        self.assertEqual(result['summary']['suppressed'], 0)
        self.assertIsNone(result['summary']['oldest_age_seconds'])
        self.assertIsNone(result['usable_delay_margin_seconds'])
        self.assertFalse(result['protected'])

    def test_inclusive_floor_five_hours_and_no_implicit_ceiling(self):
        for minutes, decision in ((119, 'rejected'), (120, 'confirmed'), (241, 'confirmed'), (300, 'confirmed')):
            with self.subTest(minutes=minutes):
                payload = sample()
                duration(payload, minutes)
                result = evaluate(payload)
                self.assertEqual(result['decision'], decision)
                self.assertIsNone(result['explicit_maximum_minutes'])
                if minutes > 240:
                    self.assertIn('long_gap_comfort_penalty', codes(result, 'risks'))
        payload = sample()
        duration(payload, 119.99999)
        self.assertIn('below_independent_minimum', codes(evaluate(payload)))

    def test_higher_effective_minimum_and_explicit_hard_maximum(self):
        payload = sample()
        policy(payload, 'connection_min_minutes', 300)
        self.assertIn('below_independent_minimum', codes(evaluate(payload)))
        duration(payload, 300)
        self.assertEqual(evaluate(payload)['decision'], 'confirmed')
        policy(payload, 'connection_max_minutes', 360)
        duration(payload, 361)
        self.assertIn('above_explicit_maximum', codes(evaluate(payload)))
        duration(payload, 360)
        self.assertEqual(evaluate(payload)['decision'], 'confirmed')
        payload = sample()
        policy(payload, 'connection_min_minutes', 0)
        duration(payload, 119)
        self.assertIn('below_independent_minimum', codes(evaluate(payload)))
        payload = sample()
        policy(payload, 'connection_max_minutes', 240, strength='preference')
        duration(payload, 300)
        self.assertEqual(evaluate(payload)['decision'], 'confirmed')

    def test_published_minima_and_conservative_estimates_take_maximum(self):
        payload = sample()
        original = payload['evidence']['minimum_minutes']
        higher = fact(payload, 'minimum_minutes', 121, 'minutes', 'carrier')
        payload['evidence']['minimum_minutes'] = [original, higher]
        self.assertIn('below_published_minimum', codes(evaluate(payload)))
        duration(payload, 121)
        self.assertEqual(evaluate(payload)['decision'], 'confirmed')
        payload = sample()
        payload['evidence']['security_minutes'] = [payload['evidence']['security_minutes'],
            fact(payload, 'security_minutes', 31, 'minutes', 'operator', 'conservative_step_time')]
        result = evaluate(payload)
        self.assertIn('missed_cutoff', codes(result))
        self.assertEqual(result['resolved_facts']['security_minutes']['value'], 31)

    def test_different_official_sources_of_same_kind_keep_stricter_cutoff(self):
        payload = sample()
        stricter = copy.deepcopy(payload['evidence']['check_in_cutoff_minutes'])
        stricter.update(value=66, locator='separate-operator-cutoff')
        payload['evidence']['check_in_cutoff_minutes']['observed_at'] += 1
        payload['evidence']['check_in_cutoff_minutes'] = [
            stricter, payload['evidence']['check_in_cutoff_minutes']]
        result = evaluate(payload)
        self.assertIn({'code': 'missed_cutoff', 'field': 'check_in_cutoff_minutes'}, result['reasons'])
        self.assertEqual(result['resolved_facts']['check_in_cutoff_minutes']['value'], 66)
        self.assertFalse(any(row['superseded'] for row in result['evidence']))

    def test_cutoffs_and_step_budget_are_independent_of_two_hour_floor(self):
        payload = sample()
        payload['evidence']['check_in_cutoff_minutes']['value'] = 66
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'rejected')
        self.assertIn({'code': 'missed_cutoff', 'field': 'check_in_cutoff_minutes'}, result['reasons'])
        payload['evidence']['check_in_cutoff_minutes']['value'] = 65
        self.assertEqual(evaluate(payload)['decision'], 'confirmed')
        payload['evidence']['bag_drop_cutoff_minutes']['value'] = 61
        self.assertIn({'code': 'missed_cutoff', 'field': 'bag_drop_cutoff_minutes'}, evaluate(payload)['reasons'])
        payload = sample()
        payload['evidence']['reclaim_minutes']['value'] = 100
        result = evaluate(payload)
        self.assertTrue({'missed_cutoff', 'insufficient_step_time'} <= codes(result))

    def test_missing_hard_evidence_and_unknown_entry_remain_conditional(self):
        for field in ('entry_eligible', 'minimum_minutes', 'security_minutes', 'boarding_cutoff_minutes',
                      'bag_disposition', 'mandatory_reclaim', 'arrival_terminal'):
            with self.subTest(field=field):
                payload = sample()
                del payload['evidence'][field]
                result = evaluate(payload)
                self.assertEqual(result['decision'], 'conditional')
                self.assertIn({'code': 'missing_or_unverified', 'field': field}, result['gaps'])
        payload = sample()
        payload['evidence']['entry_eligible'].update(value=None, confidence='unknown')
        self.assertEqual(evaluate(payload)['decision'], 'conditional')
        payload['evidence']['entry_eligible'].update(value=False, confidence='confirmed')
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'rejected')
        self.assertIn('entry_not_eligible', codes(result))

    def test_unknown_process_or_duration_cannot_fabricate_a_complete_margin(self):
        for field in ('security_minutes', 'security_screening', 'bag_disposition', 'new_check_in'):
            payload = sample()
            del payload['evidence'][field]
            result = evaluate(payload)
            self.assertEqual(result['decision'], 'conditional')
            self.assertFalse(result['timeline_complete'])
            self.assertIsNone(result['required_step_seconds'])
            self.assertIsNone(result['usable_delay_margin_seconds'])
        payload = sample()
        del payload['evidence']['deplane_minutes']
        payload['evidence']['security_minutes']['value'] = 100
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'rejected')
        self.assertIn('insufficient_step_time', codes(result))
        self.assertTrue(all(row['completed_at_utc'] is None for row in result['timeline']))

    def test_airport_and_terminal_policy_still_prune(self):
        payload = sample()
        payload['boundary']['departure']['airport'] = 'DDD'
        del payload['evidence']['entry_eligible']
        result = evaluate(payload)
        self.assertIn('airport_change', codes(result))
        self.assertIn('missing_or_unverified', codes(result, 'gaps'))
        payload = sample()
        payload['evidence']['departure_terminal']['value'] = 'T4'
        self.assertIn('international_terminal_change', codes(evaluate(payload)))
        payload['evidence']['arrival_type']['value'] = 'domestic'
        self.assertEqual(evaluate(payload)['decision'], 'confirmed')
        policy(payload, 'allowed_terminal_pairs', [['T3', 'T3']])
        self.assertIn('terminal_pair_not_allowed', codes(evaluate(payload)))
        payload = sample()
        policy(payload, 'same_operator', True)
        self.assertIn('operating_carrier_mismatch', codes(evaluate(payload)))
        payload['evidence']['departure_operator']['value'] = 'XX'
        self.assertEqual(evaluate(payload)['decision'], 'confirmed')
        policy(payload, 'fallback_tier', 'excluded')
        self.assertIn('airport_excluded', codes(evaluate(payload)))

    def test_official_terminal_equivalence_and_inferred_terminal(self):
        payload = sample()
        payload['evidence']['departure_terminal']['value'] = 'S3'
        payload['evidence']['terminal_equivalence'] = fact(payload, 'terminal_equivalence', [['S3', 'T3']],
                                                          'terminal_pairs', 'airport')
        self.assertEqual(evaluate(payload)['decision'], 'confirmed')
        payload['evidence']['departure_terminal'].update(confidence='inferred', reason='unique_route_assignment')
        self.assertEqual(evaluate(payload)['decision'], 'conditional')

    def test_through_bags_need_rule_and_official_no_reclaim_confirmation(self):
        payload = sample()
        payload['evidence']['bag_disposition']['value'] = 'through_checked'
        payload['evidence']['mandatory_reclaim'].update(value=False, reason='official_direction_rule')
        payload['evidence']['through_check'] = fact(payload, 'through_check', True, 'boolean', 'operator',
                                                   'applicable_through_check_rule')
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'confirmed')
        self.assertNotIn('reclaim', {row['step'] for row in result['timeline']})
        payload['evidence']['mandatory_reclaim']['value'] = True
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'conditional')
        self.assertIn('reclaim', {row['step'] for row in result['timeline']})
        self.assertIn('bag_disposition_conflict', codes(result, 'gaps'))
        payload['evidence']['reclaim_minutes']['value'] = 100
        self.assertEqual(evaluate(payload)['decision'], 'rejected')

    def test_carry_on_removes_bag_tests_but_not_check_in_entry_or_security(self):
        payload = sample()
        payload['intent']['request']['required_bags']['checked_per_traveler'] = 0
        payload['evidence']['mandatory_reclaim'].update(value=None, confidence='unknown')
        payload['evidence']['bag_disposition'].update(value=None, confidence='conflicting')
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'confirmed')
        self.assertTrue({'check_in', 'security'} <= {row['step'] for row in result['timeline']})
        self.assertFalse({'reclaim', 'recheck'} & {row['step'] for row in result['timeline']})
        payload['evidence']['entry_eligible']['value'] = False
        self.assertIn('entry_not_eligible', codes(evaluate(payload)))

    def test_ineligible_transit_cannot_be_replaced_with_unneeded_entry(self):
        payload = sample()
        payload['intent']['request']['required_bags']['checked_per_traveler'] = 0
        for field in ('new_check_in', 'border_control'):
            payload['evidence'][field]['value'] = False
        payload['evidence']['airside']['value'] = True
        payload['evidence']['ground_movement']['value'] = 'walk'
        payload['evidence']['transit_eligible'] = fact(payload, 'transit_eligible', False, 'boolean', 'border')
        self.assertIn('transit_not_eligible', codes(evaluate(payload)))

    def test_wrong_scope_expiry_revisions_and_inferred_times_never_confirm(self):
        for name, value in (('direction', 'return'), ('tickets', ['ticket-a']), ('party', ['other-adult']),
                            ('flight_revisions', {'leg-a': 'r0', 'leg-b': 'r1'})):
            payload = sample()
            payload['evidence']['entry_eligible']['scope'][name] = value
            self.assertEqual(evaluate(payload)['decision'], 'conditional')
        payload = sample()
        payload['evidence']['entry_eligible']['valid_until'] = OBSERVED + 1800
        result = evaluate(payload)
        self.assertIn('expired', codes(result, 'gaps'))
        self.assertTrue(result['selection_invalidated'])
        payload = sample()
        payload['evidence']['security_minutes']['confidence'] = 'inferred'
        self.assertEqual(evaluate(payload)['decision'], 'conditional')
        payload = sample()
        payload['evidence']['security_minutes'].pop('reason')
        self.assertIn('conservative_step_time_unverified', codes(evaluate(payload), 'gaps'))

    def test_evidence_history_supersession_and_known_failure_precede_unknowns(self):
        payload = sample()
        previous = copy.deepcopy(payload['evidence']['entry_eligible'])
        previous['value'] = False
        payload['evidence']['entry_eligible']['observed_at'] += 1
        payload['evidence']['entry_eligible'] = [previous, payload['evidence']['entry_eligible']]
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'confirmed')
        self.assertEqual(sum(row['superseded'] for row in result['evidence']), 1)
        current = copy.deepcopy(payload['evidence']['entry_eligible'][1])
        current.update(value=None, confidence='unknown')
        payload['evidence']['entry_eligible'] = [previous, current]
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'rejected')
        self.assertIn('entry_not_eligible', codes(result))
        self.assertTrue(result['gaps'])

    def test_utc_dst_midnight_and_deliberate_night_is_not_inferred(self):
        payload = sample()
        payload['boundary']['arrival'].update(at='2027-10-31T00:30:00+01:00', zone='Europe/London')
        payload['boundary']['departure'].update(at='2027-10-31T01:30:00+00:00', zone='Europe/London')
        self.assertEqual(evaluate(payload)['layover_seconds'], 7200)
        payload = sample()
        payload['boundary']['arrival']['at'] = '2027-04-10T23:00:00+00:00'
        payload['boundary']['departure']['at'] = '2027-04-11T04:00:00+00:00'
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'confirmed')
        self.assertEqual(result['boundary_type'], 'same_day_independent')
        self.assertEqual(result['layover_seconds'], 18000)

    def test_malformed_payload_raises_only_boundary_error_without_private_echo(self):
        cases = []
        for change in (
            lambda p: p.update(extra='private-value'),
            lambda p: p['boundary'].update(departure_ticket='ticket-a'),
            lambda p: p['boundary']['departure'].update(zone='invalid-zone'),
            lambda p: p['evidence']['security_minutes'].update(value=-1),
            lambda p: p['evidence']['security_minutes'].update(unit='seconds'),
            lambda p: p['evidence']['entry_eligible'].update(locator='https://private-value'),
            lambda p: p['evidence'].update(protection=True),
        ):
            payload = sample()
            change(payload)
            cases.append(payload)
        for payload in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(BoundaryError) as raised:
                    evaluate(payload)
                self.assertNotIn('private-value', str(raised.exception))

    def test_original_protected_transfer_rules_are_not_relaxed(self):
        payload = protected_sample()
        payload['evidence']['mandatory_reclaim']['value'] = True
        payload['evidence']['new_check_in']['value'] = True
        result = protected_transfer(payload)
        self.assertEqual(result['decision'], 'rejected')
        self.assertTrue({'mandatory_reclaim', 'new_landside_check_in'} <= codes(result))
        payload = protected_sample()
        payload['transfer']['departure']['at'] = '2027-04-10T13:00:00+00:00'
        self.assertIn('outside_connection_window', codes(protected_transfer(payload)))


if __name__ == '__main__':
    unittest.main()
