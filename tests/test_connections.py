"""Supplied synthetic dated pairs, not live airline or airport validation."""
import copy
import datetime as dt
import json
import unittest

from flights.connections import ConnectionError, evaluate
from test_routes import graph, leg
from test_transfer import codes, fact, rule, sample


def binding(data, refs=('2', '3'), direction='outbound', ref='connection-a'):
    schedule = {row['id']: row for row in data['routes']['segments']}
    transfer = {'id': ref, 'direction': direction, 'ticket': 'ticket-' + ref,
                'date_pair': [data['routes']['outbound'], data['routes']['return_date']],
                'comparison_class': 'business-continuous'}
    for side, segment_id in zip(('arrival', 'departure'), refs):
        segment = schedule[segment_id]
        transfer[side] = {'segment': segment_id, 'flight_revision': data['flights'][segment_id]['revision'],
                          'travel_date': segment['date'],
                          'airport': segment['destination' if side == 'arrival' else 'origin'],
                          'at': segment[side], 'zone': data['flights'][segment_id][side + '_zone']}
    seed = sample()
    seed.update(intent=data['intent'], transfer=transfer)
    evidence = {}
    for field, raw in sample()['evidence'].items():
        value = raw['value']
        if field == 'checked_bag_destination':
            value = data['routes']['destination' if direction == 'outbound' else 'origin']
        elif field in ('arrival_operator', 'departure_operator'):
            value = schedule[refs[0 if field == 'arrival_operator' else 1]]['operating'][:2]
        evidence[field] = fact(seed, field, value, raw['unit'], raw['source_kind'], raw.get('reason'))
        evidence[field]['observed_at'] = int(dt.datetime.fromisoformat(data['evaluated_at'].replace('Z', '+00:00')).timestamp()) - 60
        evidence[field]['scope']['direction'] = direction
    return {key: transfer[key] for key in ('id', 'direction', 'ticket', 'comparison_class')} | {
        'segments': list(refs), 'evidence': evidence}


def payload():
    routes = graph()
    # An interline pair on the exact #23 graph, preserving physical IDs/aliases.
    routes['segments'][2]['operating'] = 'YY3'
    intent = sample()['intent']
    intent['request'].update(origin='BOS', destination='VIE', outbound_date='2028-05-01', return_date='2028-05-12')
    data = {'intent': intent, 'routes': routes, 'evaluated_at': '2028-05-01T07:30:00Z',
            'flights': {'2': {'revision': 'r1', 'departure_zone': 'America/New_York', 'arrival_zone': 'Europe/Berlin'},
                        '3': {'revision': 'r1', 'departure_zone': 'Europe/Berlin', 'arrival_zone': 'Europe/Vienna'}},
            'connections': []}
    data['connections'].append(binding(data))
    return data


def detail(result, ref='connection-a'):
    return next(row for row in result['connections'] if row['transfer_id'] == ref)


class Connections(unittest.TestCase):
    def test_exact_route_identity_and_dated_interline_evidence_are_retained(self):
        data = payload()
        original = copy.deepcopy(data)
        result = evaluate(data)
        row = detail(result)
        self.assertEqual(row['decision'], 'compliant')
        self.assertTrue(row['eligible_for_compliant_handoff'])
        self.assertEqual(row['layover_minutes'], 150)
        self.assertEqual(row['resolved_facts']['departure_operator']['value'], 'YY')
        self.assertEqual(row['resolved_facts']['arrival_operator']['value'], 'XX')
        self.assertEqual(row['scope']['date_pair'], ['2028-05-01', '2028-05-12'])
        canonical = next(segment for segment in result['segments'] if segment['id'] == '2')
        self.assertEqual(canonical['marketed'], ['XX2', 'YY107'])
        route = next(route for route in result['routes'] if route['id'] == 'outbound:2,3')
        self.assertEqual(route['through'][0]['segments'], ['8', '3'])
        self.assertEqual(next(route for route in result['routes'] if route['segments'] == ['5', '3'])['reasons'], ['airport-change'])
        independent = {fact['field']: fact for fact in row['evidence']}
        self.assertEqual(independent['arrival_terminal']['scope']['segments'], ['2'])
        self.assertEqual(independent['departure_terminal']['scope']['segments'], ['3'])
        for field in ('protection', 'through_check', 'mandatory_reclaim'):
            self.assertEqual(independent[field]['scope']['segments'], ['2', '3'])
            self.assertEqual(independent[field]['scope']['direction'], 'outbound')
        self.assertEqual(len({independent[field]['locator'] for field in ('protection', 'through_check', 'mandatory_reclaim')}), 3)
        self.assertEqual(result['coverage'], 'supplied-only')
        self.assertEqual(result['inventory'], 'not-checked')
        self.assertEqual(result['summary']['as_observed_age_seconds'], {'oldest': 60, 'newest': 60})
        self.assertEqual(result['summary']['suppressed'], 0)
        self.assertEqual(result, evaluate(copy.deepcopy(data)))
        self.assertEqual(data, original)
        json.dumps(result, allow_nan=False)

    def test_removing_dated_assignment_is_conditional_with_specific_recheck(self):
        data = payload()
        evidence = data['connections'][0]['evidence']
        terminal = evidence.pop('arrival_terminal')
        row = detail(evaluate(data))
        self.assertEqual(row['decision'], 'conditional')
        self.assertIn({'code': 'missing_or_unverified', 'field': 'arrival_terminal'}, row['gaps'])
        self.assertEqual(row['next'], 'confirm_evidence')
        self.assertTrue(row['recheck_required'])
        self.assertFalse(row['eligible_for_compliant_handoff'])
        terminal.update(confidence='inferred', reason='unique_route_assignment')
        evidence['arrival_terminal'] = terminal
        row = detail(evaluate(data))
        self.assertEqual(row['decision'], 'conditional')
        self.assertEqual(row['resolved_facts']['arrival_terminal']['confidence'], 'inferred')
        self.assertIn('terminal_inferred_pending_confirmation', codes(row, 'disclosures'))

    def test_reclaim_veto_survives_through_tag_and_unknown_terminal(self):
        data = payload()
        evidence = data['connections'][0]['evidence']
        evidence['mandatory_reclaim']['value'] = True
        del evidence['arrival_terminal']
        row = detail(evaluate(data))
        self.assertEqual(row['decision'], 'rejected')
        self.assertIn('mandatory_reclaim', codes(row))
        self.assertTrue(row['resolved_facts']['through_check']['value'])
        self.assertIn({'code': 'missing_or_unverified', 'field': 'arrival_terminal'}, row['gaps'])
        data['intent']['request']['required_bags']['checked_per_traveler'] = 0
        self.assertEqual(detail(evaluate(data))['decision'], 'conditional')

    def test_return_facts_and_policy_are_bound_independently(self):
        data = payload()
        data['routes']['segments'] += [
            leg('14', 'VIE', 'FRA', '2028-05-12T08:00+02:00', '2028-05-12T09:30+02:00'),
            leg('15', 'FRA', 'BOS', '2028-05-12T12:00+02:00', '2028-05-12T15:00-04:00')]
        data['flights'].update({
            '14': {'revision': 'return-r1', 'departure_zone': 'Europe/Vienna', 'arrival_zone': 'Europe/Berlin'},
            '15': {'revision': 'return-r1', 'departure_zone': 'Europe/Berlin', 'arrival_zone': 'America/New_York'}})
        data['connections'].append(binding(data, ('14', '15'), 'return', 'connection-return'))
        data['intent']['policy'] = {'revision': 'p2', 'rules': [rule('same_operator', True, airport='FRA', direction='return')]}
        result = evaluate(data)
        self.assertEqual(detail(result)['decision'], 'compliant')
        self.assertEqual(detail(result, 'connection-return')['decision'], 'compliant')
        data['connections'][1]['evidence']['mandatory_reclaim']['value'] = True
        result = evaluate(data)
        self.assertEqual(detail(result)['decision'], 'compliant')
        self.assertEqual(detail(result, 'connection-return')['decision'], 'rejected')
        data['connections'][1]['evidence']['arrival_terminal']['scope']['direction'] = 'outbound'
        with self.assertRaises(ConnectionError):
            evaluate(data)

    def test_stale_revision_and_wrong_leg_never_confirm_current_assignment(self):
        for mutate in ('revision', 'leg', 'date', 'ticket', 'party'):
            with self.subTest(mutate=mutate):
                data = payload()
                scope = data['connections'][0]['evidence']['arrival_terminal']['scope']
                if mutate == 'revision':
                    data['flights']['2']['revision'] = 'r2'
                elif mutate == 'leg':
                    scope.update(segments=['3'], flight_revisions={'3': 'r1'})
                elif mutate == 'date':
                    scope['travel_date'] = '2028-05-02'
                elif mutate == 'ticket':
                    scope['ticket'] = 'another-ticket'
                else:
                    scope['party'] = ['another-traveler']
                row = detail(evaluate(data))
                self.assertEqual(row['decision'], 'conditional')
                self.assertNotIn('arrival_terminal', row['resolved_facts'])
                self.assertFalse(row['eligible_for_compliant_handoff'])

    def test_policy_precedence_is_delegated_with_provenance(self):
        data = payload()
        data['connections'][0]['evidence']['departure_terminal']['value'] = 'T4'
        data['intent']['policy'] = {'revision': 'p2', 'rules': [rule('international_terminal_change', True, airport='FRA')]}
        row = detail(evaluate(data))
        self.assertEqual(row['decision'], 'conditional')
        self.assertIn('airport_override_conflict', codes(row, 'gaps'))
        data['intent']['request']['constraints'] = [rule('international_terminal_change', True, scope='trip', key='trip-terminal')]
        row = detail(evaluate(data))
        self.assertEqual(row['decision'], 'compliant')
        self.assertTrue(any(p['source'] == 'trip' and p['field'] == 'international_terminal_change' for p in row['policy_provenance']))

    def test_protection_bag_rules_and_official_terminal_equivalence_remain_independent(self):
        for field, bad_reason in [('protection', 'same_cart'), ('through_check', 'alliance'), ('mandatory_reclaim', 'through_tag')]:
            with self.subTest(field=field):
                data = payload()
                data['connections'][0]['evidence'][field]['reason'] = bad_reason
                self.assertEqual(detail(evaluate(data))['decision'], 'conditional')
        data = payload()
        evidence = data['connections'][0]['evidence']
        evidence['arrival_terminal']['value'] = 'HALL3'
        equivalence = copy.deepcopy(evidence['protection'])
        equivalence.update(value=[['HALL3', 'T3']], unit='terminal_pairs', source_kind='airport', locator='airport-map')
        equivalence.pop('reason')
        evidence['terminal_equivalence'] = equivalence
        self.assertEqual(detail(evaluate(data))['decision'], 'compliant')
        equivalence['source_kind'] = 'search'
        self.assertNotEqual(detail(evaluate(data))['decision'], 'compliant')

    def test_ticket_and_comparison_options_cannot_fill_each_others_gaps(self):
        data = payload()
        other = binding(data, ref='another-ticket-option')
        other['comparison_class'] = 'first-continuous'
        del data['connections'][0]['evidence']['protection']
        del other['evidence']['through_check']
        data['connections'].append(other)
        result = evaluate(data)
        self.assertEqual(detail(result)['decision'], 'conditional')
        self.assertEqual(detail(result, 'another-ticket-option')['decision'], 'conditional')
        self.assertEqual(result['compliant'], [])
        pair = next(pair for pair in result['transfer_pairs'] if pair['segments'] == ['2', '3'])
        self.assertEqual(pair['options'], ['connection-a', 'another-ticket-option'])

    def test_missing_bindings_preserve_graph_paths_and_gaps(self):
        data = payload()
        data.update(connections=[], flights={})
        result = evaluate(data)
        self.assertEqual(len(result['routes']), 10)
        self.assertEqual(result['compliant'], [])
        self.assertTrue(all(row['decision'] == 'conditional' for row in result['connections']))
        self.assertTrue(all(row['gaps'] == [{'code': 'connection_evidence_missing', 'field': 'evidence'}] for row in result['connections']))
        self.assertEqual(result['summary']['rejected_routes'], 4)
        self.assertTrue(any(route['direction'] == 'return' for route in result['routes']))

    def test_schedule_identity_disagreement_or_conflict_invalidates_selection(self):
        for change in ('operator', 'conflict', 'unknown'):
            with self.subTest(change=change):
                data = payload()
                if change == 'operator':
                    data['connections'][0]['evidence']['arrival_operator']['value'] = 'ZZ'
                elif change == 'conflict':
                    data['routes']['segments'][7]['arrival'] = '2028-05-02T06:40+02:00'
                else:
                    data['routes']['segments'][1]['operating'] = None
                    data['routes']['segments'][7]['operating'] = None
                row = detail(evaluate(data))
                self.assertEqual(row['decision'], 'conditional')
                self.assertTrue(row['selection_invalidated'])
                self.assertFalse(row['eligible_for_compliant_handoff'])

    def test_valid_transfer_does_not_make_rejected_through_route_eligible(self):
        data = payload()
        data['flights'].update({
            '5': {'revision': 'r1', 'departure_zone': 'America/New_York', 'arrival_zone': 'America/New_York'},
            '10': {'revision': 'r1', 'departure_zone': 'America/New_York', 'arrival_zone': 'Europe/Berlin'}})
        data['connections'].append(binding(data, ('5', '10'), ref='extra-route-transfer'))
        row = detail(evaluate(data), 'extra-route-transfer')
        self.assertEqual(row['decision'], 'compliant')
        self.assertFalse(row['route_candidate'])
        self.assertFalse(row['eligible_for_compliant_handoff'])
        self.assertIn('route_requires_resolution', codes(row, 'disclosures'))

    def test_nonautonomous_nonstop_and_clock_validation(self):
        data = payload()
        data['routes']['segments'] = [data['routes']['segments'][0], data['routes']['segments'][6]]
        data['routes']['through'] = []
        data.update(connections=[], flights={})
        result = evaluate(data)
        self.assertEqual(result['connections'], [])
        self.assertEqual(result['summary']['nonstops'], 2)
        data['evaluated_at'] = '2028-05-01T08:30:00+01:00'
        with self.assertRaises(ConnectionError):
            evaluate(data)

    def test_bad_inputs_raise_only_sanitized_connection_errors(self):
        for case in ('alias', 'date', 'zone', 'clock', 'pair', 'private', 'missing-direction', 'revision'):
            with self.subTest(case=case):
                data = payload()
                marker = 'private-person@example.invalid'
                if case == 'alias':
                    data['connections'][0]['segments'][0] = '8'
                elif case == 'date':
                    data['intent']['request']['outbound_date'] = '2028-05-03'
                elif case == 'zone':
                    data['flights']['2']['arrival_zone'] = marker
                elif case == 'clock':
                    data['routes']['segments'][1]['arrival'] = None
                    data['routes']['segments'][7]['arrival'] = None
                elif case == 'pair':
                    data['connections'][0]['segments'] = ['3', '2']
                elif case == 'private':
                    data['connections'][0]['evidence']['protection']['locator'] = marker
                elif case == 'revision':
                    data['flights']['2']['revision'] = marker
                else:
                    del data['connections'][0]['evidence']['protection']['scope']['direction']
                with self.assertRaises(ConnectionError) as raised:
                    evaluate(data)
                self.assertNotIn(marker, str(raised.exception))
                self.assertIsInstance(raised.exception, ValueError)
