import json
import os
from pathlib import Path
import shutil
import sys
import unittest

from flights import host, manager
import test_install


class HostBoundary(unittest.TestCase):
    def test_child_environment_does_not_inherit_authority(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'synthetic-not-a-credential',
                                     'OMP_AUTH_BROKER_URL': 'https://invalid.example',
                                     'NODE_OPTIONS': '--require=untrusted',
                                     'PI_CONFIG_DIR': '/not-the-isolated-profile'}):
            env = host._environment(Path('/isolated'))
        self.assertEqual('/isolated', env['HOME'])
        self.assertEqual('/isolated/.omp', env['PI_CONFIG_DIR'])
        self.assertNotIn('OPENAI_API_KEY', env)
        self.assertNotIn('OMP_AUTH_BROKER_URL', env)
        self.assertNotIn('NODE_OPTIONS', env)

    def test_inherited_channel_refuses_drift_before_read(self):
        import socket
        import threading
        import tempfile
        from unittest.mock import patch
        from flights import public_search
        request = dict(schema='flights/v1', operation='qualify-public', request_id='r', run_id='test',
                       revision=1, payload=dict(site='delta', market='US', locale='en-US'))
        parent, child = socket.socketpair()
        with parent, child, tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'XDG_STATE_HOME': directory}), \
                patch.object(public_search, '_enrolled', side_effect=public_search.Stop('enroll-browser')) as enrolled:
            state = [True]
            server = threading.Thread(target=host._serve, args=(parent, lambda: state[0]))
            server.start()
            with child.makefile('rb') as reader:
                for reason in ('enroll-browser', 'qualified-session-required'):
                    child.sendall((json.dumps(request) + '\n').encode())
                    reply = json.loads(reader.read(int.from_bytes(reader.read(4), 'big')))
                    self.assertEqual((reply['status'], reply['reason']), ('blocked', reason))
                    state[0] = False
            child.shutdown(socket.SHUT_WR)
            server.join(2)
            self.assertFalse(server.is_alive())
            enrolled.assert_called_once()

    def test_unowned_registration_is_not_removed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / '.git').mkdir()
            registration = root / host.RECORD
            registration.write_text('personal file')
            with self.assertRaises(manager.Refusal):
                host.remove(root, {'schema': host.SCHEMA, 'paths': [host.RECORD],
                                   'ownership': {host.RECORD: 'not-owner'}})
            self.assertEqual('personal file', registration.read_text())


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('omp'), 'real macOS OMP required')
class InstalledHost(unittest.TestCase):
    setUp = test_install.Install.setUp
    cmd = test_install.Install.cmd
    origin = test_install.Install.origin
    publish = test_install.Install.publish
    bootstrap = test_install.Install.bootstrap

    def installed_python(self, source, *args, code=0):
        script = ('import sys; from pathlib import Path; '
                  'sys.path.insert(0, sys.argv.pop(1)); '
                  'from flights import host, manager; ' + source)
        return self.cmd(sys.executable, '-IB', '-c', script, str(self.managed), *args, code=code)

    def enroll(self):
        self.origin()
        self.bootstrap('--presets', 'codex', '--no-guidance')
        self.installed_python('info = manager.load_receipt(); '
                              'info["integrations"]["host"] = host.setup(manager.ROOT, None); '
                              'manager.write_receipt(manager.ROOT, info)')

    def test_path_command_cannot_start_public_work_or_claim_host_approval(self):
        self.origin()
        self.bootstrap('--presets', 'agents', '--no-guidance')
        self.env['FLIGHTS_HOST_CHANNEL_FD'] = '3'
        request = dict(schema='flights/v1', operation='qualify-public', request_id='r', run_id='test',
                       revision=1, payload=dict(site='delta', market='US', locale='en-US'))
        for verb in ('public', 'local'):
            result = json.loads(self.cmd(self.bin, verb, stdin=json.dumps(request), code=2))
            self.assertEqual(result['status'], 'blocked')
            self.assertNotIn('result', result)
            if verb == 'public':
                self.assertEqual(result['reason'], 'qualified-session-required')
        self.assertFalse((self.home/'Library/Application Support/flights').exists())

    def test_actual_extension_load_guide_drift_and_owned_removal(self):
        self.enroll()
        config = self.home / '.omp/agent/config.yml'
        self.assertFalse(config.exists())
        registration = self.managed / host.RECORD
        record = json.loads(registration.read_text())
        self.assertEqual(['flights_board', 'flights_guide', 'flights_local', 'flights_public'], record['proof']['active_tools'])
        self.assertEqual(['SKILL.md'], record['proof']['guide_ids'])
        self.assertTrue(record['omp']['version'].startswith('omp/'))
        self.assertEqual('local-and-attended-public', record['mode'])
        proof = json.loads(self.cmd(self.bin, 'session', '--qualify'))
        self.assertEqual(record['snapshot']['identity'], proof['identity'])
        guide = json.loads(self.cmd(self.bin, 'session', '--guide', 'plan/GUIDE.md', '--from', 'SKILL.md'))
        self.assertEqual('ok', guide['status'])
        self.assertEqual('plan/GUIDE.md', guide['result']['path'])
        denied = self.cmd(self.bin, 'session', '--guide', 'plan/intake/GUIDE.md', '--from', 'plan/GUIDE.md', code=2)
        self.assertIn('start at SKILL.md', denied)
        self.assertFalse(config.exists())
        self.assertFalse((self.home / '.omp/agent/auth.json').exists())
        # Registration ownership cannot be borrowed to erase modified content.
        original = registration.read_bytes()
        registration.write_bytes(original + b'\n')
        self.installed_python('host.remove(manager.ROOT, manager.load_receipt()["integrations"]["host"])', code=1)
        self.assertTrue(registration.exists())
        registration.write_bytes(original)
        asset = self.managed / host.EXTENSION
        asset.write_text(asset.read_text() + '\n// Changed outside enrollment\n')
        report = json.loads(self.cmd(self.bin, 'doctor', '--json', code=2))
        check = next(item for item in report['checks'] if item['capability'] == 'host')
        self.assertFalse(check['ok'])
        self.assertIn('drifted', check['cause'])
        self.cmd(self.bin, 'session', '--qualify', code=2)
        # Updating a staged owner uses the same requalification hook, replacing
        # its old root-relative record only after another real OMP proof.
        self.installed_python('info = manager.load_receipt(); '
                              'info["integrations"]["host"] = host.update(manager.ROOT, info["integrations"]["host"]); '
                              'manager.write_receipt(manager.ROOT, info)')
        self.assertNotEqual(original, registration.read_bytes())
        self.assertEqual('qualified', json.loads(self.cmd(self.bin, 'session', '--qualify'))['type'])
        # Removal depends on registration ownership, not a working current host.
        asset.write_text(asset.read_text() + '\n// A later host drift\n')
        self.installed_python('host.remove(manager.ROOT, manager.load_receipt()["integrations"]["host"])')
        self.assertFalse(registration.exists())
        self.assertTrue(asset.exists())

    def test_uninstall_enrolled_checkout_with_or_without_runtime(self):
        self.origin()
        path = self.env['PATH']
        for with_host in (True, False):
            self.env['PATH'] = path
            self.bootstrap('--presets','agents')
            confirm = ('from flights import lifecycle; '
                       'lifecycle._confirm=lambda title, detail: True; ')
            self.installed_python(confirm + "sys.exit(manager.main(['setup','host']))")
            self.assertTrue((self.managed / host.RECORD).is_file())
            if not with_host:
                self.env['PATH'] = '/usr/bin:/bin'
            output = self.installed_python(confirm + "sys.exit(manager.main(['uninstall']))")
            self.assertIn('removed managed checkout', output)
            self.assertFalse(self.managed.exists())
            self.assertFalse(os.path.lexists(self.bin))

    def test_changed_omp_and_unapproved_flags_are_denied(self):
        self.enroll()
        self.cmd(self.bin, 'session', '--extension', '/untrusted.mjs', code=2)
        self.cmd(self.bin, 'session', '--api-key', 'synthetic-not-a-credential', code=2)
        # A changed executable identity must not be accepted merely because its
        # replacement happens to print the recorded version.
        replacement = self.home / 'replacement-bin'
        replacement.mkdir()
        fake = replacement / 'omp'
        fake.write_text('#!/bin/sh\nprintf "omp/19.8.14\\n"\n')
        fake.chmod(0o755)
        self.env['PATH'] = str(replacement) + ':' + self.env['PATH']
        result = self.cmd(self.bin, 'session', '--qualify', code=2)
        self.assertIn('drifted', result)


if __name__ == '__main__':
    unittest.main()
