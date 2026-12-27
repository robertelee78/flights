import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights.intent import IntentError, Preferences, preferences, resolve
from flights.private import ConsentError
from flights.storage import Storage
from test_storage import IsolatedProtection


def request(**changes):
    result = {
        'origin': 'AAA', 'destination': 'BBB', 'outbound_date': '2027-04-10',
        'return_date': '2027-04-20', 'trip_type': 'round_trip', 'date_mode': 'flexible',
        'anchor_kind': 'home_departure', 'travel_mode': 'vacation',
        'party': [{'traveler_ref': 'traveler-a', 'age_outbound': 35, 'age_return': 35}],
        'point_of_sale': 'US', 'currency': 'USD',
        'required_bags': {'checked_per_traveler': 1, 'cabin_per_traveler': 1},
    }
    result.update(changes)
    return result


def rule(field, value, *, key='rule-a', scope='general', strength='hard', direction='both', airport=None):
    scoped = {'kind': scope}
    if airport:
        scoped['airport'] = airport
    return {'id': key, 'field': field, 'value': value, 'scope': scoped,
            'direction': direction, 'strength': strength}


def policy(*rules):
    return {'revision': 'synthetic-r1', 'rules': list(rules)}


class IntentTests(unittest.TestCase):
    def test_default_premium_first_floor_and_repeatable_snapshot(self):
        payload = {'request': request()}
        original = copy.deepcopy(payload)
        with patch('flights.intent.Storage', side_effect=AssertionError('pure resolver opened storage')):
            result = resolve(payload)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(payload, original)
        effective = result['effective_policy']['outbound']
        self.assertEqual(effective['cabin_floor'], 'business')
        self.assertEqual(effective['long_haul_preference'], 'first')
        self.assertTrue(effective['allow_first_premium'])
        self.assertTrue(effective['blocked_middle_business'])
        self.assertEqual(effective['ranking'], 'comfort_first')
        self.assertEqual(result['request']['date_window'], {'before': 10, 'after': 10})
        self.assertEqual(resolve({'request': result['request'], 'policy': result['policy']}), result)

    def test_mutating_one_result_cannot_change_later_default_resolution(self):
        first = resolve({'request': request()})
        first['effective_policy']['outbound']['seat_groups'].append('adjacent_pairs')
        first['effective_policy']['outbound']['allowed_terminal_pairs'].append(['T1', 'T2'])
        later = resolve({'request': request()})
        self.assertEqual(later['effective_policy']['outbound']['seat_groups'], ['private_direct_aisle'])
        self.assertEqual(later['effective_policy']['outbound']['allowed_terminal_pairs'], [])

    def test_missing_party_never_becomes_one_adult(self):
        trip = request()
        del trip['party']
        result = resolve({'request': trip})
        self.assertEqual(result['status'], 'needs_input')
        self.assertNotIn('party', result['request'])
        self.assertIn(('missing_trip_field', 'party'), {(i['code'], i['field']) for i in result['issues']})
        with self.assertRaises(IntentError):
            resolve({'request': request(party=[])})

    def test_family_ages_ticketing_and_relationships(self):
        family = [
            {'traveler_ref': 'adult-a', 'age_outbound': 35, 'age_return': 35},
            {'traveler_ref': 'child-a', 'age_outbound': 7, 'age_return': 8,
             'individually_ticketed': True},
        ]
        relationships = [{'adult': 'adult-a', 'child': 'child-a', 'relationship': 'within_reach'}]
        result = resolve({'request': request(party=family, seating_relationships=relationships)})
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['request']['party'][1]['age_return'], 8)
        self.assertEqual(result['effective_policy']['outbound']['seat_groups'],
                         ['central_adults_flanked_children', 'pairs_consecutive_rows'])
        family[1].pop('individually_ticketed')
        family[1].pop('age_return')
        blocked = resolve({'request': request(party=family)})
        self.assertEqual(blocked['status'], 'needs_input')
        self.assertTrue({'child_ticketing_required', 'missing_party_age'} <= {i['code'] for i in blocked['issues']})
        reversed_roles = [{'adult': 'child-a', 'child': 'adult-a', 'relationship': 'adjacent'}]
        result = resolve({'request': request(party=family, seating_relationships=reversed_roles)})
        self.assertIn('party_relationship_conflict', {i['code'] for i in result['issues']})

    def test_scope_direction_strict_hub_fallback_and_solo_independence(self):
        snapshot = policy(
            rule('seat_groups', ['adult_child_pairs'], scope='family'),
            rule('connection_min_minutes', 150, key='work-min', scope='work'),
            rule('allowed_terminal_pairs', [['T3', 'T3']], key='hub-terminals', scope='airport', airport='CCC'),
            rule('same_operator', True, key='hub-carrier', scope='airport', airport='CCC'),
            rule('fallback_tier', 'last_resort', key='hub-fallback', scope='airport', airport='DDD', direction='return'),
        )
        result = resolve({'request': request(travel_mode='work'), 'policy': snapshot})
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['effective_policy']['outbound']['seat_groups'], ['private_direct_aisle'])
        self.assertEqual(result['effective_policy']['outbound']['connection_min_minutes'], 150)
        strict = result['effective_policy']['airports']['CCC']['outbound']
        self.assertEqual(strict['allowed_terminal_pairs'], [['T3', 'T3']])
        self.assertTrue(strict['same_operator'])
        self.assertEqual(result['effective_policy']['airports']['DDD']['return']['fallback_tier'], 'last_resort')
        self.assertEqual(result['effective_policy']['airports']['DDD']['outbound']['fallback_tier'], 'primary')
        provenance = next(p for p in result['provenance'] if p['field'] == 'same_operator' and p['airport'] == 'CCC')
        self.assertEqual((provenance['id'], provenance['source'], provenance['version']),
                         ('hub-carrier', 'approved_default', 'synthetic-r1'))

    def test_explicit_trip_precedence_and_hard_over_soft(self):
        snapshot = policy(rule('connection_min_minutes', 180),
                          rule('connection_min_minutes', 120, key='soft-work', scope='work', strength='preference'))
        baseline = resolve({'request': request(travel_mode='work'), 'policy': snapshot})
        self.assertEqual(baseline['effective_policy']['outbound']['connection_min_minutes'], 180)
        trip_rule = rule('connection_min_minutes', 150, key='trip-min', scope='trip')
        result = resolve({'request': request(constraints=[trip_rule]), 'policy': snapshot})
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['effective_policy']['outbound']['connection_min_minutes'], 150)
        self.assertEqual(baseline['policy'], result['policy'])

    def test_hard_conflict_and_unsafe_rules_need_clarification(self):
        conflicting = policy(rule('connection_min_minutes', 150),
                             rule('connection_min_minutes', 180, key='other-rule'))
        result = resolve({'request': request(), 'policy': conflicting})
        self.assertEqual(result['status'], 'needs_input')
        self.assertIn('hard_rule_conflict', {i['code'] for i in result['issues']})
        for field, value in [('cabin_floor', 'economy'), ('direct_seller_only', False),
                             ('self_transfer', True), ('max_connections', 2)]:
            with self.subTest(field=field):
                result = resolve({'request': request(), 'policy': policy(rule(field, value))})
                self.assertIn('nondelegable_policy_conflict', {i['code'] for i in result['issues']})
        result = resolve({'request': request(), 'policy': policy(
            rule('connection_min_minutes', 90, scope='airport', airport='CCC'))})
        self.assertIn('airport_override_conflict', {i['code'] for i in result['issues']})

    def test_exact_dates_and_dated_bounds_not_expanded(self):
        result = resolve({'request': request(date_mode='exact')})
        self.assertEqual(result['request']['date_window'], {'before': 0, 'after': 0})
        self.assertNotIn('seeds', result)
        exact_conflict = resolve({'request': request(date_mode='exact', date_window={'before': 1, 'after': 0})})
        self.assertIn('exact_anchor_conflict', {i['code'] for i in exact_conflict['issues']})
        bounds = [{'direction': 'outbound', 'kind': 'arrival_before',
                   'at': '2027-04-11T10:00:00+00:00', 'zone': 'Etc/UTC'},
                  {'direction': 'outbound', 'kind': 'arrival_after',
                   'at': '2027-04-11T12:00:00+00:00', 'zone': 'Etc/UTC'}]
        conflict = resolve({'request': request(hard_bounds=bounds)})
        self.assertIn('hard_time_conflict', {i['code'] for i in conflict['issues']})
        bounds[0]['zone'] = 'America/New_York'
        with self.assertRaises(IntentError):
            resolve({'request': request(hard_bounds=bounds)})

    def test_rejects_identity_untyped_quantities_and_forged_provenance(self):
        invalid = [
            {'request': request(), 'profiles': {}},
            {'request': request(name='Synthetic Name')},
            {'request': request(party=[{'traveler_ref': 'a', 'birth': '2000-01-01'}])},
            {'request': request(required_bags={'checked_per_traveler': True, 'cabin_per_traveler': 1})},
            {'request': request(currency='USD\n')},
            {'request': request(), 'policy': {'revision': 'r1', 'rules': [
                rule('ranking', 'comfort_first') | {'source': 'trip'}]}},
        ]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(IntentError):
                resolve(payload)

    def test_missing_return_and_revision_currency_conflicts(self):
        trip = request(policy_revision='stale', price_limit={'currency': 'EUR', 'party_total_minor': 1000})
        del trip['return_date']
        result = resolve({'request': trip})
        self.assertEqual(result['status'], 'needs_input')
        self.assertTrue({'missing_trip_field', 'policy_revision_conflict', 'currency_conflict'} <= {i['code'] for i in result['issues']})


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='flights-intent-test-')
        self.addCleanup(temporary.cleanup)
        self.store = Storage(Path(temporary.name).resolve() / 'state', protection=IsolatedProtection())
        self.addCleanup(self.store.close)
        self.controller = Preferences(self.store)

    def save(self, rules=None):
        with patch('flights.private.dialog', return_value={}):
            return self.controller.correct(rules or [rule('ranking', 'comfort_first')])

    def test_declined_correction_preserves_revision_and_running_plan(self):
        self.save()
        old = self.controller.snapshot()
        active = resolve({'request': request(), 'policy': old})
        self.store.create_run('active-plan', pinned=True)
        self.store.put_record('active-intent', 'active-plan', 'intent', active)
        with patch('flights.private.dialog', return_value=None) as dialog:
            result = self.controller.correct([rule('ranking', 'fastest')])
        self.assertEqual(result, {'status': 'cancelled', 'changed': False})
        self.assertEqual(self.controller.snapshot(), old)
        self.assertEqual(self.store.export()['policies'], 1)
        saved = self.store.connection.execute("SELECT payload FROM storage_records WHERE id='active-intent'").fetchone()[0]
        self.assertEqual(json.loads(saved), active)
        detail = '\n'.join(call.args[1] for call in dialog.call_args_list)
        self.assertIn('Old values and scopes', detail)
        self.assertIn('New values and scopes', detail)
        self.assertIn('Existing plans and watches do not change', detail)

    def test_cancelling_later_native_review_page_does_not_save(self):
        self.save()
        old = self.controller.snapshot()
        pairs = [[f'T{i}', f'T{i}'] for i in range(32)]
        with patch('flights.private.dialog', side_effect=[{}, None]) as dialog:
            result = self.controller.correct([rule('allowed_terminal_pairs', pairs, scope='airport', airport='CCC')])
        self.assertEqual(result, {'status': 'cancelled', 'changed': False})
        self.assertEqual(dialog.call_count, 2)
        self.assertEqual(self.controller.snapshot(), old)
        self.assertEqual(self.store.export()['policies'], 1)

    def test_rejected_conflicting_or_forged_approval_never_mutates(self):
        for rules in ([rule('self_transfer', True)],
                      [rule('ranking', 'comfort_first'), rule('ranking', 'fastest', key='conflict')]):
            with self.subTest(rules=rules), patch('flights.private.dialog') as dialog:
                with self.assertRaises(IntentError):
                    self.controller.correct(rules)
                dialog.assert_not_called()
        with patch('flights.intent.Storage') as storage, patch('sys.stdin', io.StringIO('{"rules":[],"approved":true}')), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(preferences(['correct']), 2)
            storage.assert_not_called()
        with patch('flights.intent.Storage') as storage, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(preferences(['correct', '--yes']), 2)
            storage.assert_not_called()
        self.assertIsNone(self.controller.snapshot())
        self.assertEqual(self.store.export()['policies'], 0)

    def test_native_unavailability_is_not_consent(self):
        with patch('flights.private.dialog', side_effect=ConsentError('unavailable')):
            with self.assertRaises(ConsentError):
                self.controller.correct([rule('ranking', 'fastest')])
        self.assertIsNone(self.controller.snapshot())

    def test_revoke_retains_historical_snapshot_and_forget_removes_owned_data_only(self):
        self.save()
        old = self.controller.snapshot()
        active = resolve({'request': request(), 'policy': old})
        self.store.put_profile('unrelated-traveler', {'name': 'Synthetic Private'})
        self.store.put_policy('unrelated-policy', {'unrelated': True})
        with patch('flights.private.dialog', return_value=None):
            self.assertEqual(self.controller.revoke()['status'], 'cancelled')
        self.assertEqual(self.controller.snapshot(), old)
        with patch('flights.private.dialog', return_value={}):
            self.assertTrue(self.controller.revoke()['changed'])
        self.assertIsNone(self.controller.snapshot())
        self.assertEqual(self.store.get_policy(old['revision']), old)
        self.assertEqual(resolve({'request': active['request'], 'policy': active['policy']}), active)
        with patch('flights.private.dialog', return_value=None):
            self.assertEqual(self.controller.forget()['status'], 'cancelled')
        self.assertIsNotNone(self.store.get_policy(old['revision']))
        with patch('flights.private.dialog', return_value={}):
            self.assertTrue(self.controller.forget()['changed'])
        self.assertIsNone(self.store.get_policy(old['revision']))
        self.assertIsNotNone(self.store.get_profile('unrelated-traveler'))
        self.assertEqual(self.store.get_policy('unrelated-policy'), {'unrelated': True})

    def test_operator_output_is_metadata_only_and_duplicates_rejected(self):
        output = io.StringIO()
        with patch('flights.intent.Storage', return_value=contextlib.nullcontext(self.store)), patch('sys.stdin', io.StringIO(json.dumps({'rules': [rule('ranking', 'fastest')]}))), patch('flights.private.dialog', return_value={}), contextlib.redirect_stdout(output):
            self.assertEqual(preferences(['correct']), 0)
        self.assertEqual(set(json.loads(output.getvalue())), {'status', 'changed', 'revision'})
        self.assertNotIn('fastest', output.getvalue())
        with patch('flights.intent.Storage') as storage, patch('sys.stdin', io.StringIO('{"rules":[],"rules":[]}')), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(preferences(['correct']), 2)
            storage.assert_not_called()


if __name__ == '__main__':
    unittest.main()
