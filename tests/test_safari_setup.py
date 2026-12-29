"""Synthetic app bundles and subprocess responses only; no Safari or signing access."""
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from flights import lifecycle, manager, safari_setup as safari, update


class SafariSetup(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='flights-safari-unit-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / 'checkout'
        (self.root / '.git').mkdir(parents=True)
        self.app = self.base / 'Applications/Flights.app'
        self.app.parent.mkdir()
        self.team = 'TESTTEAM01'
        self.team_hash = hashlib.sha256(self.team.encode()).hexdigest()
        self.source = ('0.1.0-dev.2', 'a' * 40 + ':' + 'b' * 64)
        self.start(patch.object(Path, 'home', return_value=self.base))
        self.source_patch = patch.object(safari, '_source', return_value=self.source)
        self.source_mock = self.start(self.source_patch)
        self.signature_patch = patch.object(safari, '_signature', return_value=self.team_hash)
        self.signature = self.start(self.signature_patch)
        self.idle_patch = patch.object(safari, '_idle')
        self.idle = self.start(self.idle_patch)
        self.start(patch.object(safari.sys, 'platform', 'darwin'))
        self.start(patch.dict(os.environ, {'FLIGHTS_DEVELOPMENT_TEAM': self.team}))
        self.command = self.start(patch.object(safari, '_command', side_effect=self.command_result))
        self.start(patch.object(manager, 'state_dir', return_value=self.base / 'state'))

    def start(self, mock):
        value = mock.start()
        self.addCleanup(mock.stop)
        return value

    def bundle(self, app, version=None, build=None):
        version, build = version or self.source_mock.return_value[0], build or self.source_mock.return_value[1]
        for bundle, identifier, executable in ((app, safari.APP_ID, 'Flights'),
                (app / 'Contents/PlugIns/Flights Extension.appex', safari.EXTENSION_ID, 'Flights Extension')):
            contents = bundle / 'Contents'
            (contents / 'MacOS').mkdir(parents=True)
            binary = contents / 'MacOS' / executable
            binary.write_text('synthetic ' + build)
            binary.chmod(0o755)
            (contents / 'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier=identifier,
                CFBundleExecutable=executable, FlightsVersion=version, FlightsBuild=build,
                FlightsAppGroup=self.team + '.' + safari.APP_ID)))
        return app

    def command_result(self, args, timeout=30):
        if Path(args[0]).name == 'build.sh':
            self.bundle(Path(args[1]) / safari.PRODUCT)
            return subprocess.CompletedProcess(args, 0, 'signing output must not escape', '')
        if '--extension-status' in args:
            return subprocess.CompletedProcess(args, 0, 'enabled\n', '')
        if '--bridge-check' in args:
            return subprocess.CompletedProcess(args, 0, 'connected\n', '')
        if '--revoke-all' in args:
            return subprocess.CompletedProcess(args, 0, 'revoked\n', '')
        if '--site-status' in args:
            return subprocess.CompletedProcess(args, 0, 'enrolled\n', '')
        if '--open-search' in args:
            return subprocess.CompletedProcess(args, 0, 'opened\n', '')
        raise AssertionError(args)

    def install(self):
        return safari.setup(self.root, None)

    def test_cancelled_setup_never_builds_or_enrolls(self):
        info = {'integrations': {}}
        with patch.object(manager, 'ROOT', self.root), patch.object(manager, 'load_receipt', return_value=info), \
                patch.object(manager, 'mutation_lock', contextlib.nullcontext), \
                patch.object(lifecycle, '_inspection', return_value=({}, [])), \
                patch.object(lifecycle, '_confirm', return_value=False), \
                patch.object(lifecycle.sys, 'version_info', (3, 12)), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, lifecycle._setup('safari'))
        self.command.assert_not_called()
        self.assertFalse(self.app.exists())
        self.assertEqual({}, info['integrations'])

    def test_confirmed_setup_enrolls_only_safari(self):
        retained = {'schema': 'synthetic host receipt'}
        info = {'integrations': {'host': retained}}
        with patch.object(manager, 'ROOT', self.root), \
                patch.object(manager, 'load_receipt', return_value=info), \
                patch.object(manager, 'write_receipt') as save, \
                patch.object(manager, 'mutation_lock', contextlib.nullcontext), \
                patch.object(lifecycle, '_inspection', return_value=({}, [])), \
                patch.object(lifecycle, '_confirm', return_value=True), \
                patch.object(lifecycle.sys, 'version_info', (3, 12)), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(0, lifecycle._setup('safari'))
        self.assertEqual({'host', 'safari'}, set(info['integrations']))
        self.assertIs(retained, info['integrations']['host'])
        self.assertEqual(self.app, safari.app_path(self.root, info['integrations']['safari']))
        save.assert_called_once_with(self.root, info)
        self.assertNotIn(self.team, output.getvalue())

    def test_source_identity_matches_native_builder_stream_format(self):
        self.source_patch.stop()
        payload = b'synthetic source'
        (self.root / 'alpha').write_bytes(payload)
        stream = b'alpha\0' + hashlib.sha256(payload).hexdigest().encode() + b'  -\nmissing:missing\0'
        with patch.object(manager, 'identity', return_value={'version': self.source[0], 'revision': 'a' * 40}), \
                patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'missing\0alpha\0', b'')):
            version, build = safari._source(self.root)
        self.assertEqual(self.source[0], version)
        self.assertEqual('a' * 40 + ':' + hashlib.sha256(stream).hexdigest(), build)

    def test_setup_uses_new_external_directory_and_receipt_verified_path(self):
        receipt = self.install()
        self.assertEqual(self.app, safari.app_path(self.root, receipt))
        self.assertEqual([safari.RECORD, str(self.app)], receipt['paths'])
        self.assertNotIn(self.team, json.dumps(receipt))
        record = json.loads((self.root / safari.RECORD).read_text())
        self.assertNotIn(self.team, json.dumps(record))
        self.assertEqual(self.source[1], record['build'])
        build_call = self.command.call_args_list[0]
        output = Path(build_call.args[0][1])
        self.assertFalse(output.is_relative_to(self.root))
        self.assertFalse(output.exists())

    def test_unowned_app_or_registration_is_never_overwritten(self):
        self.app.mkdir()
        (self.app / 'personal').write_text('keep')
        with self.assertRaisesRegex(manager.Refusal, 'Unowned'):
            safari.setup(self.root, None)
        self.assertEqual('keep', (self.app / 'personal').read_text())
        self.command.assert_not_called()
        shutil.rmtree(self.app)
        (self.root / safari.RECORD).write_text('unowned')
        with self.assertRaisesRegex(manager.Refusal, 'Unowned'):
            safari.setup(self.root, None)

    def test_receipt_tampering_app_changes_links_and_version_mismatch_fail_closed(self):
        receipt = self.install()
        binary = self.app / 'Contents/MacOS/Flights'
        original = binary.read_bytes()
        binary.write_text('changed')
        with self.assertRaises(manager.Refusal):
            safari.app_path(self.root, receipt)
        with self.assertRaises(manager.Refusal):
            safari.remove(self.root, receipt)
        binary.write_bytes(original)
        altered = copy.deepcopy(receipt)
        altered['paths'][1] = str(self.base / 'unrelated.app')
        with self.assertRaises(manager.Refusal):
            safari.app_path(self.root, altered)
        self.source_mock.return_value = (self.source[0], 'c' * 40 + ':' + 'd' * 64)
        with self.assertRaises(manager.Refusal):
            safari.app_path(self.root, receipt)
        self.source_mock.return_value = self.source
        binary.unlink()
        binary.symlink_to(self.base / 'outside')
        with self.assertRaises(manager.Refusal):
            safari.app_path(self.root, receipt)

    def test_setup_failure_restores_owned_app_and_record(self):
        receipt = self.install()
        original_record = (self.root / safari.RECORD).read_bytes()
        original_tree = safari._tree(self.app)
        with patch.object(safari, 'app_path', side_effect=manager.Refusal('readback failed')):
            with self.assertRaisesRegex(manager.Refusal, 'readback failed'):
                safari.setup(self.root, receipt)
        self.assertEqual(original_tree, safari._tree(self.app))
        self.assertEqual(original_record, (self.root / safari.RECORD).read_bytes())
        self.assertEqual(self.app, safari.app_path(self.root, receipt))

    def test_build_failure_withholds_signing_output(self):
        self.command.side_effect = None
        self.command.return_value = subprocess.CompletedProcess([], 1, self.team, 'private identity')
        with self.assertRaises(manager.Refusal) as failure:
            safari.setup(self.root, None)
        self.assertNotIn(self.team, str(failure.exception))
        self.assertNotIn('private identity', str(failure.exception))
        self.assertFalse(self.app.exists())
        self.assertFalse((self.root / safari.RECORD).exists())

    def test_doctor_distinguishes_activation_bridge_and_search_proof(self):
        receipt = self.install()
        self.assertTrue(all(check['ok'] for check in safari.check(self.root, receipt)))
        self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, 1, 'no-extension-reply', '')
        checks = safari.check(self.root, receipt)
        self.assertTrue(checks[0]['ok'])
        self.assertFalse(checks[1]['ok'])
        self.assertFalse(checks[2]['ok'])
        self.assertIn('not airline search proof', checks[2]['remedy'])
        self.assertEqual('--extension-status', self.command.call_args.args[0][1])

    def test_removal_revokes_first_and_never_touches_safari_data(self):
        receipt = self.install()
        data = self.base / 'Library/Safari/History.db'
        data.parent.mkdir(parents=True)
        data.write_text('browser owned')
        self.command.reset_mock()
        self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, 1, 'failed', '')
        with self.assertRaisesRegex(manager.Refusal, 'revocation failed'):
            safari.remove(self.root, receipt)
        self.assertTrue(self.app.exists())
        self.assertTrue((self.root / safari.RECORD).exists())
        self.command.side_effect = self.command_result
        safari.remove(self.root, receipt)
        self.assertFalse(self.app.exists())
        self.assertFalse((self.root / safari.RECORD).exists())
        self.assertEqual('browser owned', data.read_text())
        self.assertTrue(all(call.args[0][1] == '--revoke-all' for call in self.command.call_args_list))

    def test_update_stages_without_replacing_app_or_revoking_enrollment(self):
        receipt = self.install()
        tree = safari._tree(self.app)
        staged = self.root.parent / 'work'
        (staged / '.git').mkdir(parents=True)
        shutil.copy2(self.root / safari.RECORD, staged / safari.RECORD)
        self.source_mock.return_value = (self.source[0], 'c' * 40 + ':' + 'd' * 64)
        self.command.reset_mock()
        refreshed = safari.update(staged, receipt)
        self.assertNotEqual(receipt, refreshed)
        self.assertEqual(tree, safari._tree(self.app))
        self.assertTrue((staged.parent / 'safari-build' / safari.PRODUCT).exists())
        self.assertEqual([safari.RECORD, str(self.app)], refreshed['paths'])
        self.assertTrue(all('--revoke-all' not in call.args[0] for call in self.command.call_args_list))
        with self.assertRaisesRegex(manager.Refusal, 'opted out'):
            safari.update(staged, None)

    def test_active_app_or_extension_blocks_management_only(self):
        receipt = self.install()
        with patch.object(safari, '_idle', side_effect=manager.Busy('active')):
            with self.assertRaises(manager.Busy):
                safari.preview(self.root, receipt)
            with self.assertRaises(manager.Busy):
                safari.remove(self.root, receipt)
            with contextlib.redirect_stdout(io.StringIO()), patch.object(lifecycle, '_confirm') as confirm:
                self.assertEqual(0, safari.operator(self.root, receipt, 'open', 'delta'))
                self.assertEqual(0, safari.operator(self.root, receipt, 'status', 'virgin'))
                confirm.assert_not_called()
        self.assertTrue(self.app.exists())

    def test_operator_commands_allow_only_fixed_sites_and_sanitized_status(self):
        receipt = self.install()
        with self.assertRaises(manager.Refusal):
            safari.operator(self.root, receipt, 'open', 'https://other.example')
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, 1, 'private identity', '')
            self.assertEqual(1, safari.operator(self.root, receipt, 'status', 'delta'))
        self.assertNotIn('private identity', output.getvalue())
        self.assertIn('unconfirmed', output.getvalue())

    def test_operator_preserves_denial_and_transport_failure_without_false_success(self):
        receipt = self.install()
        for status, native_code, expected_code in (('not-enrolled', 2, 2), ('permission-missing', 2, 2),
                ('busy', 2, 2), ('no-extension-reply', 1, 1), ('failed', 1, 1), ('opened', 1, 1)):
            with self.subTest(status=status), contextlib.redirect_stdout(io.StringIO()) as output:
                self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, native_code, status, '')
                self.assertEqual(expected_code, safari.operator(self.root, receipt, 'open', 'delta'))
                if status == 'opened':
                    self.assertNotIn('opened', output.getvalue())
                    self.assertIn('unconfirmed', output.getvalue())

    def test_match_never_reports_site_enrollment_or_tab_creation_as_an_account_match(self):
        receipt = self.install()
        for status, code, expected in [('enrolled', 0, 1), ('opened', 0, 1), ('matched', 0, 0),
                                       ('mismatch', 2, 2), ('unbound', 2, 2), ('auth-required', 2, 2),
                                       ('ambiguous', 2, 2), ('unavailable-control', 2, 2), ('off-origin', 2, 2)]:
            with self.subTest(status=status), contextlib.redirect_stdout(io.StringIO()) as output:
                self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, code, status, '')
                self.assertEqual(expected, safari.operator(self.root, receipt, 'match', 'delta'))
                self.assertEqual(self.command.call_args.args[0][-2:], ['--match-account', 'delta'])
                self.assertEqual(output.getvalue().strip(), 'Safari delta: ' + ('unconfirmed' if expected == 1 else status))

    def test_idle_check_matches_exact_app_executables_not_browser_data(self):
        self.idle_patch.stop()
        binary = self.app / 'Contents/PlugIns/Flights Extension.appex/Contents/MacOS/Flights Extension'
        self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, 0, str(binary) + '\n', '')
        with self.assertRaises(manager.Busy):
            safari._idle(self.app)
        self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, 0, '/Applications/Unrelated.app/Contents/MacOS/Flights\n', '')
        safari._idle(self.app)
        self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, 1, '', '')
        with self.assertRaisesRegex(manager.Refusal, 'idle'):
            safari._idle(self.app)

    def test_manual_build_keeps_command_without_exposing_signing_output(self):
        output = self.base / 'manual-build'
        with patch.object(manager, 'ROOT', self.root), \
                patch.object(manager, 'mutation_lock', contextlib.nullcontext), \
                patch.object(update, 'pending_update', return_value=False), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(0, manager.main(['safari', 'build', str(output)]))
        self.assertIn(str(output / safari.PRODUCT), printed.getvalue())
        self.assertNotIn('signing output', printed.getvalue())
        self.assertNotIn(self.team, printed.getvalue())

    def test_strict_signature_rejects_adhoc_wrong_build_and_missing_sandbox(self):
        self.bundle(self.app)
        self.signature_patch.stop()
        entitlements = {'com.apple.security.application-groups': [self.team + '.' + safari.APP_ID],
                        'com.apple.security.app-sandbox': True}
        def signed(args, timeout=30):
            if '-R' in args and not args[args.index('-R') + 1].startswith('='):
                return subprocess.CompletedProcess(args, 1, '', 'requirement must be inline')
            if '--entitlements' in args:
                return subprocess.CompletedProcess(args, 0, plistlib.dumps(entitlements).decode(), '')
            return subprocess.CompletedProcess(args, 0, '', 'TeamIdentifier=' + self.team + '\n')
        self.command.side_effect = signed
        self.assertEqual(self.team_hash, safari._signature(self.app, *self.source))
        with self.assertRaises(manager.Refusal):
            safari._signature(self.app, self.source[0], 'wrong build')
        entitlements.pop('com.apple.security.app-sandbox')
        with self.assertRaises(manager.Refusal):
            safari._signature(self.app, *self.source)
        self.command.side_effect = lambda args, timeout=30: subprocess.CompletedProcess(args, 0, '', 'TeamIdentifier=not set\n')
        with self.assertRaisesRegex(manager.Refusal, 'ad-hoc'):
            safari._signature(self.app, *self.source)

    def stage_update(self):
        receipt = self.install()
        old_tree = safari._tree(self.app)
        candidate_app = self.base / 'candidate/Flights.app'
        self.bundle(candidate_app, build='new build')
        refreshed = copy.deepcopy(receipt)
        refreshed['ownership'][str(self.app)] = safari._tree(candidate_app)
        refreshed['digest'] = 'new digest'
        before = dict(schema='flights/install-v1', source=str(self.root), revision='a' * 40,
                      version=self.source[0], digest='synthetic', dirty=False,
                      remote='origin', url=manager.ORIGIN, branch='main', mode='link',
                      integrations={'safari': receipt}, guidance=[], targets=[str(self.base / 'skill')], cli=None)
        after = dict(before, revision='c' * 40, integrations={'safari': refreshed})
        with patch.object(manager, 'preflight', return_value=[]):
            entries = update._entries(self.root, before, after, False, 'e' * 32)
        self.assertEqual(1, len(entries))
        entry = entries[0]
        expected = Path(entry['content'])
        expected.parent.mkdir(parents=True)
        shutil.copytree(candidate_app, expected)
        update._prepare_entry(entry, self.root, after)
        update._activate_entry(entry)
        self.assertEqual(refreshed['ownership'][str(self.app)], safari._tree(self.app))
        self.assertEqual({'kind': 'safari', 'digest': old_tree}, update._stamp(Path(entry['backup'])))
        manager.write_receipt(self.root, before)
        journal = dict(schema=update.JOURNAL_SCHEMA, root=str(self.root), token='e' * 32,
                       before=before, after=after, entries=entries, phase='prepared')
        manager.save(update._directory(self.root) / 'journal.json', journal)
        return receipt, before, after, entry

    def test_update_recovery_restores_exact_old_bundle(self):
        receipt, before, after, entry = self.stage_update()
        with patch.object(update, '_channel'), patch.object(update, '_validate_checkout'), \
                patch.object(update, '_text', return_value=before['revision']), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(update.recover(self.root))
        self.assertEqual(receipt['ownership'][str(self.app)], safari._tree(self.app))
        self.assertEqual(self.app, safari.app_path(self.root, receipt))
        self.assertEqual(before, manager.load_receipt(self.root))
        self.assertFalse(update.pending_update(self.root))
        self.assertFalse(Path(entry['content']).exists())

    def test_update_recovery_retains_outside_app_edits(self):
        receipt, before, after, entry = self.stage_update()
        (self.app / 'personal').write_text('retain outside edit')
        with patch.object(update, '_validate_checkout'), \
                patch.object(update, '_text', return_value=before['revision']):
            with self.assertRaisesRegex(manager.Refusal, 'outside update'):
                update.recover(self.root)
        self.assertEqual('retain outside edit', (self.app / 'personal').read_text())
        self.assertTrue(Path(entry['backup']).exists())
        self.assertTrue(update.pending_update(self.root))

    def test_manager_routes_only_enrolled_fixed_site_operator_commands(self):
        receipt = self.install()
        with patch.object(manager, 'ROOT', self.root), \
                patch.object(manager, 'load_receipt', return_value={'integrations': {'safari': receipt}}), \
                patch.object(manager, 'mutation_lock', contextlib.nullcontext), \
                patch.object(update, 'pending_update', return_value=False), \
                contextlib.redirect_stdout(io.StringIO()) as output, \
                patch.object(lifecycle, '_confirm') as confirm:
            self.assertEqual(0, manager.main(['safari', 'open', 'delta']))
            self.assertIn('opened', output.getvalue())
            confirm.assert_not_called()
        with patch.object(manager, 'load_receipt', return_value={'integrations': {}}), \
                patch.object(manager, 'mutation_lock', contextlib.nullcontext), \
                patch.object(update, 'pending_update', return_value=False):
            with self.assertRaisesRegex(manager.Refusal, 'setup safari'):
                manager.controlled_safari('status', 'delta')


if __name__ == '__main__':
    unittest.main()
