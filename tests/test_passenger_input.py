import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from flights.passenger_input import collect, PassengerError


SCOPE = {'site': 'delta', 'itinerary': 'fixture-choice', 'revision': 'fixture-revision',
         'party': 2, 'total_minor': 123456, 'currency': 'USD', 'missing': 'Seat fees unknown'}
VALUES = [{'first_name': 'Fixture', 'last_name': 'Sample', 'birth': '2000-01-01'},
          {'first_name': 'Example', 'last_name': 'Sample', 'birth': '2004-02-29'}]


class LocalProcess:
    def __init__(self, output=b'', returncode=0, pending=False):
        self.output = output
        self.returncode = None if pending else returncode
        self.pending = pending
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO()
        self.killed = False
        self.packets = []

    def communicate(self, input=None, timeout=None):
        self.packets.append(input)
        if self.pending:
            raise subprocess.TimeoutExpired('private passenger', timeout)
        return self.output, None

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self):
        return self.returncode


def packet(fields=None, **changes):
    fields = ['first_name', 'last_name', 'birth'] if fields is None else fields
    answer = {'selection': copy.deepcopy(SCOPE), 'fields': fields,
              'passengers': [{key: value[key] for key in fields} for value in VALUES], 'confirmed': True}
    answer.update(changes)
    return answer


class PassengerInput(unittest.TestCase):
    def run_collect(self, answer=None, *, fields=None, scope=None, current=lambda: True,
                    process=None):
        fields = ['first_name', 'last_name', 'birth'] if fields is None else fields
        process = process or LocalProcess(json.dumps(packet() if answer is None else answer).encode())
        with patch('flights.passenger_input.subprocess.run') as compiler, \
                patch('flights.passenger_input.subprocess.Popen', return_value=process) as launch:
            result = collect(copy.deepcopy(SCOPE) if scope is None else scope, fields, current)
        return result, process, compiler, launch

    def test_only_requested_fields_released_in_party_and_field_order(self):
        fields = ['birth', 'first_name']
        result, process, compiler, launch = self.run_collect(packet(fields), fields=fields)
        self.assertEqual(result, [{'birth': row['birth'], 'first_name': row['first_name']} for row in VALUES])
        self.assertEqual(list(result[0]), fields)
        self.assertEqual(json.loads(process.packets[0]), {'selection': SCOPE, 'fields': fields})
        self.assertEqual(len(launch.call_args.args[0]), 1)
        self.assertEqual(launch.call_args.kwargs['stdin'], subprocess.PIPE)
        self.assertEqual(launch.call_args.kwargs['stdout'], subprocess.PIPE)
        self.assertEqual(launch.call_args.kwargs['stderr'], subprocess.DEVNULL)
        self.assertNotIn('env', launch.call_args.kwargs)
        self.assertTrue(compiler.called)

    def test_cancel_releases_nothing(self):
        self.assertIsNone(self.run_collect(process=LocalProcess(returncode=1))[0])
        with self.assertRaises(PassengerError):
            self.run_collect(process=LocalProcess(b'private payload', returncode=1))

    def test_invalid_selection_and_fields_never_launch(self):
        bad_scopes = [dict(SCOPE, site='other'), dict(SCOPE, party=True), dict(SCOPE, party=0),
                      dict(SCOPE, total_minor=True), dict(SCOPE, currency='EUR'),
                      dict(SCOPE, revision='new\nrevision'), dict(SCOPE, missing='x' * 121),
                      dict(SCOPE, account='forbidden'), {}]
        with patch('flights.passenger_input.subprocess.run') as compiler:
            for scope in bad_scopes:
                with self.subTest(scope=scope), self.assertRaises(PassengerError):
                    collect(scope, ['first_name'], lambda: True)
            for fields in ([], ['email'], ['first_name', 'first_name'], [1], 'birth'):
                with self.subTest(fields=fields), self.assertRaises(PassengerError):
                    collect(SCOPE, fields, lambda: True)
            compiler.assert_not_called()

    def test_refuses_initial_revocation_and_callback_failure(self):
        for current in (lambda: False, lambda: 1, Mock(side_effect=RuntimeError('private payload'))):
            with patch('flights.passenger_input.subprocess.run') as compiler:
                with self.assertRaises(PassengerError) as caught:
                    collect(SCOPE, ['first_name'], current)
                self.assertNotIn('private payload', str(caught.exception))
                compiler.assert_not_called()

    def test_revocation_closes_open_native_entry(self):
        process = LocalProcess(pending=True)
        # Before compile, after compile, initial entry, then revoked while modal is open.
        current = Mock(side_effect=[True, True, True, False])
        with self.assertRaises(PassengerError):
            self.run_collect(current=current, process=process)
        self.assertTrue(process.killed)
        self.assertTrue(process.stdout.closed)
        self.assertTrue(process.stdin.closed)

    def test_revocation_at_release_discards_confirmed_values(self):
        with self.assertRaises(PassengerError):
            self.run_collect(current=Mock(side_effect=[True, True, True, True, False]))

    def test_altered_selection_or_response_never_released(self):
        cases = [packet(selection=dict(SCOPE, revision='substituted')),
                 packet(selection=dict(SCOPE, party=True)), packet(fields=['first_name']),
                 packet(confirmed=False), packet(confirmed=1), packet(account='forbidden'),
                 packet(passengers=VALUES[:1]), packet(passengers=[dict(VALUES[0], email='forbidden'), VALUES[1]])]
        for answer in cases:
            with self.subTest(case=list(answer)), self.assertRaises(PassengerError):
                self.run_collect(answer)

    def test_invalid_values_are_sanitized(self):
        for field, value in [('first_name', ''), ('last_name', ' private payload '),
                             ('first_name', 'private\npayload'), ('birth', '2001-02-29'),
                             ('birth', '20000101'), ('birth', '9999-01-01'), ('birth', None)]:
            answer = packet()
            answer['passengers'][0][field] = value
            with self.subTest(field=field), self.assertRaises(PassengerError) as caught:
                self.run_collect(answer)
            self.assertNotIn('private payload', str(caught.exception))

    def test_malformed_duplicate_and_failed_native_outputs_are_sanitized(self):
        for output, code in [(b'private payload', 0), (b'{"confirmed":true,"confirmed":true}', 0),
                             (b'private payload', 2)]:
            with self.assertRaises(PassengerError) as caught:
                self.run_collect(process=LocalProcess(output, code))
            self.assertNotIn('private payload', str(caught.exception))
        with patch('flights.passenger_input.subprocess.run', side_effect=OSError('private payload')):
            with self.assertRaises(PassengerError) as caught:
                collect(SCOPE, ['first_name'], lambda: True)
            self.assertNotIn('private payload', str(caught.exception))


WALK = r'''
import AppKit

@main
struct PassengerWalk {
    static func main() {
        NSApplication.shared.setActivationPolicy(.accessory)
        let scope = PassengerSelection(site: "virgin-atlantic", itinerary: "fixture-choice",
            revision: "fixture-revision", party: 2, total_minor: 123456, currency: "USD", missing: "Seat fees unknown")
        precondition(passengerValue("2004-02-29", field: "birth"))
        precondition(!passengerValue("2001-02-29", field: "birth"))
        precondition(!passengerValue("9999-01-01", field: "birth"))
        precondition(!passengerValue("0000-01-01", field: "birth"))
        for fields in [["first_name"], ["birth", "last_name", "first_name"]] {
            for choice in [0, 1] {
                let dialog = PassengerDialog(selection: scope, fields: fields)
                precondition(dialog.inputs.count == 2 && dialog.inputs.allSatisfy { $0.count == fields.count })
                precondition(dialog.alert.buttons[0].keyEquivalent == "\r")
                precondition(dialog.alert.buttons[1].keyEquivalent.isEmpty)
                precondition(!dialog.alert.buttons[1].isEnabled)
                let content = dialog.alert.accessoryView as! NSStackView
                let labels = (content.arrangedSubviews[0] as! NSStackView).arrangedSubviews
                    .compactMap { $0 as? NSTextField }.map { $0.stringValue }
                for line in scope.lines { precondition(labels.contains(line)) }
                for row in dialog.inputs {
                    for (index, input) in row.enumerated() {
                        input.stringValue = fields[index] == "birth" ? "2000-01-01" : "Fixture"
                    }
                }
                dialog.controlTextDidChange(Notification(name: NSControl.textDidChangeNotification))
                precondition(dialog.alert.buttons[1].isEnabled)
                DispatchQueue.main.async {
                    precondition(dialog.alert.window.isVisible)
                    dialog.alert.buttons[choice].performClick(nil)
                }
                let values = try! dialog.present()
                if choice == 0 { precondition(values == nil) }
                else {
                    precondition(values?.count == 2)
                    precondition(values!.allSatisfy { Set($0.keys) == Set(fields) })
                }
                precondition(dialog.inputs.flatMap { $0 }.allSatisfy { $0.stringValue.isEmpty })
            }
        }
        // A valid entry altered after validation is rechecked at confirmation.
        let altered = PassengerDialog(selection: scope, fields: ["birth"])
        for row in altered.inputs { row[0].stringValue = "2000-01-01" }
        altered.controlTextDidChange(Notification(name: NSControl.textDidChangeNotification))
        precondition(altered.alert.buttons[1].isEnabled)
        altered.inputs[0][0].stringValue = "2001-02-29"
        DispatchQueue.main.async { altered.alert.buttons[1].performClick(nil) }
        do {
            _ = try altered.present()
            preconditionFailure("Altered entry must fail")
        } catch PassengerDialogError.invalidInput {
            // Failure is distinct from the cancellation result.
        } catch {
            preconditionFailure("Unexpected private entry failure")
        }
        let invalid = PassengerDialog(selection: scope, fields: ["email"])
        precondition(invalid.inputs.isEmpty && !invalid.alert.buttons[1].isEnabled)
        print("AppKit passenger entry: requested fields, scope, confirmation, cancellation and altered input verified")
    }
}
'''


@unittest.skipUnless(sys.platform == 'darwin', 'actual AppKit requires macOS graphical login')
class NativePassengerInput(unittest.TestCase):
    def test_real_compile_packet_refusal_and_appkit_walk(self):
        source = Path(__file__).resolve().parents[1] / 'native'
        with tempfile.TemporaryDirectory(prefix='flights-passenger-test-') as temporary:
            directory = Path(temporary)
            binary = directory / 'passenger'
            subprocess.run(['/usr/bin/xcrun', 'swiftc', source / 'PassengerDialog.swift',
                            source / 'PassengerMain.swift', '-o', binary],
                           capture_output=True, check=True, timeout=30)
            for request in ({'selection': SCOPE, 'fields': ['email']},
                            {'selection': dict(SCOPE, party=False), 'fields': ['birth']},
                            {'selection': dict(SCOPE, account='forbidden'), 'fields': ['birth']}):
                result = subprocess.run([binary], input=json.dumps(request).encode(),
                                        capture_output=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b'', b''))
            # The production entry refuses files even if they contain valid JSON.
            request_file = directory / 'synthetic.json'
            request_file.write_text(json.dumps({'selection': SCOPE, 'fields': ['birth']}))
            with request_file.open('rb') as stream:
                result = subprocess.run([binary], stdin=stream, capture_output=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout), (2, b''))
            walk = directory / 'PassengerWalk.swift'
            walk.write_text(WALK)
            executable = directory / 'walk'
            subprocess.run(['/usr/bin/xcrun', 'swiftc', source / 'PassengerDialog.swift', walk,
                            '-o', executable], capture_output=True, check=True, timeout=30)
            result = subprocess.run([executable], capture_output=True, check=True, timeout=15)
            self.assertIn(b'cancellation and altered input verified', result.stdout)


if __name__ == '__main__':
    unittest.main()
