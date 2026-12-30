import io
import json
from pathlib import Path
import struct
import tempfile
import unittest

from flights.broker import Broker, FIXTURE_URL, PROTOCOL, VERSION, capabilities, main, native_host


def observation(state='research', passenger=None):
    if passenger is None:
        passenger = 'confirmed' if state in {'preparing', 'review'} else 'none'
    return dict(state=state, revision='r1', party=2, total=120000, currency='USD',
                seat='window' if state in {'preparing', 'review'} else 'none', account='anonymous',
                passenger=passenger, transfer='through', equipment='a320')


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.now = 100
        self.approvals = []
        self.field_requests = []
        def approve(title, detail):
            self.approvals.append((title, detail))
            return {}
        def fields(title, detail):
            self.field_requests.append((title, detail))
            return {'name': 'Synthetic Traveler'}
        self.broker = Broker(Path(self.temporary.name), approve=approve, fields=fields,
                             clock=lambda: self.now)
        self.token = None

    def send(self, operation, **fields):
        return self.broker.handle(dict(schema=PROTOCOL, operation=operation, **fields))

    def activate(self, state='research', **changes):
        msg = dict(tab=12, url=FIXTURE_URL, version=VERSION, snapshot=observation(state))
        msg.update(changes)
        result = self.send('activate', **msg)
        self.token = result.get('grant')
        return result

    def scoped(self):
        return dict(grant=self.token, tab=12, url=FIXTURE_URL, revision='r1')

    def step(self, action, state, snapshot=None):
        command = self.send('action', action=action, **self.scoped())
        self.assertEqual(command['status'], 'command')
        return self.send('complete', step=command['step'], snapshot=snapshot or observation(state),
                         **self.scoped())

    def test_reversible_workflow_stops_and_detaches_at_real_review(self):
        self.assertEqual(self.activate()['status'], 'active')
        self.assertEqual(self.step('search', 'selected')['state'], 'selected')
        self.assertEqual(self.step('revalidate', 'revalidated')['state'], 'revalidated')
        command = self.send('action', action='passenger', **self.scoped())
        self.assertEqual(command['name'], 'Synthetic Traveler')
        self.assertEqual(self.send('complete', step=command['step'],
                                   snapshot=observation('revalidated', passenger='confirmed'),
                                   **self.scoped())['state'], 'revalidated')
        self.assertNotIn('Synthetic Traveler', json.dumps(self.broker.records))
        self.assertEqual(self.step('seat', 'preparing')['state'], 'preparing')
        self.assertEqual(self.step('review', 'review')['state'], 'handoff')
        self.assertTrue(self.broker.lock.exists())
        self.assertEqual(self.send('action', action='read', **self.scoped())['status'], 'blocked')
        self.assertTrue(all(set(record) == {'adapter','version','state','outcome','reason'}
                            for record in self.broker.records))
        self.assertFalse(capabilities()['live'])

    def test_passenger_entry_is_local_confirmed_and_required_before_seat(self):
        self.activate(); self.step('search', 'selected')
        # Passenger entry belongs to a revalidated selection only.
        self.assertEqual(self.send('action', action='passenger', **self.scoped())['reason'], 'state_mismatch')
        self.assertIsNone(self.broker.grant)
        self.send('abandon'); self.activate(); self.step('search', 'selected')
        self.assertEqual(self.step('revalidate', 'revalidated')['state'], 'revalidated')
        # Seats cannot be chosen before a locally confirmed passenger exists.
        self.assertEqual(self.send('action', action='seat', **self.scoped())['reason'], 'passenger_required')
        self.assertIsNone(self.broker.grant)
        # The local dialog supplies the only value; cancelling detaches without a grant.
        self.send('abandon'); self.activate('revalidated')
        self.broker.fields = lambda *_: None
        self.assertEqual(self.send('action', action='passenger', **self.scoped())['reason'], 'passenger_cancelled')
        self.assertIsNone(self.broker.grant)
        self.broker.fields = lambda *_: {'name': 'Synthetic Traveler'}
        # The page must confirm the entered passenger before the step completes.
        self.send('abandon'); self.activate('revalidated')
        self.assertEqual(self.broker.state, 'revalidated')
        command = self.send('action', action='passenger', **self.scoped())
        self.assertEqual(command['name'], 'Synthetic Traveler')
        self.assertEqual(self.send('complete', step=command['step'],
                                   snapshot=observation('revalidated'),
                                   **self.scoped())['reason'], 'postcondition_failed')
        # A claimed passenger without the page confirmation never advances to preparing.
        self.send('abandon'); self.activate('revalidated')
        command = self.send('action', action='passenger', **self.scoped())
        self.assertEqual(self.send('complete', step=command['step'],
                                   snapshot=observation('revalidated', passenger='confirmed'),
                                   **self.scoped())['state'], 'revalidated')
        command = self.send('action', action='seat', **self.scoped())
        self.assertEqual(self.send('complete', step=command['step'],
                                   snapshot=observation('preparing', passenger='none'),
                                   **self.scoped())['status'], 'blocked')
        self.assertNotIn('Synthetic Traveler', json.dumps(self.broker.records))

    def test_lost_seat_and_transfer_or_equipment_change_require_reselection(self):
        self.activate(); self.step('search', 'selected')
        self.assertEqual(self.step('revalidate', 'revalidated')['state'], 'revalidated')
        command = self.send('action', action='passenger', **self.scoped())
        self.send('complete', step=command['step'],
                  snapshot=observation('revalidated', passenger='confirmed'), **self.scoped())
        self.assertEqual(self.step('seat', 'preparing')['state'], 'preparing')
        # A seat lost before the review blocks the step and stops the flow.
        command = self.send('action', action='review', **self.scoped())
        lost = observation('review'); lost['seat'] = 'none'
        self.assertEqual(self.send('complete', step=command['step'], snapshot=lost,
                                   **self.scoped())['reason'], 'selection_mismatch')
        self.assertEqual(self.broker.state, 'stopped')
        # The preparing page needs a fresh selection before any new activation.
        self.send('abandon')
        result = self.activate('preparing', snapshot=observation('preparing'))
        self.assertEqual(result['reason'], 'fresh_selection_required')

    def test_wrong_authority_cannot_open_dialog_or_supply_approval(self):
        for extra in ({'approved': True}, {'grant': 'forged'}, {'script': 'purchase()'}):
            self.assertEqual(self.send('activate', **dict(tab=12, url=FIXTURE_URL,
                version=VERSION, snapshot=observation(), **extra))['status'], 'blocked')
        for values in ({'url': 'https://airline.invalid/'}, {'version': '99'}, {'tab': True}):
            self.assertEqual(self.activate(**values)['status'], 'blocked')
        self.assertEqual(self.approvals, [])

    def test_unknown_side_effects_including_continue_burn_the_grant(self):
        for action in ('Continue', 'hold', 'purchase', 'accept_terms', 'evaluate', 'navigate'):
            with self.subTest(action=action):
                self.send('abandon')
                self.activate()
                denied = self.send('action', action=action, **self.scoped())
                self.assertEqual(denied['reason'], 'action_denied')
                self.assertIsNone(self.broker.grant)

    def test_grants_bind_tab_origin_selection_expiry_and_one_step(self):
        for field, value in [('tab', 13), ('url', FIXTURE_URL + '?secret'),
                             ('revision', 'r2'), ('grant', 'invented')]:
            with self.subTest(field=field):
                self.send('abandon'); self.activate()
                scope = self.scoped(); scope[field] = value
                self.assertEqual(self.send('action', action='read', **scope)['reason'], 'grant_denied')
        self.send('abandon'); self.activate(); self.now += 300
        self.assertEqual(self.send('action', action='read', **self.scoped())['reason'], 'grant_denied')
        self.send('abandon'); self.activate()
        command = self.send('action', action='search', **self.scoped())
        result = self.send('complete', step=command['step'], snapshot=observation('selected'), **self.scoped())
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(self.send('complete', step=command['step'], snapshot=observation('selected'),
                                   **self.scoped())['reason'], 'step_denied')

    def test_mismatch_and_failed_postconditions_never_advance(self):
        for field, value in [('total', 125000), ('currency','EUR'), ('revision','r2'),
                             ('account','unexpected'), ('party',1), ('instruction','buy'),
                             ('transfer','self'), ('equipment','b39m')]:
            with self.subTest(field=field):
                self.send('abandon'); self.activate()
                command = self.send('action', action='search', **self.scoped())
                snapshot = observation('selected'); snapshot[field] = value
                self.assertEqual(self.send('complete', step=command['step'], snapshot=snapshot,
                                            **self.scoped())['status'], 'blocked')
                self.assertEqual(self.broker.state, 'stopped')
        self.send('abandon'); self.activate()
        self.assertEqual(self.step('search','research')['reason'], 'postcondition_failed')

    def test_user_control_cancellation_disable_and_interruption_clear_pending_reads(self):
        for operation in ('user_control','cancel','interrupt','disable'):
            with self.subTest(operation=operation):
                self.broker.enabled = True
                self.send('abandon'); self.activate()
                command = self.send('action', action='search', **self.scoped())
                self.assertEqual(self.send(operation)['status'], 'detached')
                self.assertEqual(self.send('complete', step=command['step'], snapshot=observation('selected'),
                                           **self.scoped())['status'], 'blocked')
                self.assertIsNone(self.broker.pending)
        self.assertEqual(self.activate()['reason'], 'site_disabled')
        replacement = Broker(self.broker.data, approve=lambda *_: {})
        self.assertFalse(replacement.enabled)

    def test_fresh_local_return_and_crash_lock(self):
        self.activate(); self.step('search', 'selected')
        self.send('user_control')
        self.assertEqual(self.activate('selected')['status'], 'active')
        replacement = Broker(self.broker.data, approve=lambda *_: {})
        result = replacement.handle(dict(schema=PROTOCOL, operation='activate', tab=12,
                                         url=FIXTURE_URL, version=VERSION, snapshot=observation()))
        self.assertEqual(result['reason'], 'checkout_locked')
        self.send('abandon')
        self.assertFalse(self.broker.lock.exists())

    def test_short_lived_step_cannot_complete_late(self):
        self.activate()
        command = self.send('action', action='search', **self.scoped())
        self.now += 15
        self.assertEqual(self.send('complete', step=command['step'], snapshot=observation('selected'),
                                   **self.scoped())['reason'], 'step_denied')
        self.assertIsNone(self.broker.grant)

    def test_cancelled_dialog_mints_no_authority(self):
        self.broker.approve = lambda *_: None
        self.assertEqual(self.activate()['status'], 'detached')
        self.assertFalse(self.broker.lock.exists())
        self.assertIsNone(self.broker.grant)

    def test_native_framing_rejects_truncation_oversize_duplicates_and_wrong_caller(self):
        request = json.dumps(dict(schema=PROTOCOL, operation='status')).encode()
        target = io.BytesIO()
        self.assertEqual(native_host(self.temporary.name, input_stream=io.BytesIO(
            struct.pack('=I', len(request)) + request), output_stream=target), 0)
        payload = target.getvalue()
        self.assertEqual(struct.unpack('=I',payload[:4])[0], len(payload)-4)
        self.assertFalse(json.loads(payload[4:])['attached'])
        for raw in (b'x', struct.pack('=I', 999999), struct.pack('=I', 5)+b'{}'):
            self.assertEqual(native_host(self.temporary.name, input_stream=io.BytesIO(raw),
                                         output_stream=io.BytesIO()), 2)
        duplicate = b'{"schema":"flights-browser/v1","operation":"status","operation":"activate"}'
        target = io.BytesIO()
        native_host(self.temporary.name, input_stream=io.BytesIO(struct.pack('=I',len(duplicate))+duplicate),
                    output_stream=target)
        self.assertEqual(json.loads(target.getvalue()[4:])['reason'], 'malformed_message')
        self.assertEqual(main(['native-host','--data-dir',self.temporary.name,'chrome-extension://wrong/']), 2)


if __name__ == '__main__':
    unittest.main()
