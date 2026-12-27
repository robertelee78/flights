"""Synthetic per-transfer decisions through the same typed boundary as the CLI."""
import copy
import datetime as dt
import json
from pathlib import Path
import subprocess
import unittest

from flights.transfers import TransferError, evaluate

ROOT = Path(__file__).resolve().parents[1]
OBSERVED = 1807340400  # 2027-04-10T07:00:00Z


def rule(field, value, *, airport='CCC', direction='both', scope='airport', key=None, strength='hard'):
    target = {'kind': scope}
    if scope == 'airport':
        target['airport'] = airport
    return {'id': key or 'rule-' + field, 'field': field, 'value': value, 'scope': target,
            'direction': direction, 'strength': strength}


def sample():
    trip = {'origin': 'AAA', 'destination': 'BBB', 'outbound_date': '2027-04-10',
            'return_date': '2027-04-20', 'trip_type': 'round_trip', 'date_mode': 'exact',
            'anchor_kind': 'home_departure', 'point_of_sale': 'US', 'currency': 'USD',
            'party': [{'traveler_ref': 'adult-a', 'age_outbound': 40, 'age_return': 40}],
            'required_bags': {'checked_per_traveler': 1, 'cabin_per_traveler': 1}}
    events = {}
    for side, segment, at in [('arrival', 'leg-a', '2027-04-10T08:00:00+00:00'),
                              ('departure', 'leg-b', '2027-04-10T10:00:00+00:00')]:
        events[side] = {'segment': segment, 'flight_revision': 'flight-r1', 'airport': 'CCC',
                        'travel_date': '2027-04-10', 'at': at, 'zone': 'UTC',
                        'marketing_carrier': 'ZZ'}
    payload = {'intent': {'request': trip}, 'evaluated_at': '2027-04-10T07:30:00Z',
               'transfer': {'id': 'transfer-a', 'direction': 'outbound', 'ticket': 'ticket-a',
                            'date_pair': ['2027-04-10', '2027-04-20'], 'comparison_class': 'business-continuous',
                            **events}, 'evidence': {}}
    values = {'arrival_type': ('international', 'arrival_type', 'airport', None),
              'arrival_terminal': ('T3', 'terminal', 'airport', 'dated_flight_detail'),
              'departure_terminal': ('T3', 'terminal', 'airport', 'dated_flight_detail'),
              'arrival_operator': ('XX', 'carrier', 'operator', None),
              'departure_operator': ('YY', 'carrier', 'operator', None),
              'protection': (True, 'boolean', 'seller', 'published_connection_one_ticket'),
              'through_check': (True, 'boolean', 'operator', 'applicable_through_check_rule'),
              'checked_bag_destination': ('BBB', 'airport', 'operator', None),
              'mandatory_reclaim': (False, 'boolean', 'border', 'official_direction_rule'),
              'self_transfer': (False, 'boolean', 'seller', None),
              'new_check_in': (False, 'boolean', 'operator', None),
              'airside': (True, 'boolean', 'airport', None),
              'transit_eligible': (True, 'boolean', 'border', None),
              'border_control': (True, 'boolean', 'border', None),
              'security_screening': (True, 'boolean', 'airport', None),
              'ground_movement': ('walk', 'movement', 'airport', None)}
    for field, (value, unit, source, reason) in values.items():
        payload['evidence'][field] = fact(payload, field, value, unit, source, reason)
    return payload


def fact(payload, field, value, unit, source, reason=None):
    transfer = payload['transfer']
    side = 'arrival' if field.startswith('arrival_') and field != 'arrival_type' else (
        'departure' if field.startswith('departure_') else None)
    events = [transfer[side]] if side else [transfer['arrival'], transfer['departure']]
    result = {'value': value, 'unit': unit, 'source_kind': source, 'locator': 'observation-' + field,
              'observed_at': OBSERVED, 'confidence': 'confirmed',
              'scope': {'ticket': transfer['ticket'], 'segments': [v['segment'] for v in events],
                        'party': ['adult-a'], 'market': 'US', 'access': 'public',
                        'travel_date': events[0]['travel_date'],
                        'flight_revisions': {v['segment']: v['flight_revision'] for v in events}}}
    if reason:
        result['reason'] = reason
    return result


def profile(payload, *rules):
    payload['intent']['policy'] = {'revision': 'synthetic-p1', 'rules': list(rules)}


def codes(result, key='reasons'):
    return {row['code'] for row in result[key]}


def cli(payload):
    envelope = {'schema': 'flights/v1', 'request_id': 'request-transfer', 'operation': 'transfer',
                'run_id': 'run-transfer', 'revision': 1, 'payload': payload}
    proc = subprocess.run([str(ROOT / 'bin/flights'), 'local'], input=json.dumps(envelope),
                          text=True, capture_output=True, cwd=ROOT, timeout=10)
    return proc.returncode, json.loads(proc.stdout)


class TransferTests(unittest.TestCase):
    def test_ordinary_interline_border_screening_is_compliant_and_pure(self):
        payload = sample()
        original = copy.deepcopy(payload)
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'compliant')
        self.assertTrue(result['eligible_for_compliant_handoff'])
        self.assertEqual(result['layover_seconds'], 7200)
        self.assertIn('required_process', codes(result, 'disclosures'))
        self.assertEqual(payload, original)
        self.assertEqual(result, evaluate(copy.deepcopy(payload)))

    def test_inclusive_minute_boundaries_and_published_minimum(self):
        for minutes, decision in [(119, 'rejected'), (120, 'compliant'), (240, 'compliant'), (241, 'rejected')]:
            with self.subTest(minutes=minutes):
                payload = sample()
                at = dt.datetime.fromisoformat(payload['transfer']['arrival']['at']) + dt.timedelta(minutes=minutes)
                payload['transfer']['departure']['at'] = at.isoformat()
                self.assertEqual(evaluate(payload)['decision'], decision)
        payload = sample()
        payload['evidence']['minimum_minutes'] = fact(payload, 'minimum_minutes', 121, 'minutes', 'carrier')
        self.assertIn('below_published_minimum', codes(evaluate(payload)))
        payload['evidence']['minimum_minutes']['value'] = 120
        self.assertEqual(evaluate(payload)['decision'], 'compliant')
        payload['evidence'].pop('minimum_minutes')
        payload['transfer']['departure']['at'] = '2027-04-10T12:00:00.000001+00:00'
        self.assertIn('outside_connection_window', codes(evaluate(payload)))

    def test_strict_hub_operator_not_marketing_code_and_ordered_pairs(self):
        payload = sample()
        profile(payload, rule('allowed_terminal_pairs', [['T3', 'T3']]), rule('same_operator', True))
        self.assertIn('operating_carrier_mismatch', codes(evaluate(payload)))
        payload['evidence']['departure_operator']['value'] = 'XX'
        self.assertEqual(evaluate(payload)['decision'], 'compliant')
        payload['evidence']['arrival_terminal']['value'] = 'T1'
        result = evaluate(payload)
        self.assertTrue({'terminal_pair_not_allowed', 'international_terminal_change'} <= codes(result))
        self.assertTrue(result['selection_invalidated'])
        profile(payload, rule('allowed_terminal_pairs', [['T3', 'T1']]))
        payload['evidence']['arrival_type']['value'] = 'domestic'
        self.assertIn('terminal_pair_not_allowed', codes(evaluate(payload)))
        profile(payload, rule('allowed_terminal_pairs', [['T1', 'T3']]))
        self.assertEqual(evaluate(payload)['decision'], 'compliant')

    def test_family_and_direction_profiles_are_actually_resolved(self):
        payload = sample()
        profile(payload, rule('same_operator', True, direction='return'))
        self.assertEqual(evaluate(payload)['decision'], 'compliant')
        payload['transfer']['direction'] = 'return'
        payload['evidence']['checked_bag_destination']['value'] = 'AAA'
        self.assertIn('operating_carrier_mismatch', codes(evaluate(payload)))
        row = next(p for p in evaluate(payload)['policy_provenance'] if p['field'] == 'same_operator')
        self.assertEqual((row['id'], row['direction'], row['airport']), ('rule-same_operator', 'return', 'CCC'))

    def test_airport_relaxation_requires_real_trip_constraint(self):
        payload = sample()
        payload['evidence']['departure_terminal']['value'] = 'T4'
        profile(payload, rule('international_terminal_change', True))
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'conditional')
        self.assertIn('airport_override_conflict', codes(result, 'gaps'))
        payload['intent']['request']['constraints'] = [rule('international_terminal_change', True, scope='trip', key='trip-terminals')]
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'compliant')
        provenance = next(p for p in result['policy_provenance'] if p['field'] == 'international_terminal_change')
        self.assertEqual(provenance['source'], 'trip')
        self.assertIn('rule-international_terminal_change', provenance['overridden_rule_ids'])

    def test_mandatory_reclaim_wins_over_through_tag_and_other_unknowns(self):
        payload = sample()
        payload['evidence']['mandatory_reclaim']['value'] = True
        del payload['evidence']['arrival_terminal']
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'rejected')
        self.assertIn('mandatory_reclaim', codes(result))
        self.assertIn('missing_or_unverified', codes(result, 'gaps'))
        payload['intent']['request']['required_bags']['checked_per_traveler'] = 0
        self.assertEqual(evaluate(payload)['decision'], 'conditional')
        payload['evidence']['arrival_terminal'] = sample()['evidence']['arrival_terminal']
        self.assertEqual(evaluate(payload)['decision'], 'compliant')
        payload['evidence']['new_check_in']['value'] = True
        self.assertIn('new_landside_check_in', codes(evaluate(payload)))

    def test_bag_tag_must_reach_direction_destination_not_just_hub(self):
        payload = sample()
        payload['evidence']['checked_bag_destination']['value'] = 'CCC'
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'rejected')
        self.assertIn('bags_not_through_to_destination', codes(result))
        payload['intent']['request']['required_bags']['checked_per_traveler'] = 0
        self.assertEqual(evaluate(payload)['decision'], 'compliant')

    def test_confirmed_hard_vetoes_all_retained_before_unknowns(self):
        payload = sample()
        payload['transfer']['departure']['airport'] = 'DDD'
        for field, value in [('protection', False), ('self_transfer', True), ('through_check', False),
                              ('new_check_in', True), ('airside', False), ('transit_eligible', False)]:
            payload['evidence'][field]['value'] = value
        payload['evidence']['carrier_valid'] = fact(payload, 'carrier_valid', False, 'boolean', 'carrier')
        payload['evidence']['ground_movement']['value'] = 'landside'
        del payload['evidence']['arrival_terminal']
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'rejected')
        self.assertTrue({'airport_change', 'unprotected_ticket', 'self_transfer', 'bags_not_through_checked',
                         'new_landside_check_in', 'airside_unavailable', 'transit_not_eligible',
                         'carrier_invalidated', 'landside_movement'} <= codes(result))

    def test_missing_and_inferred_terminals_never_become_confirmed(self):
        payload = sample()
        terminal = payload['evidence']['arrival_terminal']
        terminal.update(confidence='unknown', value=None)
        self.assertEqual(evaluate(payload)['decision'], 'conditional')
        terminal.update(confidence='inferred', value='T3', reason='unique_route_assignment')
        profile(payload, rule('allowed_terminal_pairs', [['T3', 'T3']]))
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'conditional')
        self.assertIn('terminal_inferred_pending_confirmation', codes(result, 'disclosures'))
        self.assertEqual(result['resolved_facts']['arrival_terminal'],
                         {'value': 'T3', 'unit': 'terminal', 'confidence': 'inferred'})
        terminal['value'] = 'T1'
        self.assertEqual(evaluate(payload)['decision'], 'conditional')
        terminal.update(confidence='confirmed', reason='dated_flight_detail')
        self.assertEqual(evaluate(payload)['decision'], 'rejected')

    def test_official_terminal_equivalence_only_and_affiliates_explicit(self):
        payload = sample()
        payload['evidence']['arrival_terminal']['value'] = 'HALL3'
        profile(payload, rule('allowed_terminal_pairs', [['T3', 'T3']]), rule('same_operator', True))
        payload['evidence']['terminal_equivalence'] = fact(payload, 'terminal_equivalence',
            [['HALL3', 'SAT3'], ['SAT3', 'T3']], 'terminal_pairs', 'airport')
        payload['evidence']['operator_equivalence'] = fact(payload, 'operator_equivalence',
            [['XX', 'YY']], 'carrier_pairs', 'operator')
        self.assertEqual(evaluate(payload)['decision'], 'compliant')
        payload['evidence']['terminal_equivalence']['source_kind'] = 'search'
        self.assertNotEqual(evaluate(payload)['decision'], 'compliant')

    def test_terminals_need_flight_detail_or_single_terminal_map(self):
        payload = sample()
        payload['evidence']['arrival_terminal']['reason'] = 'generic_schedule'
        self.assertEqual(evaluate(payload)['decision'], 'conditional')
        payload['evidence']['arrival_terminal']['reason'] = 'single_terminal_map'
        self.assertEqual(evaluate(payload)['decision'], 'compliant')
        payload['evidence']['arrival_type']['value'] = 'shared_border'
        payload['evidence']['departure_terminal']['value'] = 'T4'
        self.assertIn('international_terminal_change', codes(evaluate(payload)))
        payload['evidence']['arrival_type']['value'] = 'domestic'
        self.assertEqual(evaluate(payload)['decision'], 'compliant')

    def test_protection_and_bags_need_applicable_rules_not_alliance_labels(self):
        for field, reason in [('protection', 'same_cart'), ('through_check', 'alliance'),
                              ('mandatory_reclaim', 'through_tag')]:
            with self.subTest(field=field):
                payload = sample()
                payload['evidence'][field]['reason'] = reason
                self.assertEqual(evaluate(payload)['decision'], 'conditional')
        payload = sample()
        payload['evidence']['mandatory_reclaim']['reason'] = 'preclearance_exemption'
        self.assertEqual(evaluate(payload)['decision'], 'compliant')

    def test_expiry_and_scope_fail_closed(self):
        for field, value in [('ticket', 'other-ticket'), ('market', 'GB'), ('party', ['other-party']),
                              ('travel_date', '2027-04-11'), ('segments', ['other-flight'])]:
            with self.subTest(field=field):
                payload = sample()
                scoped = payload['evidence']['arrival_terminal']['scope']
                scoped[field] = value
                if field == 'segments':
                    scoped['flight_revisions'] = {'other-flight': 'flight-r1'}
                self.assertEqual(evaluate(payload)['decision'], 'conditional')
        payload = sample()
        payload['evidence']['arrival_terminal']['valid_until'] = OBSERVED + 1800
        self.assertEqual(evaluate(payload)['decision'], 'conditional')

    def test_flight_change_invalidates_old_terminal_and_fresh_evidence_restores(self):
        payload = sample()
        payload['transfer']['arrival']['flight_revision'] = 'flight-r2'
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'conditional')
        self.assertTrue(result['selection_invalidated'])
        for evidence in payload['evidence'].values():
            revisions = evidence['scope']['flight_revisions']
            if 'leg-a' in revisions:
                revisions['leg-a'] = 'flight-r2'
        payload['evidence']['arrival_terminal']['value'] = 'T1'
        self.assertIn('international_terminal_change', codes(evaluate(payload)))

    def test_fact_history_never_supersedes_across_flight_revisions(self):
        for offset in (-30, 30):
            with self.subTest(offset=offset):
                payload = sample()
                current = payload['evidence']['arrival_terminal']
                stale = copy.deepcopy(current)
                stale.update(value='T1', observed_at=OBSERVED + offset, locator='old-flight-terminal')
                stale['scope']['flight_revisions']['leg-a'] = 'flight-r0'
                payload['evidence']['arrival_terminal'] = [stale, current]
                result = evaluate(payload)
                self.assertEqual(result['resolved_facts']['arrival_terminal']['value'], 'T3')
                history = [row for row in result['evidence'] if row['field'] == 'arrival_terminal']
                self.assertTrue(all(not row['superseded'] for row in history))
                self.assertIn('flight_revision_changed', codes(result, 'gaps'))
                self.assertTrue(result['selection_invalidated'])
                self.assertEqual(result['decision'], 'conditional')

    def test_newer_equal_authority_supersedes_but_cross_source_conflict_retained(self):
        payload = sample()
        older = copy.deepcopy(payload['evidence']['arrival_terminal'])
        older.update(value='T1', observed_at=OBSERVED - 60, valid_until=OBSERVED)
        payload['evidence']['arrival_terminal'] = [older, payload['evidence']['arrival_terminal']]
        first = evaluate(payload)
        self.assertEqual(first['decision'], 'compliant')
        payload['evidence']['arrival_terminal'].reverse()
        self.assertEqual(first, evaluate(payload))
        disagree = copy.deepcopy(older)
        disagree.update(source_kind='carrier', observed_at=OBSERVED, valid_until=OBSERVED + 3600)
        payload['evidence']['arrival_terminal'].append(disagree)
        result = evaluate(payload)
        self.assertEqual(result['decision'], 'conditional')
        self.assertIn('conflicting_evidence', codes(result, 'gaps'))
        payload['evidence']['mandatory_reclaim']['value'] = True
        self.assertEqual(evaluate(payload)['decision'], 'rejected')

    def test_midnight_and_dst_use_explicit_utc_not_wall_clock(self):
        for arrival, departure, zone in [
                ('2027-04-10T23:00:00+00:00', '2027-04-11T01:00:00+00:00', 'UTC'),
                ('2027-03-28T00:30:00+00:00', '2027-03-28T03:30:00+01:00', 'Europe/London'),
                ('2027-10-31T01:30:00+01:00', '2027-10-31T02:30:00+00:00', 'Europe/London')]:
            with self.subTest(arrival=arrival):
                payload = sample()
                for side, at in [('arrival', arrival), ('departure', departure)]:
                    payload['transfer'][side].update(at=at, zone=zone, travel_date=at[:10])
                for field, evidence in list(payload['evidence'].items()):
                    payload['evidence'][field] = fact(payload, field, evidence['value'], evidence['unit'],
                                                     evidence['source_kind'], evidence.get('reason'))
                self.assertEqual(evaluate(payload)['layover_seconds'], 7200)
                self.assertEqual(evaluate(payload)['decision'], 'compliant')

    def test_dateline_flight_date_is_not_compared_to_arrival_local_date(self):
        payload = sample()
        payload['transfer']['arrival']['travel_date'] = '2027-04-11'
        for field, evidence in payload['evidence'].items():
            if field != 'departure_terminal' and field != 'departure_operator':
                evidence['scope']['travel_date'] = '2027-04-11'
        self.assertEqual(evaluate(payload)['decision'], 'compliant')

    def test_nonexistent_time_bad_offset_and_ambiguous_time_without_offset_are_invalid(self):
        for at in ['2027-03-28T01:30:00+00:00', '2027-10-31T01:30:00', '2027-04-10T10:00:00+02:00']:
            payload = sample()
            payload['transfer']['departure'].update(at=at, zone='Europe/London')
            with self.assertRaises(TransferError):
                evaluate(payload)

    def test_fallback_is_scoped_and_never_implicitly_released(self):
        payload = sample()
        profile(payload, rule('fallback_tier', 'last_resort'))
        scope = {'direction': 'outbound', 'date_pair': payload['transfer']['date_pair'],
                 'comparison_class': 'business-continuous'}
        self.assertEqual(evaluate(payload)['fallback'], 'provisional')
        for primary, complete, expected in [('confirmed', False, 'held'), ('conditional', True, 'provisional'),
                                             ('none', False, 'provisional'), ('none', True, 'released')]:
            payload['context'] = {'scope': scope, 'primary_state': primary, 'primary_coverage_complete': complete}
            result = evaluate(payload)
            self.assertEqual(result['fallback'], expected)
            self.assertEqual(result['eligible_for_compliant_handoff'], expected == 'released')
        payload['context']['scope'] = {**scope, 'comparison_class': 'first-continuous'}
        with self.assertRaises(TransferError):
            evaluate(payload)

    def test_invalid_input_units_identity_approval_and_overnight_are_refused(self):
        cases = []
        for field, value in [('approval', 'approved'), ('effective_policy', {}), ('overnight', True)]:
            payload = sample()
            payload[field] = value
            cases.append(payload)
        payload = sample()
        payload['evidence']['arrival_terminal']['locator'] = 'https://example.invalid/session?token=secret'
        cases.append(payload)
        payload = sample()
        payload['evidence']['minimum_minutes'] = fact(payload, 'minimum_minutes', True, 'minutes', 'airport')
        cases.append(payload)
        payload = sample()
        payload['evidence']['arrival_terminal']['unit'] = 'minutes'
        cases.append(payload)
        payload = sample()
        payload['evidence']['protection']['observed_at'] = OBSERVED + 1801
        cases.append(payload)
        payload = sample()
        payload['evidence']['protection']['scope']['flight_revisions'] = {}
        cases.append(payload)
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(TransferError):
                evaluate(payload)

    def test_real_cli_consumer_table_and_refusal(self):
        for minutes, decision in [(119, 'rejected'), (120, 'compliant'), (240, 'compliant'), (241, 'rejected')]:
            with self.subTest(minutes=minutes):
                payload = sample()
                payload['transfer']['departure']['at'] = (
                    dt.datetime.fromisoformat(payload['transfer']['arrival']['at']) + dt.timedelta(minutes=minutes)).isoformat()
                code, response = cli(payload)
                self.assertEqual(code, 0)
                self.assertEqual(response['status'], 'ok')
                self.assertEqual(response['result']['decision'], decision)
                self.assertEqual(response['authority'], 'local-only')
        payload = sample()
        code, response = cli(payload)
        self.assertEqual((code, response['result']['decision']), (0, 'compliant'))
        self.assertIn('required_process', codes(response['result'], 'disclosures'))
        payload['evidence']['arrival_terminal']['value'] = 'T1'
        self.assertIn('international_terminal_change', codes(cli(payload)[1]['result']))
        payload = sample()
        profile(payload, rule('allowed_terminal_pairs', [['T3', 'T3']]), rule('same_operator', True))
        self.assertIn('operating_carrier_mismatch', codes(cli(payload)[1]['result']))
        payload['intent']['request'].pop('required_bags')
        code, response = cli(payload)
        self.assertEqual((code, response['status'], response['result']['decision']), (0, 'needs_input', 'rejected'))
        self.assertIn('missing_trip_field', codes(response['result'], 'gaps'))
        payload['approval'] = 'approved'
        code, response = cli(payload)
        self.assertEqual((code, response['status']), (2, 'blocked'))
        self.assertNotIn('result', response)


if __name__ == '__main__':
    unittest.main()
