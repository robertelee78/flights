"""Synthetic native-only tests. No browser, account or authentication page."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import private
from flights.capabilities import Matrix
from flights.selected_access import (AccessDenied, AUTHORIZATION_SECONDS, ORIGINS,
                                     SelectedAccess, USER_CONTROL_SECONDS)


def selection():
    return dict(site='delta', itinerary='private-route-1', revision='private-revision-1',
                party=2, total_minor=120000, currency='USD', missing='none')


class SelectedAccessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        self.choice = selection()
        self.now = 100.0
        self.prompts = []
        self.access = self.make_access()

    def approval(self, title, detail):
        self.prompts.append((title, detail))
        return {}

    def make_access(self, **kwargs):
        return SelectedAccess(self.data, lambda: self.choice, approve=kwargs.get('approve', self.approval),
                              clock=lambda: self.now)

    def send(self, operation, **changes):
        msg = dict(operation=operation, tab=7, origin=ORIGINS['delta'])
        msg.update(changes)
        return self.access.handle(msg)

    def authorize(self):
        self.assertEqual(self.send('start'), dict(status='detached', state='user_control',
                                                 reason='sign_in_locally'))
        self.assertEqual(self.send('return'), dict(status='ok', state='authorized',
                                                  reason='local_traveler_entry_only'))

    def assert_denied(self, reason=None, **changes):
        arguments = dict(tab=7, origin=ORIGINS['delta'])
        arguments.update(changes)
        with self.assertRaises(AccessDenied) as error:
            self.access.consume(**arguments)
        if reason:
            self.assertEqual(str(error.exception), reason)
        return str(error.exception)

    def test_start_detaches_and_return_only_authorizes_one_local_entry(self):
        self.authorize()
        self.assertEqual(len(self.prompts), 3)
        start = self.prompts[0][1]
        for value in ('delta', 'private-route-1', 'private-revision-1', 'Party: 2',
                      'USD 1200.00', 'Missing costs: none', 'All readers remain detached'):
            self.assertIn(value, start)
        self.assertIn('exact account', self.prompts[1][1])
        self.assertIn('displayed itinerary, party, currency and total', self.prompts[2][1])
        self.assertTrue(self.access.current(7, ORIGINS['delta']))
        approved = self.access.consume(7, ORIGINS['delta'])
        self.assertEqual(approved, self.choice)
        self.assertIsNot(approved, self.choice)
        self.assertEqual(self.access.state, 'handoff')
        self.assertTrue(self.access.lock.exists())
        self.assert_denied('authorization_required')
        self.assertEqual(self.send('return')['status'], 'blocked')
        self.assertEqual(self.send('start')['reason'], 'profile_locked')

    def test_start_and_sign_in_never_allow_consumption(self):
        self.assert_denied('authorization_required')
        self.send('start')
        self.assert_denied('authorization_required')
        self.assertTrue(self.access.lock.exists())
        self.assertEqual(self.send('return')['reason'], 'authorization_required')

    def test_private_cancellation_before_start_creates_no_profile_lock(self):
        self.access.approve = lambda *_: None
        result = self.send('start')
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['reason'], 'start_cancelled')
        self.assertFalse(self.access.lock.exists())
        self.assert_denied()
        self.access.approve = self.approval
        self.assertEqual(self.send('start')['state'], 'user_control')

    def test_account_and_display_confirmation_cancellation_keep_lock(self):
        self.send('start')
        self.access.approve = lambda *_: None
        self.assertEqual(self.send('return')['reason'], 'account_unconfirmed')
        self.assert_denied()
        self.assertTrue(self.access.lock.exists())
        self.access.approve = self.approval
        self.send('abandon')
        self.send('start')
        answers = iter(({}, None))
        self.access.approve = lambda *_: next(answers)
        self.assertEqual(self.send('return')['reason'], 'selection_unconfirmed')
        self.assert_denied()
        self.assertTrue(self.access.lock.exists())

    def test_malformed_private_answer_cannot_assert_an_account_match(self):
        self.send('start')
        self.access.approve = lambda *_: {'account_match': False, 'account': 'private-account'}
        self.assertEqual(self.send('return')['reason'], 'confirmation_denied')
        self.assert_denied()
        self.assertTrue(self.access.lock.exists())

    def test_return_twice_burns_prior_authorization(self):
        self.authorize()
        self.assertEqual(self.send('return')['reason'], 'return_denied')
        self.assert_denied()

    def test_status_is_safe_nonconsuming_and_does_not_extend_expiry(self):
        self.authorize()
        for _ in range(2):
            self.assertEqual(self.send('status'), dict(status='ok', state='authorized',
                                                     reason='local_traveler_entry_only'))
            self.assertTrue(self.access.current(7, ORIGINS['delta']))
        self.now += AUTHORIZATION_SECONDS
        self.assertEqual(self.send('status')['reason'], 'expired')
        self.assert_denied()
        self.assertTrue(self.access.lock.exists())

    def test_sign_in_and_entry_deadlines_expire_at_equality(self):
        self.send('start')
        self.now += USER_CONTROL_SECONDS
        self.assertEqual(self.send('return')['reason'], 'expired')
        self.assertEqual(len(self.prompts), 1)
        self.send('abandon')
        self.authorize()
        self.now += AUTHORIZATION_SECONDS - 0.01
        self.assertTrue(self.access.current(7, ORIGINS['delta']))
        self.now += 0.01
        self.assert_denied('expired')

    def test_cancel_interrupt_and_disconnect_revoke_without_releasing_lock(self):
        for operation in ('cancel', 'interrupt', 'disconnect'):
            with self.subTest(operation=operation):
                self.authorize()
                if operation == 'disconnect':
                    result = self.access.detach()
                else:
                    result = self.send(operation)
                self.assertEqual(result['status'], 'detached')
                self.assert_denied()
                self.assertTrue(self.access.lock.exists())
                self.assertEqual(self.send('start')['reason'], 'profile_locked')
                self.assertEqual(self.send('abandon')['reason'], 'abandoned')

    def test_unknown_detachment_reason_is_never_reflected(self):
        self.authorize()
        result = self.access.detach('https://private.example/session?token=secret')
        self.assertEqual(result['reason'], 'interrupted')
        self.assert_denied()

    def test_same_tab_and_exact_origin_required_on_return_and_consume(self):
        for change in ({'tab': 8}, {'origin': ORIGINS['virgin-atlantic']},
                       {'origin': ORIGINS['delta'] + '/'}, {'origin': 'https://delta.com'},
                       {'origin': 'http://www.delta.com'}, {'origin': 'https://www.delta.com.evil'},
                       {'origin': 'https://www.delta.com:443'}):
            with self.subTest(change=change):
                self.send('start')
                self.assertEqual(self.send('return', **change)['reason'], 'surface_mismatch')
                self.assert_denied()
                self.send('abandon')
                self.authorize()
                self.assert_denied('surface_mismatch', **change)
                self.assert_denied('authorization_required')
                self.send('abandon')

    def test_wrong_start_origin_cannot_prompt_or_lock(self):
        self.assertEqual(self.send('start', origin=ORIGINS['virgin-atlantic'])['reason'],
                         'surface_mismatch')
        self.assertEqual(self.prompts, [])
        self.assertFalse(self.access.lock.exists())

    def test_virgin_has_separate_exact_scope(self):
        self.choice['site'] = 'virgin-atlantic'
        for operation in ('start', 'return'):
            result = self.send(operation, origin=ORIGINS['virgin-atlantic'])
            self.assertNotEqual(result['status'], 'blocked')
        self.assertEqual(self.access.consume(7, ORIGINS['virgin-atlantic']), self.choice)
        self.assertTrue(self.access.lock.exists())

    def test_no_request_can_supply_scope_approval_identifiers_or_actions(self):
        for extra in ({'approved': True}, {'selection': selection()}, {'grant': 'replay'},
                      {'account_match': True}, {'account': 'private-account'},
                      {'url': ORIGINS['delta'] + '/login'}, {'snapshot': {}},
                      {'version': 'selected-access/v1'}, {'schema': 'forged'}):
            with self.subTest(extra=extra):
                self.assertEqual(self.send('start', **extra)['reason'], 'message_denied')
        for operation in ('read', 'research', 'checkout', 'cart', 'purchase', 'entry', 'consume'):
            self.assertEqual(self.send(operation)['reason'], 'message_denied')
        self.assertEqual(self.prompts, [])
        self.assertFalse(self.access.lock.exists())

    def test_malformed_message_burns_even_existing_authorization(self):
        for msg in (None, [], {}, {'operation': []},
                    dict(operation='status', tab=True, origin=ORIGINS['delta']),
                    dict(operation='status', tab=0, origin=ORIGINS['delta']),
                    dict(operation='status', tab=7.0, origin=ORIGINS['delta']),
                    dict(operation='status', tab=7, origin=['https://www.delta.com']),
                    dict(operation='status', tab=7, origin=ORIGINS['delta'], approved=True)):
            with self.subTest(msg=msg):
                self.authorize()
                self.assertEqual(self.access.handle(msg)['status'], 'blocked')
                self.assert_denied()
                self.send('abandon')

    def test_scope_drift_at_return_status_and_consume_never_grants(self):
        changes = dict(site='virgin-atlantic', itinerary='private-route-2', revision='private-r2',
                       party=3, total_minor=120001, currency='EUR', missing='seat fee')
        for field, value in changes.items():
            for operation in ('return', 'status', 'consume'):
                with self.subTest(field=field, operation=operation):
                    self.choice = selection()
                    if operation == 'return':
                        self.send('start')
                    else:
                        self.authorize()
                    self.choice[field] = value
                    if operation == 'consume':
                        self.assert_denied()
                    else:
                        self.assertEqual(self.send(operation)['status'], 'blocked')
                    self.assert_denied('authorization_required')
                    self.assertTrue(self.access.lock.exists())
                    self.send('abandon')

    def test_missing_selection_before_or_after_start_is_not_usable(self):
        self.choice = None
        self.assertEqual(self.send('start')['reason'], 'selection_required')
        self.assertEqual(self.prompts, [])
        self.choice = selection()
        self.send('start')
        self.choice = None
        self.assertEqual(self.send('return')['reason'], 'selection_required')
        self.assert_denied()
        self.assertTrue(self.access.lock.exists())

    def test_selection_shape_types_and_display_are_validated_before_dialog(self):
        invalid = [dict(site='other'), dict(party=0), dict(party=True), dict(total_minor=True),
                   dict(total_minor=-1), dict(total_minor=1.5), dict(currency='EUR'),
                   dict(itinerary=''), dict(revision='hidden\nvalue'), dict(missing=' bad '),
                   dict(missing='x' * 81), dict(itinerary='a\u202eb')]
        for change in invalid:
            with self.subTest(change=change):
                self.choice = dict(selection(), **change)
                self.assertEqual(self.send('start')['reason'], 'selection_invalid')
        self.choice = dict(selection(), account='private-account')
        self.assertEqual(self.send('start')['reason'], 'selection_invalid')
        self.assertEqual(self.prompts, [])
        self.assertFalse(self.access.lock.exists())

    def test_scope_is_rechecked_after_every_private_confirmation(self):
        for mutate_at in (1, 2, 3):
            with self.subTest(mutate_at=mutate_at):
                self.choice = selection()
                calls = 0

                def approve(*_):
                    nonlocal calls
                    calls += 1
                    if calls == mutate_at:
                        self.choice['total_minor'] += 1
                    return {}

                self.access.approve = approve
                result = self.send('start')
                if mutate_at > 1:
                    result = self.send('return')
                self.assertEqual(result['reason'], 'selection_changed')
                self.assert_denied()
                self.assertEqual(self.access.lock.exists(), mutate_at > 1)
                self.access.approve = self.approval
                self.send('abandon')

    def test_expiry_during_confirmation_cannot_mint_a_fresh_authorization(self):
        self.send('start')

        def approve(*_):
            self.now += USER_CONTROL_SECONDS
            return {}

        self.access.approve = approve
        self.assertEqual(self.send('return')['reason'], 'expired')
        self.assert_denied()

    def test_site_off_and_disable_enable_cycle_revoke_authorization(self):
        matrix = Matrix(self.data)
        matrix.set_enabled('delta', False)
        self.assertEqual(self.send('start')['reason'], 'site_disabled')
        self.assertEqual(self.prompts, [])
        matrix.set_enabled('delta', True)
        self.authorize()
        matrix.set_enabled('delta', False)
        matrix.set_enabled('delta', True)
        self.assert_denied('site_changed')
        self.assertTrue(self.access.lock.exists())
        self.assertEqual(self.send('start')['reason'], 'profile_locked')

    def test_switch_and_version_changes_during_local_ui_stop_transition(self):
        for mutate_at in (1, 2, 3):
            with self.subTest(mutate_at=mutate_at):
                calls = 0

                def approve(*_):
                    nonlocal calls
                    calls += 1
                    if calls == mutate_at:
                        Matrix(self.data).set_enabled('delta', False)
                    return {}

                self.access.approve = approve
                result = self.send('start')
                if mutate_at > 1:
                    result = self.send('return')
                self.assertEqual(result['reason'], 'site_changed')
                self.assert_denied()
                self.access.approve = self.approval
                self.send('abandon')
                Matrix(self.data).set_enabled('delta', True)
        self.authorize()
        with patch('flights.selected_access.VERSION', 'selected-access/v2'):
            self.assert_denied('version_changed')

    def test_restart_cannot_resume_and_abandon_requires_new_local_confirmation(self):
        self.authorize()
        self.access = self.make_access()
        self.assertEqual(self.send('return')['reason'], 'authorization_required')
        self.assertEqual(self.send('start')['reason'], 'profile_locked')
        self.assert_denied()
        self.access.approve = lambda *_: None
        self.assertEqual(self.send('abandon')['reason'], 'abandon_cancelled')
        self.assertTrue(self.access.lock.exists())
        self.access.approve = self.approval
        self.assertEqual(self.send('abandon')['reason'], 'abandoned')
        self.assertFalse(self.access.lock.exists())
        self.authorize()

    def test_abandon_revokes_before_prompt_and_cannot_resurrect_on_cancel(self):
        self.authorize()

        def approve(*_):
            self.assert_denied('authorization_required')
            return None

        self.access.approve = approve
        self.assertEqual(self.send('abandon')['status'], 'cancelled')
        self.assertTrue(self.access.lock.exists())
        self.assert_denied('authorization_required')

    def test_second_connection_cannot_create_a_competing_workflow(self):
        self.send('start')
        other = self.make_access()
        result = other.handle(dict(operation='start', tab=8, origin=ORIGINS['delta']))
        self.assertEqual(result['reason'], 'profile_locked')
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.send('return')['state'], 'authorized')
        self.assertEqual(other.handle(dict(operation='abandon', tab=8,
                                           origin=ORIGINS['delta']))['reason'], 'abandoned')
        self.assert_denied('profile_locked')

    def test_foreign_checkout_lock_cannot_be_cleared_or_adopted(self):
        self.access.lock.write_text('controlled-fixture\n')
        self.access.lock.chmod(0o600)
        self.assertEqual(self.send('start')['reason'], 'profile_locked')
        self.assertEqual(self.send('abandon')['reason'], 'profile_locked')
        self.assertEqual(self.prompts, [])
        self.assertEqual(self.access.lock.read_text(), 'controlled-fixture\n')

    def test_competing_lock_acquired_during_start_confirmation_is_not_overwritten(self):
        def approve(*_):
            self.access.lock.write_text('controlled-fixture\n')
            self.access.lock.chmod(0o600)
            return {}

        self.access.approve = approve
        self.assertEqual(self.send('start')['reason'], 'profile_locked')
        self.assertEqual(self.access.lock.read_text(), 'controlled-fixture\n')
        self.assert_denied()

    def test_lock_replacement_during_abandonment_cannot_clear_new_workflow(self):
        self.send('start')

        def approve(*_):
            self.access.lock.write_text('controlled-fixture\n')
            return {}

        self.access.approve = approve
        self.assertEqual(self.send('abandon')['reason'], 'profile_locked')
        self.assertEqual(self.access.lock.read_text(), 'controlled-fixture\n')
        self.assert_denied()

    def test_no_private_scope_or_dialog_failure_escapes_or_is_persisted(self):
        replies = [self.send('start'), self.send('return'), self.send('status')]
        self.choice['revision'] = 'private-revision-2'
        replies.append(self.send('status'))
        replies.append(self.send('cancel'))
        for reply in replies:
            self.assertEqual(set(reply), {'status', 'state', 'reason'})
        wire = json.dumps(replies)
        persisted = self.access.lock.read_text()
        for private_value in ('private-route-1', 'private-revision-1', 'private-revision-2',
                              '120000', 'USD', 'delta'):
            self.assertNotIn(private_value, wire)
            self.assertNotIn(private_value, persisted)
        self.send('abandon')

        def unavailable(*_):
            raise private.ConsentError('private account token is secret')

        self.access.approve = unavailable
        result = self.send('start')
        self.assertEqual(result['reason'], 'local_access_unavailable')
        self.assertNotIn('secret', json.dumps(result))
        self.assertFalse(self.access.lock.exists())

    def test_liveness_check_revokes_for_every_consumer_gate(self):
        for gate in ('expiry', 'selection', 'site', 'tab', 'origin', 'lock', 'version'):
            with self.subTest(gate=gate):
                self.choice = selection()
                self.authorize()
                tab, origin = 7, ORIGINS['delta']
                if gate == 'expiry':
                    self.now += AUTHORIZATION_SECONDS
                elif gate == 'selection':
                    self.choice['party'] += 1
                elif gate == 'site':
                    Matrix(self.data).set_enabled('delta', False)
                elif gate == 'tab':
                    tab = 8
                elif gate == 'origin':
                    origin = ORIGINS['virgin-atlantic']
                elif gate == 'lock':
                    self.access.lock.unlink()
                version = 'changed' if gate == 'version' else 'selected-access/v1'
                with patch('flights.selected_access.VERSION', version):
                    self.assertFalse(self.access.current(tab, origin))
                self.assert_denied('authorization_required')
                self.send('abandon')
                Matrix(self.data).set_enabled('delta', True)

    def test_failed_lock_publication_never_leaves_a_partial_profile_lock(self):
        with patch('flights.selected_access.os.link', side_effect=OSError('private failure')):
            self.assertEqual(self.send('start')['reason'], 'local_access_unavailable')
        self.assertFalse(self.access.lock.exists())
        self.assert_denied()
        self.assertEqual(self.send('start')['state'], 'user_control')

    def test_failure_after_publication_is_recoverable_only_by_local_abandonment(self):
        with patch.object(self.access, 'clock', side_effect=OSError('private failure')):
            self.assertEqual(self.send('start')['reason'], 'local_access_unavailable')
        self.assertTrue(self.access.lock.exists())
        self.access = self.make_access()
        self.assertEqual(self.send('start')['reason'], 'profile_locked')
        self.assert_denied()
        self.assertEqual(self.send('abandon')['reason'], 'abandoned')
        self.assertFalse(self.access.lock.exists())
        self.authorize()

    def test_private_lock_and_symlink_storage_refusal(self):
        self.send('start')
        self.assertEqual(self.access.lock.stat().st_mode & 0o777, 0o600)
        self.send('abandon')
        target = self.data / 'unrelated'
        target.write_text('must not be touched')
        self.access.lock.symlink_to(target)
        self.assertEqual(self.send('start')['reason'], 'storage_denied')
        self.assertEqual(self.send('abandon')['reason'], 'storage_denied')
        self.assertEqual(target.read_text(), 'must not be touched')


if __name__ == '__main__':
    unittest.main()
