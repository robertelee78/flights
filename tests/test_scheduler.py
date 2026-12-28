import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from flights import manager, scheduler


class LocalOS:
    """Closed simulator: no process, enrollment, notification or network runs."""

    def __init__(self):
        self.loaded = None
        self.loaded_arguments = None
        self.calls = []
        self.bootstrap_status = 0
        self.partial_bootstrap = False
        self.bootout_status = 0
        self.notification_status = 0
        self.notifications = []
        self.session = {'kCGSSessionUserIDKey': os.getuid(), 'kCGSSessionOnConsoleKey': True,
                        'CGSSessionScreenIsLocked': False}
        self.lock_output = None
        self.error = None

    def run(self, arguments, **options):
        self.calls.append((arguments, options))
        if self.error:
            raise self.error
        stdout, stderr, status = b'', b'', 0
        if arguments[:2] == ['/bin/launchctl', 'print']:
            if self.loaded is None:
                status, stderr = 113, b'Could not find service in domain for user gui'
            else:
                loaded_arguments = self.loaded_arguments
                if loaded_arguments is None:
                    loaded_arguments = (plistlib.loads(self.loaded.read_bytes())['ProgramArguments']
                                        if self.loaded.is_file() else ['/foreign/job'])
                stdout = ('gui/session {\n\tpath = ' + str(self.loaded) + '\n\targuments = {\n'
                          + ''.join('\t\t' + item + '\n' for item in loaded_arguments) + '\t}\n}\n').encode()
        elif arguments[:2] == ['/bin/launchctl', 'bootstrap']:
            status = self.bootstrap_status
            if not status or self.partial_bootstrap:
                self.loaded = Path(arguments[3])
        elif arguments[:2] == ['/bin/launchctl', 'bootout']:
            # Removal must unload before deleting the owned LaunchAgent.
            if self.loaded is not None and not self.loaded.is_file():
                raise AssertionError('job file deleted before unload')
            status = self.bootout_status
            if not status:
                self.loaded = None
        elif arguments[0] == '/usr/sbin/ioreg':
            stdout = self.lock_output if self.lock_output is not None else plistlib.dumps([{'IOConsoleUsers': [self.session]}])
        elif arguments[0] == '/usr/bin/osascript':
            status = self.notification_status
            if not status:
                self.notifications.append(arguments[-1])
        else:
            raise AssertionError('unapproved OS boundary: ' + repr(arguments))
        return subprocess.CompletedProcess(arguments, status, stdout, stderr)

    def mutations(self):
        return [arguments for arguments, _ in self.calls
                if arguments[0] == '/usr/bin/osascript' or arguments[1] in ('bootstrap', 'bootout')]


class Scheduler(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='flights-scheduler-unit-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.home = self.directory / 'home'
        self.home.mkdir(mode=0o700)
        self.root = self.checkout('installed')
        runtime = self.directory / 'python'
        runtime.mkdir(mode=0o700)
        python = runtime / 'python3.12'
        python.write_bytes(b'controlled runtime fixture, never executed')
        python.chmod(0o700)
        (runtime / 'python3').symlink_to(python)
        self.os = LocalOS()
        for patcher in (patch.object(Path, 'home', return_value=self.home),
                        patch.object(scheduler.sys, 'platform', 'darwin'),
                        patch.object(scheduler.sys, 'version_info', (3, 12)),
                        patch.object(scheduler.sys, 'executable', str(python)),
                        patch.object(scheduler.subprocess, 'run', side_effect=self.os.run),
                        patch.dict(os.environ, {'XDG_STATE_HOME': str(self.home / 'state'),
                                                'XDG_DATA_HOME': str(self.home / 'data'),
                                                'OPENAI_API_KEY': 'synthetic-secret',
                                                'HTTPS_PROXY': 'synthetic-proxy'})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.agent = self.home / 'Library/LaunchAgents' / (scheduler.LABEL + '.plist')
        self.registration = self.root / scheduler.RECORD

    def checkout(self, name):
        root = self.directory / name
        (root / '.git').mkdir(parents=True, mode=0o700)
        (root / 'bin').mkdir(mode=0o700)
        command = root / 'bin/flights'
        command.write_text('#!/bin/sh\nexit 0\n')
        command.chmod(0o700)
        return root

    def test_preview_does_not_enroll_or_create_paths(self):
        preview = scheduler.preview(self.root, None)
        self.assertEqual([str(self.root / 'bin/flights'), 'tick'], preview['command'])
        self.assertFalse((self.home / 'Library').exists())
        self.assertFalse(self.registration.exists())
        self.assertEqual([], self.os.mutations())

    def test_setup_pins_root_scrubs_environment_and_is_idempotent(self):
        receipt = scheduler.setup(self.root, None)
        self.assertRegex(receipt['enrollment_id'], r'^[a-f0-9]{32}$')
        self.assertEqual(str(self.root), receipt['install_root'])
        self.assertEqual(receipt, scheduler.setup(self.root, receipt))
        self.assertEqual([['/bin/launchctl', 'bootstrap', 'gui/' + str(os.getuid()), str(self.agent)]],
                         self.os.mutations())
        config = plistlib.loads(self.agent.read_bytes())
        self.assertEqual(['/usr/bin/env', '-i'], config['ProgramArguments'][:2])
        self.assertEqual([str(self.root / 'bin/flights'), 'tick'], config['ProgramArguments'][-2:])
        self.assertEqual(3600, config['StartInterval'])
        self.assertNotIn('KeepAlive', config)
        self.assertNotIn('synthetic-secret', self.agent.read_text())
        self.assertNotIn('synthetic-proxy', self.agent.read_text())
        for _, options in self.os.calls:
            self.assertNotIn('OPENAI_API_KEY', options['env'])
            self.assertNotIn('HTTPS_PROXY', options['env'])
        self.assertEqual(0o600, self.agent.stat().st_mode & 0o777)
        self.assertEqual(0o600, self.registration.stat().st_mode & 0o777)
        self.assertTrue(scheduler.check(self.root, receipt)[0]['ok'])

    def test_repair_missing_job_preserves_enrollment_identity(self):
        receipt = scheduler.setup(self.root, None)
        self.os.loaded = None
        self.assertFalse(scheduler.check(self.root, receipt)[0]['ok'])
        self.assertEqual(receipt, scheduler.setup(self.root, receipt))
        self.assertTrue(scheduler.check(self.root, receipt)[0]['ok'])

    def test_remove_unloads_owned_job_and_reinstall_gets_new_identity(self):
        receipt = scheduler.setup(self.root, None)
        unrelated = self.agent.parent / 'unrelated.plist'
        unrelated.write_bytes(b'unrelated job')
        data = self.home / 'private-watch-data'
        data.write_bytes(b'private data retained')
        mutations = list(self.os.mutations())
        scheduler.removal_preview(self.root, receipt)
        self.assertEqual(mutations, self.os.mutations())
        scheduler.remove(self.root, receipt)
        self.assertIsNone(self.os.loaded)
        self.assertFalse(self.agent.exists())
        self.assertFalse(self.registration.exists())
        self.assertEqual(b'unrelated job', unrelated.read_bytes())
        self.assertEqual(b'private data retained', data.read_bytes())
        new = scheduler.setup(self.root, None)
        self.assertNotEqual(receipt['enrollment_id'], new['enrollment_id'])
        with self.assertRaises(manager.Refusal):
            scheduler.remove(self.root, receipt)
        self.assertTrue(self.agent.exists())

    def test_runtime_drift_can_be_repaired_or_removed_without_adopting_foreign_jobs(self):
        receipt = scheduler.setup(self.root,None)
        with patch.dict(os.environ, {'XDG_DATA_HOME':str(self.home/'other')}):
            self.assertFalse(scheduler.check(self.root,receipt)[0]['ok'])
            self.assertTrue(scheduler.preview(self.root,receipt)['repair_environment'])
            repaired = scheduler.setup(self.root,receipt)
            self.assertTrue(scheduler.check(self.root,repaired)[0]['ok'])
            self.assertEqual(receipt['enrollment_id'],repaired['enrollment_id'])
            self.assertIn('XDG_DATA_HOME='+str(self.home/'other'),plistlib.loads(self.agent.read_bytes())['ProgramArguments'])
        with patch.object(scheduler.sys,'version_info',(3,10)):
            self.assertFalse(scheduler.check(self.root,repaired)[0]['ok'])
            scheduler.remove(self.root,repaired)
        self.assertIsNone(self.os.loaded)
        self.assertFalse(self.agent.exists())

    def test_foreign_files_and_loaded_label_are_not_adopted(self):
        self.agent.parent.mkdir(parents=True, mode=0o700)
        self.agent.write_bytes(scheduler._plist(scheduler._configuration(self.root)))
        with self.assertRaisesRegex(manager.Refusal, 'Unowned'):
            scheduler.setup(self.root, None)
        self.agent.unlink()
        self.registration.write_text('foreign registration')
        with self.assertRaisesRegex(manager.Refusal, 'Unowned'):
            scheduler.setup(self.root, None)
        self.registration.unlink()
        self.os.loaded = self.directory / 'foreign.plist'
        with self.assertRaisesRegex(manager.Refusal, 'foreign job'):
            scheduler.setup(self.root, None)
        self.assertEqual([], self.os.mutations())

    def test_unsafe_directory_or_symlink_refuses_before_enrollment(self):
        self.home.chmod(0o777)
        with self.assertRaisesRegex(manager.Refusal, 'unsafe'):
            scheduler.setup(self.root, None)
        self.home.chmod(0o700)
        (self.home / 'Library').symlink_to(self.directory, target_is_directory=True)
        with self.assertRaisesRegex(manager.Refusal, 'unsafe'):
            scheduler.setup(self.root, None)
        self.assertEqual([], self.os.mutations())

    def test_foreign_owner_is_refused(self):
        with patch.object(scheduler.os, 'getuid', return_value=os.getuid() + 1):
            with self.assertRaises(manager.Refusal):
                scheduler.setup(self.root, None)
        self.assertEqual([], self.os.mutations())

    def test_registration_or_agent_changes_never_unload_foreign_content(self):
        receipt = scheduler.setup(self.root, None)
        original = self.agent.read_bytes()
        self.agent.write_bytes(b'foreign content')
        mutations = list(self.os.mutations())
        for operation in (scheduler.removal_preview, scheduler.remove, scheduler.setup):
            with self.subTest(operation=operation.__name__), self.assertRaises(manager.Refusal):
                operation(self.root, receipt)
        self.assertEqual(mutations, self.os.mutations())
        self.assertFalse(scheduler.check(self.root, receipt)[0]['ok'])
        self.agent.write_bytes(original)
        self.registration.write_text('{}')
        with self.assertRaisesRegex(manager.Refusal, 'ownership changed'):
            scheduler.remove(self.root, receipt)
        self.assertEqual(mutations, self.os.mutations())

    def test_linked_or_public_owned_file_is_not_removed(self):
        receipt = scheduler.setup(self.root, None)
        original = self.agent.read_bytes()
        self.agent.chmod(0o644)
        with self.assertRaisesRegex(manager.Refusal, 'permissions'):
            scheduler.remove(self.root, receipt)
        self.agent.chmod(0o600)
        target = self.home / 'foreign-file'
        target.write_bytes(original)
        self.agent.unlink()
        self.agent.symlink_to(target)
        with self.assertRaises(manager.Refusal):
            scheduler.remove(self.root, receipt)
        self.assertTrue(target.exists())
        self.assertTrue(self.agent.is_symlink())
        self.assertEqual('bootstrap', self.os.mutations()[-1][1])

    def test_receipt_enrollment_identity_is_strictly_bound(self):
        receipt = scheduler.setup(self.root, None)
        mutations = list(self.os.mutations())
        for identity in (None, '', 'not-an-enrollment', 'a' * 32):
            with self.subTest(identity=identity), self.assertRaises(manager.Refusal):
                scheduler.remove(self.root, dict(receipt, enrollment_id=identity))
        self.assertEqual(mutations, self.os.mutations())
        record = json.loads(self.registration.read_bytes())
        self.assertEqual(receipt['enrollment_id'], record['enrollment_id'])

    def test_bootstrap_failure_rolls_back_even_after_partial_enrollment(self):
        self.os.bootstrap_status = 5
        self.os.partial_bootstrap = True
        with self.assertRaisesRegex(manager.Refusal, 'bootstrap failed'):
            scheduler.setup(self.root, None)
        self.assertIsNone(self.os.loaded)
        self.assertFalse(self.agent.exists())
        self.assertFalse(self.registration.exists())
        self.assertEqual(['bootstrap', 'bootout'], [arguments[1] for arguments in self.os.mutations()])

    def test_bootstrap_failure_without_loaded_job_rolls_back_files(self):
        self.os.bootstrap_status = 5
        with self.assertRaisesRegex(manager.Refusal, 'bootstrap failed'):
            scheduler.setup(self.root, None)
        self.assertFalse(self.agent.exists())
        self.assertFalse(self.registration.exists())
        self.assertEqual(['bootstrap'], [arguments[1] for arguments in self.os.mutations()])

    def test_failed_repair_keeps_previous_ownership_and_identity(self):
        receipt = scheduler.setup(self.root, None)
        content = self.registration.read_bytes()
        self.os.loaded = None
        self.os.bootstrap_status = 5
        self.os.partial_bootstrap = True
        with self.assertRaisesRegex(manager.Refusal, 'bootstrap failed'):
            scheduler.setup(self.root, receipt)
        self.assertIsNone(self.os.loaded)
        self.assertEqual(content, self.registration.read_bytes())
        self.assertEqual(receipt, scheduler._receipt(scheduler._record(self.root, receipt)))

    def test_unload_failure_retains_owned_files_and_registration(self):
        receipt = scheduler.setup(self.root, None)
        self.os.bootout_status = 5
        with self.assertRaisesRegex(manager.Refusal, 'unload failed'):
            scheduler.remove(self.root, receipt)
        self.assertEqual(self.agent, self.os.loaded)
        self.assertTrue(self.agent.exists())
        self.assertTrue(self.registration.exists())

    def test_failed_bootstrap_rollback_retains_evidence_when_os_refuses_unload(self):
        self.os.bootstrap_status = 5
        self.os.partial_bootstrap = True
        self.os.bootout_status = 5
        with self.assertRaisesRegex(manager.Refusal, 'unload failed'):
            scheduler.setup(self.root, None)
        self.assertTrue(self.agent.exists())
        self.assertTrue(self.registration.exists())
        self.assertEqual(self.agent, self.os.loaded)

    def test_foreign_loaded_job_blocks_remove_without_bootout(self):
        receipt = scheduler.setup(self.root, None)
        self.os.loaded = self.directory / 'foreign.plist'
        mutations = list(self.os.mutations())
        with self.assertRaisesRegex(manager.Refusal, 'foreign or drifted job'):
            scheduler.remove(self.root, receipt)
        self.assertEqual(mutations, self.os.mutations())
        self.assertTrue(self.agent.exists())
        self.os.loaded = self.agent
        self.os.loaded_arguments = ['/foreign/job']
        with self.assertRaisesRegex(manager.Refusal, 'foreign or drifted job'):
            scheduler.remove(self.root, receipt)
        self.assertEqual(mutations, self.os.mutations())

    def test_staged_update_preserves_live_root_receipt_and_job_without_mutation(self):
        receipt = scheduler.setup(self.root, None)
        stage = self.directory / 'update-stage'
        shutil.copytree(self.root, stage)
        contents = (self.agent.read_bytes(), self.registration.read_bytes(), (stage / scheduler.RECORD).read_bytes())
        mutations = list(self.os.mutations())
        self.assertEqual(receipt, scheduler.update(stage, receipt))
        self.assertEqual(mutations, self.os.mutations())
        self.assertEqual(contents, (self.agent.read_bytes(), self.registration.read_bytes(),
                                    (stage / scheduler.RECORD).read_bytes()))
        arguments = plistlib.loads(self.agent.read_bytes())['ProgramArguments']
        self.assertEqual(str(self.root / 'bin/flights'), arguments[-2])
        self.assertNotIn(str(stage), '\n'.join(arguments))
        with self.assertRaisesRegex(manager.Refusal, 'canonical installed root'):
            scheduler.setup(stage, receipt)
        with self.assertRaisesRegex(manager.Refusal, 'canonical installed root'):
            scheduler.remove(stage, receipt)

    def test_update_cannot_enroll_or_use_unstaged_root(self):
        with self.assertRaisesRegex(manager.Refusal, 'opted-out'):
            scheduler.update(self.directory / 'nonexistent', None)
        self.assertEqual([], self.os.calls)
        receipt = scheduler.setup(self.root, None)
        mutations = list(self.os.mutations())
        with self.assertRaisesRegex(manager.Refusal, 'separate staged'):
            scheduler.update(self.root, receipt)
        self.assertEqual(mutations, self.os.mutations())

    def test_unsupported_platform_and_missing_gui_fail_closed(self):
        with patch.object(scheduler.sys, 'platform', 'linux'):
            with self.assertRaisesRegex(manager.Refusal, 'macOS'):
                scheduler.setup(self.root, None)
        def unavailable(arguments, **options):
            return subprocess.CompletedProcess(arguments, 112, b'', b'Could not find domain')
        with patch.object(scheduler.subprocess, 'run', side_effect=unavailable):
            with self.assertRaisesRegex(manager.Refusal, 'graphical login'):
                scheduler.setup(self.root, None)
        self.assertFalse(self.registration.exists())
        self.assertFalse(self.agent.exists())

    def test_lock_probe_only_accepts_explicit_unlocked_current_console_session(self):
        self.assertFalse(scheduler.is_locked())
        for changed in ({'CGSSessionScreenIsLocked': True}, {'CGSSessionScreenIsLocked': 'false'},
                        {'kCGSSessionOnConsoleKey': False}, {'kCGSSessionUserIDKey': os.getuid() + 1}):
            original = dict(self.os.session)
            self.os.session.update(changed)
            with self.subTest(changed=changed):
                self.assertTrue(scheduler.is_locked())
            self.os.session = original
        del self.os.session['CGSSessionScreenIsLocked']
        self.assertTrue(scheduler.is_locked())
        self.os.lock_output = b'invalid property list'
        self.assertTrue(scheduler.is_locked())
        self.os.lock_output = plistlib.dumps([{'IOConsoleUsers': []}])
        self.assertTrue(scheduler.is_locked())
        self.os.error = subprocess.TimeoutExpired('/usr/sbin/ioreg', 15)
        self.assertTrue(scheduler.is_locked())
        self.os.error = OSError('unavailable')
        self.assertTrue(scheduler.is_locked())

    def test_lock_probe_rejects_ambiguous_or_malformed_sessions(self):
        for value in ([{'IOConsoleUsers': [self.os.session, self.os.session]}],
                      [{'IOConsoleUsers': ['invalid-session']}], [], {}):
            self.os.lock_output = plistlib.dumps(value)
            with self.subTest(value=value):
                self.assertTrue(scheduler.is_locked())

    def test_root_console_lock_supports_missing_session_lock_and_conflicts_fail_closed(self):
        session = dict(self.os.session)
        del session['CGSSessionScreenIsLocked']
        self.os.lock_output = plistlib.dumps({'IOConsoleUsers': [session], 'IOConsoleLocked': False})
        self.assertFalse(scheduler.is_locked())
        self.os.lock_output = plistlib.dumps({'IOConsoleUsers': [session], 'IOConsoleLocked': True})
        self.assertTrue(scheduler.is_locked())
        self.os.lock_output = plistlib.dumps([{'IOConsoleUsers': [session], 'IOConsoleLocked': False}])
        self.assertFalse(scheduler.is_locked())
        self.os.lock_output = plistlib.dumps([{'IOConsoleUsers': [self.os.session], 'IOConsoleLocked': True}])
        self.assertTrue(scheduler.is_locked())
        self.os.lock_output = plistlib.dumps([{'IOConsoleUsers': [session], 'IOConsoleLocked': 'false'}])
        self.assertTrue(scheduler.is_locked())

    def test_notification_has_generic_content_and_stable_private_identifier(self):
        self.assertTrue(scheduler.notify('event_opaque_1'))
        self.assertTrue(scheduler.notify('event_opaque_1'))
        self.assertTrue(scheduler.notify('event_opaque_2'))
        first, repeated, other = self.os.notifications
        self.assertEqual(first, repeated)
        self.assertNotEqual(first, other)
        commands = [arguments for arguments, _ in self.os.calls if arguments[0] == '/usr/bin/osascript']
        for command in commands:
            self.assertNotIn('event_opaque', '\n'.join(command))
            self.assertIn('Open local watch status for details.', command[4])
            self.assertRegex(command[-1], '^flights-[a-f0-9]{64}$')

    def test_notification_denial_lock_and_invalid_id_return_false_without_private_delivery(self):
        for event_id in ('route / price', '', None, 'x' * 129):
            with self.subTest(event_id=event_id):
                self.assertFalse(scheduler.notify(event_id))
        self.assertEqual([], self.os.calls)
        self.os.session['CGSSessionScreenIsLocked'] = True
        self.assertFalse(scheduler.notify('opaque'))
        self.assertEqual([], self.os.notifications)
        self.os.session['CGSSessionScreenIsLocked'] = False
        self.os.notification_status = 1
        self.assertFalse(scheduler.notify('opaque'))
        self.assertEqual([], self.os.notifications)
        self.os.error = OSError('no OS bridge')
        self.assertFalse(scheduler.notify('opaque'))


if __name__ == '__main__':
    unittest.main()
