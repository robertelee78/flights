"""Synthetic private profiles and isolated native controls; no operator storage."""
import contextlib
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from flights import travelers
from flights.storage import Storage
from test_storage import IsolatedProtection


def request():
    return dict(schema='flights/v1', operation='travelers', request_id='synthetic-input',
                run_id='synthetic-trip', revision=1,
                payload=dict(dates=['2030-04-14', '2030-04-15'], children=1))


def choice(action='use_once', profile=-1, name='Synthetic child', birth='2020-04-15'):
    return dict(action=action, profile=profile, name=name, birth=birth)


class TravelerTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(prefix='flights-traveler-test-'))
        self.store = self.enterContext(Storage(Path(directory).resolve() / 'private', protection=IsolatedProtection()))
        self.native = self.enterContext(patch.object(travelers, 'dialog'))
        self.enterContext(patch.object(travelers, '_native', side_effect=lambda: contextlib.nullcontext(Path('/synthetic-unused'))))
        self.storage = self.enterContext(patch.object(travelers, 'Storage', side_effect=lambda: contextlib.nullcontext(self.store)))
        self.enterContext(patch.object(travelers.manager, 'mutation_lock', side_effect=contextlib.nullcontext))

    def run_request(self, payload=None, *, current=lambda: True):
        value = request()
        if payload is not None:
            value['payload'] = payload
        return travelers.execute(value, current)

    def profiles(self):
        return list(self.store.connection.execute('SELECT id,fields FROM private.profiles ORDER BY id'))

    def test_saved_selection_is_private_explicit_and_crosses_birthday(self):
        self.store.put_profile('synthetic-private-reference', dict(name='Synthetic child', birth='2020-04-15'))
        self.store.put_profile('flights.preferences', dict(status='active', revision='synthetic-policy'))
        before = self.profiles()
        self.native.return_value = choice(profile=0)
        result = self.run_request()
        self.assertEqual(result, dict(state='observed', reason='traveler-ages',
                                      children=[{'2030-04-14': 9, '2030-04-15': 10}]))
        self.assertEqual(self.profiles(), before)
        self.native.assert_called_once()
        for private_value in ('Synthetic child', '2020-04-15', 'synthetic-private-reference'):
            self.assertNotIn(private_value, json.dumps(result))
        self.assertEqual(self.store.export()['records'], 0)

    def test_use_once_does_not_create_or_correct_saved_fields(self):
        self.native.return_value = choice()
        self.assertEqual(self.run_request()['state'], 'observed')
        self.assertEqual(self.profiles(), [])
        self.store.put_profile('synthetic-saved', dict(name='Synthetic old label', birth='2020-04-15'))
        self.native.return_value = choice(profile=0, name='Synthetic corrected', birth='2021-04-15')
        self.assertEqual(self.run_request()['children'][0]['2030-04-14'], 8)
        self.assertEqual(self.store.get_profile('synthetic-saved'), dict(name='Synthetic old label', birth='2020-04-15'))

    def test_save_creates_and_explicitly_corrects_compatible_fields(self):
        self.native.return_value = choice(action='save')
        result = self.run_request()
        self.assertEqual(set(result), {'state', 'reason', 'children'})
        self.assertEqual(len(self.profiles()), 1)
        saved_id = self.profiles()[0][0]
        self.assertEqual(self.store.get_profile(saved_id), dict(name='Synthetic child', birth='2020-04-15'))
        self.store.forget_profile(saved_id)
        self.store.put_profile('synthetic-old-format', dict(name='Synthetic prior', birth_date='2020-04-15',
                                                          local_note='Synthetic retained field'))
        self.native.return_value = choice('save', 0, name='Synthetic corrected', birth='2021-04-15')
        self.assertEqual(self.run_request()['children'][0]['2030-04-15'], 9)
        self.assertEqual(self.store.get_profile('synthetic-old-format'),
                         dict(name='Synthetic corrected', birth='2021-04-15', birth_date='2021-04-15',
                              local_note='Synthetic retained field'))

    def test_missing_or_ambiguous_existing_birth_requires_local_correction(self):
        self.store.put_profile('synthetic-saved', dict(name='Synthetic child', birth='2020-04-15', birth_date='2021-04-15'))
        def correct_locally(_child, _children, _dates, profiles, **_options):
            self.assertEqual(profiles[0]['birth'], '')
            return choice(profile=0, birth='2021-04-15')
        self.native.side_effect = correct_locally
        self.assertEqual(self.run_request()['state'], 'observed')
        self.store.put_profile('synthetic-saved', dict(name='Synthetic child'))
        self.assertEqual(self.run_request()['state'], 'observed')

    def test_cancel_rolls_back_all_pending_save_and_forget_choices(self):
        self.store.put_profile('synthetic-saved', dict(name='Synthetic child', birth='2020-04-15'))
        before = self.profiles()
        sequences = [[choice('save', 0), None],
                     [dict(action='forget', profile=0), choice('save'), None]]
        for answers in sequences:
            with self.subTest(answers=len(answers)):
                self.native.side_effect = answers
                result = self.run_request(dict(dates=['2030-04-14'], children=2))
                self.assertEqual(result, dict(state='blocked', reason='cancelled', children=[]))
                self.assertEqual(self.profiles(), before)

    def test_forget_is_explicit_and_requires_new_details_before_pricing(self):
        self.store.put_profile('synthetic-saved', dict(name='Synthetic child', birth='2020-04-15'))
        self.native.side_effect = [dict(action='forget', profile=0), choice()]
        self.assertEqual(self.run_request()['state'], 'observed')
        self.assertEqual(self.profiles(), [])
        self.assertEqual(self.native.call_args.args[3], [])
        self.assertTrue(self.native.call_args.kwargs['pending'])

    def test_saved_identity_cannot_fill_two_children(self):
        self.store.put_profile('synthetic-saved', dict(name='Synthetic child', birth='2020-04-15'))
        self.native.side_effect = [choice(profile=0), choice(profile=0)]
        result = self.run_request(dict(dates=['2030-04-14'], children=2))
        self.assertEqual(result, dict(state='blocked', reason='traveler-dialog-invalid', children=[]))
        self.assertEqual(self.native.call_args.args[3], [])

    def test_session_expiry_and_invalid_later_child_leave_no_partial_save(self):
        self.native.side_effect = [choice('save'), choice(birth='not-a-date')]
        result = self.run_request(dict(dates=['2030-04-14'], children=2))
        self.assertEqual(result['reason'], 'traveler-details-invalid')
        self.assertEqual(self.profiles(), [])
        self.native.side_effect = None
        self.native.return_value = choice('save')
        calls = iter([True, True, False])
        result = self.run_request(current=lambda: next(calls))
        self.assertEqual(result, dict(state='blocked', reason='qualified-session-required', children=[]))
        self.assertEqual(self.profiles(), [])

    def test_storage_write_failure_is_atomic_and_payload_free(self):
        self.store.connection.execute("CREATE TEMP TRIGGER synthetic_failure BEFORE INSERT ON private.profiles "
                                      "WHEN json_extract(NEW.fields, '$.name') = 'Synthetic failure' "
                                      "BEGIN SELECT RAISE(ABORT, 'synthetic local-only detail'); END")
        self.native.side_effect = [choice('save'), choice('save', name='Synthetic failure')]
        result = self.run_request(dict(dates=['2030-04-14'], children=2))
        self.assertEqual(result, dict(state='blocked', reason='traveler-storage-unavailable', children=[]))
        self.assertEqual(self.profiles(), [])

    def test_leap_birth_and_crossed_adult_boundary_keep_each_requested_age(self):
        self.native.return_value = choice(birth='2020-02-29')
        result = self.run_request(dict(dates=['2027-02-28', '2027-03-01'], children=1))
        self.assertEqual(result['children'], [{'2027-02-28': 6, '2027-03-01': 7}])
        self.native.return_value = choice(birth='2012-04-15')
        self.assertEqual(self.run_request()['children'], [{'2030-04-14': 17, '2030-04-15': 18}])
        self.native.return_value = choice(birth='2010-04-15')
        self.assertEqual(self.run_request()['reason'], 'traveler-details-invalid')
        self.native.return_value = choice(birth=(dt.date.today() + dt.timedelta(days=1)).isoformat())
        self.assertEqual(self.run_request()['reason'], 'traveler-details-invalid')

    def test_invalid_or_private_model_payload_never_opens_storage_or_native(self):
        payloads = [dict(dates=['20300414'], children=1), dict(dates=['2030-04-14'] * 2, children=1),
                    dict(dates=[], children=1), dict(dates=['2030-04-14'], children=True),
                    dict(dates=['2030-04-14'], children=21), dict(dates=['2030-04-14'], children=-1),
                    dict(dates=['2030-04-14'], children=1, birth='2020-04-15'),
                    dict(dates=['2030-04-14'], children=1, profile='synthetic-private-reference'),
                    dict(dates=['2030-04-14'], children=1, approved=True)]
        for payload in payloads:
            with self.subTest(payload=list(payload)):
                self.assertEqual(self.run_request(payload), dict(state='blocked', reason='invalid-traveler-request', children=[]))
        self.storage.assert_not_called()
        self.native.assert_not_called()

    def test_adults_need_no_birthdate_and_unqualified_session_cannot_read(self):
        self.assertEqual(self.run_request(dict(dates=['2030-04-14'], children=0)),
                         dict(state='observed', reason='adult-dob-not-required', children=[]))
        self.assertEqual(self.run_request(current=lambda: False)['reason'], 'qualified-session-required')
        self.storage.assert_not_called()
        self.native.assert_not_called()

    def test_malformed_private_state_and_native_reply_fail_without_disclosure(self):
        self.native.return_value = dict(choice(), session='synthetic-not-allowed')
        self.assertEqual(self.run_request()['reason'], 'traveler-dialog-invalid')
        self.assertEqual(self.profiles(), [])
        self.store.connection.execute('INSERT INTO private.profiles VALUES (?,?)', ('synthetic-broken', 'not json'))
        self.assertEqual(self.run_request(), dict(state='blocked', reason='traveler-storage-invalid', children=[]))


@unittest.skipUnless(sys.platform == 'darwin' and Path('/usr/bin/xcrun').exists(), 'macOS AppKit controls only')
class TravelerNativeTests(unittest.TestCase):
    def test_real_native_choice_entry_correction_forget_and_cancellation(self):
        source = Path(__file__).resolve().parents[1] / 'native'
        # Only this synthetic window is touched. Production has no simulated-click switch.
        harness = r'''
import AppKit
@main struct SyntheticTravelerWalk {
    static func main() {
        NSApplication.shared.setActivationPolicy(.accessory)
        let request = TravelerRequest(child: 1, children: 1,
            dates: ["2030-04-14", "2030-04-15"],
            profiles: [TravelerProfile(name: "Synthetic child", birth: "2020-04-15")], pending: false)
        let invalid = TravelerDialog(request: request)
        precondition(!invalid.alert.buttons[1].isEnabled && !invalid.alert.buttons[2].isEnabled)
        invalid.birth.stringValue = "2031-01-01"
        invalid.controlTextDidChange(Notification(name: NSTextField.textDidChangeNotification))
        precondition(!invalid.alert.buttons[1].isEnabled)
        for button in 0...3 {
            let dialog = TravelerDialog(request: request)
            dialog.picker.selectItem(at: 1)
            dialog.chooseProfile()
            precondition(dialog.birth.stringValue == "2020-04-15")
            precondition(dialog.alert.buttons[0].keyEquivalent == "\r")
            precondition(dialog.alert.buttons.dropFirst().allSatisfy { $0.keyEquivalent.isEmpty })
            if button == 2 { dialog.birth.stringValue = "2021-04-15" }
            if button == 3 { dialog.birth.stringValue = "" }
            dialog.controlTextDidChange(Notification(name: NSTextField.textDidChangeNotification))
            DispatchQueue.main.async {
                precondition(dialog.alert.window.isVisible)
                dialog.alert.buttons[button].performClick(nil)
            }
            let answer = dialog.present()
            if button == 0 { precondition(answer == nil) }
            if button == 1 { precondition(answer?.action == "use_once" && answer?.profile == 0 && answer?.birth == "2020-04-15") }
            if button == 2 { precondition(answer?.action == "save" && answer?.birth == "2021-04-15") }
            if button == 3 { precondition(answer?.action == "forget" && answer?.name == nil && answer?.birth == nil) }
        }
        let entry = TravelerDialog(request: request)
        entry.name.stringValue = "Synthetic new child"
        entry.birth.stringValue = "2020-02-29"
        entry.controlTextDidChange(Notification(name: NSTextField.textDidChangeNotification))
        DispatchQueue.main.async {
            precondition(entry.alert.window.isVisible)
            entry.alert.buttons[1].performClick(nil)
        }
        let answer = entry.present()
        precondition(answer?.action == "use_once" && answer?.profile == -1 && answer?.birth == "2020-02-29")
        print("Native traveler controls: observed synthetic consent paths")
    }
}
'''
        with tempfile.TemporaryDirectory(prefix='flights-traveler-native-test-') as directory:
            base = Path(directory)
            walk = base / 'SyntheticWalk.swift'
            walk.write_text(harness)
            exe = base / 'synthetic-walk'
            compile_walk = subprocess.run(['/usr/bin/xcrun', 'swiftc', '-parse-as-library',
                                           source / 'TravelerDialog.swift', walk, '-o', exe], capture_output=True, timeout=90)
            self.assertEqual(compile_walk.returncode, 0, compile_walk.stderr.decode())
            result = subprocess.run([exe], capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stdout.strip(), b'Native traveler controls: observed synthetic consent paths')
            production = base / 'travelers'
            compile_main = subprocess.run(['/usr/bin/xcrun', 'swiftc', '-parse-as-library',
                                           source / 'TravelerDialog.swift', source / 'TravelerMain.swift', '-o', production],
                                          capture_output=True, timeout=90)
            self.assertEqual(compile_main.returncode, 0, compile_main.stderr.decode())
            malformed = subprocess.run([production], input=b'{}', capture_output=True, timeout=10)
            self.assertEqual(malformed.returncode, 2)
            self.assertEqual(malformed.stdout, b'')
