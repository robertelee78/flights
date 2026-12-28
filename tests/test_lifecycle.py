import json
from pathlib import Path
import sys
import unittest

import test_install


class Lifecycle(unittest.TestCase):
    setUp = test_install.Install.setUp
    cmd = test_install.Install.cmd
    origin = test_install.Install.origin
    publish = test_install.Install.publish
    bootstrap = test_install.Install.bootstrap

    def installed(self, *args, code=0):
        return self.cmd(self.bin, *args, code=code)

    def confirm(self, answer, *args, code=0):
        # Run the installed manager with only the native gesture substituted.
        script = ('import sys; from pathlib import Path; '
                  'sys.path.insert(0, str(Path(sys.argv.pop(1)))); '
                  'from flights import lifecycle, manager; '
                  'lifecycle._confirm = lambda title, detail: ' + str(answer) + '; '
                  'sys.exit(manager.main(sys.argv[1:]))')
        return self.cmd(sys.executable, '-IB', '-c', script, self.managed, *args, code=code)

    def test_status_drift_and_optional_capabilities(self):
        self.origin()
        self.bootstrap('--copy')
        status = json.loads(self.installed('status', '--json'))
        self.assertTrue(status['ok'])
        self.assertEqual(str(self.managed), status['source'])
        host = next(c for c in status['checks'] if c['capability'] == 'host')
        self.assertFalse(host['ok'])
        self.assertTrue(host['optional'])
        safari = next(c for c in status['checks'] if c['capability'] == 'safari')
        self.assertFalse(safari['ok'])
        self.assertTrue(safari['optional'])
        (self.common/'SKILL.md').write_text('personal edits')
        doctor = json.loads(self.installed('doctor', '--json', code=2))
        self.assertFalse(doctor['ok'])
        self.assertTrue(any(c['capability'] == 'skill target' and not c['ok'] for c in doctor['checks']))
        self.assertIn('installation is inconsistent', self.installed('setup', 'scheduler', code=2))

    def test_preview_cancel_then_remove_preserves_edits_and_reinstalls(self):
        self.origin()
        self.bootstrap('--copy')
        guidance = self.home/'.claude/CLAUDE.md'
        guidance.write_text('Personal guidance\n' + guidance.read_text())
        (self.common/'SKILL.md').write_text('Personal skill changes')
        private = self.home/'.local/share/private-data'
        private.write_text('private')
        cancelled = self.confirm(False, 'uninstall')
        self.assertIn('Removal preview:', cancelled)
        self.assertIn('Removal cancelled', cancelled)
        self.assertTrue(self.bin.is_symlink())
        output = self.confirm(True, 'uninstall')
        self.assertIn('retained:', output)
        self.assertEqual('Personal skill changes', (self.common/'SKILL.md').read_text())
        self.assertEqual('Personal guidance\n', guidance.read_text())
        self.assertEqual('private', private.read_text())
        self.assertFalse(self.managed.exists())
        self.assertFalse(self.bin.exists())
        # An unchanged, non-conflicting enrollment can be installed again.
        self.bootstrap('--presets', 'codex', '--copy')
        self.assertTrue(self.bin.is_symlink())

    def test_changed_guidance_is_not_deleted(self):
        self.origin()
        self.bootstrap()
        guidance = self.home/'.claude/CLAUDE.md'
        guidance.write_text(guidance.read_text().replace('For flight planning', 'My flight planning'))
        self.confirm(True, 'uninstall')
        self.assertIn('My flight planning', guidance.read_text())
        self.assertFalse(self.managed.exists())

    def test_unrecognized_integration_blocks_removal(self):
        self.origin()
        self.bootstrap()
        script = ('import sys; from pathlib import Path; '
                  'sys.path.insert(0, str(Path(sys.argv[1]))); '
                  'from flights import manager; '
                  'info = manager.load_receipt(); '
                  'info["integrations"]["other"] = {"schema": "flights/integration-v1"}; '
                  'manager.write_receipt(manager.ROOT, info)')
        self.cmd(sys.executable, '-IB', '-c', script, self.managed)
        status = json.loads(self.installed('doctor', '--json', code=2))
        self.assertFalse(status['ok'])
        self.assertIn('unrecognized integration', self.confirm(True, 'uninstall', code=2))
        self.assertTrue(self.managed.exists())
        self.assertTrue(self.bin.is_symlink())

    def test_ignored_checkout_data_and_copy_extras_are_retained(self):
        self.origin()
        self.bootstrap('--copy')
        extra = self.common/'__pycache__/personal.pyc'
        extra.parent.mkdir()
        extra.write_text('mine')
        ignored = self.managed/'.venv/private'
        ignored.parent.mkdir()
        ignored.write_text('private')
        self.confirm(True, 'uninstall')
        self.assertEqual('mine', extra.read_text())
        self.assertEqual('private', ignored.read_text())
        self.assertTrue(self.managed.exists())

    def test_local_branch_prevents_checkout_removal(self):
        self.origin()
        self.bootstrap()
        self.cmd('git', '-C', self.managed, 'branch', 'personal')
        self.confirm(True, 'uninstall')
        self.assertTrue(self.managed.exists())
        self.assertEqual('personal', self.cmd('git', '-C', self.managed, 'branch', '--list', 'personal').strip())

    def test_linked_worktree_prevents_checkout_removal(self):
        self.origin()
        self.bootstrap()
        other = self.home/'personal-worktree'
        self.cmd('git', '-C', self.managed, 'worktree', 'add', '--detach', other)
        self.confirm(True, 'uninstall')
        self.assertTrue(self.managed.exists())
        self.assertTrue((other/'skills/flights/SKILL.md').exists())
        self.assertIn(str(other), self.cmd('git', '-C', self.managed, 'worktree', 'list'))

    def test_invalid_identity_and_missing_origin_return_json(self):
        self.origin()
        self.bootstrap()
        skill = self.managed/'skills/flights/SKILL.md'
        original = skill.read_text()
        skill.write_text('personal edit')
        result = json.loads(self.installed('doctor', '--json', code=2))
        self.assertFalse(result['ok'])
        skill.write_text(original)
        self.cmd('git', '-C', self.managed, 'remote', 'remove', 'origin')
        result = json.loads(self.installed('status', '--json', code=2))
        self.assertFalse(result['ok'])
        self.assertTrue(result['checks'])

    def test_modified_checkout_is_retained(self):
        self.origin()
        self.bootstrap()
        edit = self.managed/'skills/flights/SKILL.md'
        edit.write_text('My checkout change')
        self.confirm(True, 'uninstall')
        self.assertEqual('My checkout change', edit.read_text())
        self.assertTrue((self.managed/'.git/flights-install.json').exists())


if __name__ == '__main__':
    unittest.main()
