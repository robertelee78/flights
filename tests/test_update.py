import json
import os
from pathlib import Path
import sys
import unittest

import test_install


class Update(unittest.TestCase):
    # Reuse the installation fixture without rediscovering its installation tests.
    setUp = test_install.Install.setUp
    cmd = test_install.Install.cmd
    origin = test_install.Install.origin
    publish = test_install.Install.publish
    bootstrap = test_install.Install.bootstrap
    local = test_install.Install.local

    def managed_install(self, *args):
        self.origin()
        self.bootstrap(*args)
        self.cli = self.managed / 'bin/flights'
        return json.loads((self.managed / '.git/flights-install.json').read_text())

    def advance(self):
        guide = self.remote / 'skills/flights/plan/intake/GUIDE.md'
        guide.write_text(guide.read_text() + '\nKeep the supplied constraints explicit.\n')
        self.publish()
        return self.cmd('git', '-C', self.remote, 'rev-parse', 'HEAD').strip()

    def installed_snapshot(self):
        result = {}
        for base in [self.managed, self.home / '.local/state', self.home / '.agents',
                     self.home / '.claude', self.home / '.codex', self.home / '.config',
                     self.home / '.local/bin', self.home / 'custom one', self.home / 'custom two']:
            if not base.exists():
                continue
            for path in base.rglob('*'):
                key = str(path.relative_to(self.home))
                if path.is_symlink():
                    result[key] = ('link', os.readlink(path), path.lstat().st_mtime_ns)
                elif path.is_file():
                    result[key] = ('file', path.read_bytes(), path.stat().st_mode, path.stat().st_mtime_ns)
        return result

    def invoke(self, patch, code=0):
        script = "import sys\nfrom pathlib import Path\nsys.path.insert(0,sys.argv[1])\nfrom flights import manager as m, update as u\n" + patch
        return self.cmd(sys.executable, '-IB', '-c', script, self.managed, code=code)

    def receipt(self):
        return json.loads((self.managed / '.git/flights-install.json').read_text())

    def test_check_leaves_current_and_changed_installations_byte_exact(self):
        old = self.managed_install()
        snapshot = self.installed_snapshot()
        self.assertIn('current: ' + old['revision'], self.cmd(self.cli, 'update', '--check'))
        self.assertEqual(snapshot, self.installed_snapshot())
        revision = self.advance()
        self.assertIn('update available: ' + old['revision'] + ' -> ' + revision,
                      self.cmd(self.cli, 'update', '--check'))
        self.assertEqual(snapshot, self.installed_snapshot())
        self.assertEqual(old['revision'], self.receipt()['revision'])

    def test_links_advance_and_no_option_reinstall_uses_refresh(self):
        old = self.managed_install()
        revision = self.advance()
        result = self.bootstrap()
        self.assertIn('updated: ' + revision, result)
        self.assertIn('Restart', result)
        current = self.receipt()
        self.assertNotEqual(old['digest'], current['digest'])
        self.assertEqual(revision, current['revision'])
        for target in current['targets']:
            self.assertTrue(Path(target).samefile(self.managed / 'skills/flights'))
        self.assertEqual(current['digest'], json.loads(self.cmd(self.cli, 'version'))['digest'])
        self.assertNotIn('Restart', self.cmd(self.cli, 'update'))

    def test_custom_copies_opt_outs_and_future_receipt_fields_survive(self):
        old = self.managed_install('--presets', 'none', '--target-dir', self.home / 'custom one',
                                   '--target-dir', self.home / 'custom two', '--no-cli', '--no-guidance', '--copy')
        self.invoke("info=m.load_receipt(); info['future_policy']={'retained':True}; m.write_receipt(m.ROOT,info)")
        revision = self.advance()
        self.cmd(self.cli, 'update', '--verbose')
        current = self.receipt()
        self.assertEqual({'retained': True}, current['future_policy'])
        self.assertEqual(revision, current['revision'])
        self.assertEqual(old['targets'], current['targets'])
        self.assertEqual([], current['guidance'])
        self.assertIsNone(current['cli'])
        self.assertFalse(self.common.exists())
        self.assertFalse(self.bin.exists())
        for target in map(Path, current['targets']):
            self.assertFalse(target.is_symlink())
            copy = json.loads((target / '.flights-install.json').read_text())
            self.assertEqual(revision, copy['revision'])
            self.assertEqual(current['digest'], copy['digest'])
            self.assertEqual((self.managed / 'skills/flights/plan/intake/GUIDE.md').read_bytes(),
                             (target / 'plan/intake/GUIDE.md').read_bytes())
        self.assertTrue(list((self.home / '.local/state/flights/backups').rglob('.flights-install.json')))

    def test_current_revision_reconciles_missing_owned_targets_without_expanding(self):
        old = self.managed_install('--presets', 'codex')
        target = Path(old['targets'][0])
        target.unlink()
        guidance = Path(old['guidance'][0])
        guidance.write_text('Unrelated local instructions.\n')
        self.cmd(self.cli, 'update', '--no-guidance')
        self.assertTrue(target.is_symlink())
        self.assertEqual('Unrelated local instructions.\n', guidance.read_text())
        self.cmd(self.cli, 'update')
        self.assertTrue(guidance.read_text().startswith('Unrelated local instructions.\n'))
        self.assertEqual(1, guidance.read_text().count('flights:activation:begin'))
        self.assertFalse(self.common.exists())
        self.assertFalse((self.home / '.claude').exists())

    def test_changed_copy_is_never_replaced(self):
        old = self.managed_install('--copy')
        self.advance()
        path = Path(old['targets'][0]) / 'SKILL.md'
        path.write_text('Local instructions, not upstream.\n')
        snapshot = self.installed_snapshot()
        self.cmd(self.cli, 'update', code=2)
        # The mutation lock may update its owner record, but no enrolled bytes change.
        self.assertEqual('Local instructions, not upstream.\n', path.read_text())
        self.assertEqual(old, self.receipt())
        self.assertEqual(old['revision'], self.cmd('git', '-C', self.managed, 'rev-parse', 'HEAD').strip())
        self.assertEqual(snapshot[str(path.relative_to(self.home))],
                         self.installed_snapshot()[str(path.relative_to(self.home))])

    def test_retargeted_link_is_refused(self):
        old = self.managed_install()
        target = Path(old['targets'][0])
        target.unlink()
        target.symlink_to(self.remote / 'skills/flights')
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual(str(self.remote / 'skills/flights'), os.readlink(target))
        self.assertEqual(old, self.receipt())

    def test_wrong_origin_branch_and_detached_checkout_are_refused(self):
        old = self.managed_install()
        self.cmd('git', '-C', self.managed, 'config', 'remote.origin.url', str(self.remote))
        self.cmd(self.cli, 'update', '--check', code=2)
        self.cmd('git', '-C', self.managed, 'config', 'remote.origin.url', test_install.REMOTE)
        self.cmd('git', '-C', self.managed, 'checkout', '-qb', 'other')
        self.cmd(self.cli, 'update', code=2)
        self.cmd('git', '-C', self.managed, 'checkout', '-q', '--detach', old['revision'])
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual(old, self.receipt())

    def test_a_held_checkout_refuses_update_until_locally_abandoned(self):
        old = self.managed_install()
        self.advance()
        data = self.home / 'browser-data'
        data.mkdir()
        lock = data / 'controlled-checkout.lock'
        lock.write_text('controlled-fixture\n')
        record = self.managed / '.git/flights-browser.json'
        record.write_text(json.dumps({'paths': {'data': str(data)}}))
        self.invoke("info = m.load_receipt()\ninfo['integrations']['browser'] = {'schema': "
                    "'flights/integration-browser-v1', 'version': 'x', 'paths': "
                    "['.git/flights-browser.json'], 'ownership': {}, 'digest': 'x'}\n"
                    "m.write_receipt(m.ROOT, info)\n")
        result = self.cmd(self.cli, 'update', code=2)
        self.assertIn('a live checkout is held', result)
        self.assertEqual(old['revision'], self.receipt()['revision'])
        # Local abandonment releases the checkout.
        lock.unlink()
        self.invoke("u._refuse_held_checkout(m.ROOT, m.load_receipt())\n")

    def test_dirty_and_untracked_checkout_work_is_preserved(self):
        old = self.managed_install()
        guide = self.managed / 'skills/flights/plan/intake/GUIDE.md'
        original = guide.read_bytes()
        guide.write_bytes(original + b'\nLocal change.\n')
        self.cmd(self.cli, 'update', code=2)
        self.assertTrue(guide.read_bytes().endswith(b'Local change.\n'))
        guide.write_bytes(original)
        extra = self.managed / 'local-notes'
        extra.write_text('Keep this user work.')
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual('Keep this user work.', extra.read_text())
        self.assertEqual(old, self.receipt())

    def test_local_only_commit_and_divergence_cannot_advance(self):
        old = self.managed_install()
        path = self.managed / 'notes'
        path.write_text('Local committed work.')
        self.cmd('git', '-C', self.managed, 'add', 'notes')
        self.cmd('git', '-C', self.managed, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                 'commit', '-qm', 'local only')
        head = self.cmd('git', '-C', self.managed, 'rev-parse', 'HEAD').strip()
        self.invoke("info=m.load_receipt(); info.update(m.identity(m.ROOT)); m.write_receipt(m.ROOT,info)")
        self.cmd(self.cli, 'update', code=2)
        self.advance()
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual(head, self.cmd('git', '-C', self.managed, 'rev-parse', 'HEAD').strip())
        self.assertEqual('Local committed work.', path.read_text())
        self.assertNotEqual(old['revision'], head)

    def test_bad_receipt_cannot_enroll_an_unrelated_target(self):
        old = self.managed_install()
        unrelated = self.home / 'unrelated/flights'
        unrelated.mkdir(parents=True)
        (unrelated / 'mine').write_text('Retain me.')
        info = dict(old, targets=[str(unrelated)])
        (self.managed / '.git/flights-install.json').write_text(json.dumps(info))
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual('Retain me.', (unrelated / 'mine').read_text())
        self.assertTrue(Path(old['targets'][0]).is_symlink())

    def test_development_source_is_not_adopted(self):
        self.local('--presets', 'agents')
        self.cmd(self.bin, 'update', code=2)
        self.assertFalse(self.managed.exists())
        self.assertTrue(self.common.samefile(test_install.ROOT / 'skills/flights'))

    def test_concurrent_mutation_is_busy_but_check_never_takes_lock(self):
        self.managed_install()
        script = """with m.mutation_lock():
    import subprocess
    result=subprocess.run([str(m.ROOT/'bin/flights'),'update'],capture_output=True,text=True)
    assert result.returncode==75, result.stdout+result.stderr
    result=subprocess.run([str(m.ROOT/'bin/flights'),'update','--check'],capture_output=True,text=True)
    assert result.returncode==0, result.stdout+result.stderr
"""
        self.invoke(script)

    def test_invalid_staged_pack_and_manager_never_activate(self):
        old = self.managed_install('--copy')
        manager = self.remote / 'flights/manager.py'
        original = manager.read_text()
        manager.write_text(original + '\nthis is not Python syntax !!!\n')
        self.publish()
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual(old, self.receipt())
        manager.write_text(original)
        guide = self.remote / 'skills/flights/plan/intake/GUIDE.md'
        guide.write_text(guide.read_text() + '\n[Missing](missing.md)\n')
        self.publish()
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual(old['revision'], self.cmd('git', '-C', self.managed, 'rev-parse', 'HEAD').strip())
        self.assertEqual(old, self.receipt())

    def test_staged_launcher_must_run_the_pinned_staged_manager(self):
        old = self.managed_install()
        launcher = self.remote / 'bin/flights'
        launcher.write_text('#!/bin/sh\nexit 0\n')
        self.publish()
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual(old, self.receipt())
        self.assertEqual(old['revision'], json.loads(self.cmd(self.cli, 'version'))['revision'])

    def test_staged_manager_must_keep_interrupted_installations_blocked(self):
        old = self.managed_install()
        updater = self.remote / 'flights/update.py'
        updater.write_text(updater.read_text() + '\npending_update = lambda root=None: False\n')
        self.publish()
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual(old, self.receipt())
        self.assertEqual(old['revision'], json.loads(self.cmd(self.cli, 'version'))['revision'])

    def test_unqualified_enrollment_fails_closed(self):
        old = self.managed_install()
        self.invoke("info=m.load_receipt(); info['integrations']={'future':{'version':'1'}}; m.write_receipt(m.ROOT,info)")
        self.advance()
        self.assertIn('qualified update handler', self.cmd(self.cli, 'update', code=2))
        self.assertEqual(old['revision'], self.receipt()['revision'])
        self.assertEqual({'future': {'version': '1'}}, self.receipt()['integrations'])

    def test_failed_activation_restores_checkout_copies_and_receipt_anchor(self):
        old = self.managed_install('--copy')
        self.advance()
        script = """original=u._activate_entry
def fail(entry):
    original(entry)
    raise OSError('fixture activation failure')
u._activate_entry=fail
raise SystemExit(m.main(['update']))
"""
        self.assertIn('fixture activation failure', self.invoke(script, code=1))
        self.assertEqual(old, self.receipt())
        for target in map(Path, old['targets']):
            self.assertEqual(old['revision'], json.loads((target / '.flights-install.json').read_text())['revision'])
        self.cmd(self.cli, 'update', '--check')
        self.cmd(self.cli, 'update')
        self.assertNotEqual(old['revision'], self.receipt()['revision'])

    def test_interruption_blocks_execution_until_durable_recovery(self):
        old = self.managed_install('--copy')
        revision = self.advance()
        script = """original=u._activate_entry
def stop(entry):
    original(entry)
    os=__import__('os'); os._exit(91)
u._activate_entry=stop
raise SystemExit(m.main(['update']))
"""
        self.invoke(script, code=91)
        self.assertEqual(revision, self.cmd('git', '-C', self.managed, 'rev-parse', 'HEAD').strip())
        self.assertIn('interrupted update', self.cmd(self.cli, 'version', code=2))
        self.cmd(self.cli, 'update', '--check', code=2)
        self.assertIn('Recovered', self.cmd(self.cli, 'update'))
        self.assertEqual(old, self.receipt())
        self.assertEqual(old['revision'], json.loads(self.cmd(self.cli, 'version'))['revision'])
        for target in map(Path, old['targets']):
            self.assertEqual(old['revision'], json.loads((target / '.flights-install.json').read_text())['revision'])
        self.cmd(self.cli, 'update')
        self.assertEqual(revision, self.receipt()['revision'])

    def test_abandoned_launcher_probe_does_not_mask_success(self):
        self.managed_install()
        self.invoke("(u._directory(m.ROOT)/'tool-probe-abandoned').mkdir(parents=True)")
        revision = self.advance()
        self.assertIn('Restart', self.cmd(self.cli, 'update'))
        self.assertEqual(revision, self.receipt()['revision'])

    def test_death_mid_fast_forward_never_partially_replaces_running_tools(self):
        old = self.managed_install()
        target = self.advance()
        self.invoke("""original = u._git
def cut(path, *args):
    if args[0] == 'merge':
        (path / 'skills/flights/plan/intake/GUIDE.md').unlink()
        (path / 'bin/flights').write_bytes(b'')
        (path / '.git/index.lock').touch()
        __import__('os')._exit(91)
    return original(path, *args)
u._git = cut
raise SystemExit(m.main(['update']))
""", code=91)
        self.assertEqual(old['revision'], json.loads(self.cmd(self.cli, 'version'))['revision'])
        self.assertTrue((self.common / 'plan/intake/GUIDE.md').is_file())
        self.cmd(self.cli, 'update')
        self.assertEqual(target, self.receipt()['revision'])

    def test_interruption_before_live_fetch_recovers_without_candidate_objects(self):
        old = self.managed_install('--copy')
        self.advance()
        script = """def stop(*args):
    __import__('os')._exit(91)
u._prepare_entry=stop
raise SystemExit(m.main(['update']))
"""
        self.invoke(script, code=91)
        self.assertEqual(old['revision'], self.cmd('git', '-C', self.managed, 'rev-parse', 'HEAD').strip())
        self.assertIn('Recovered', self.cmd(self.cli, 'update'))
        self.assertEqual(old, self.receipt())
        self.cmd(self.cli, 'update')

    def test_interruption_between_backup_and_replacement_restores_missing_copy(self):
        old = self.managed_install('--copy')
        self.advance()
        target = Path(old['targets'][0])
        script = """original=u.os.replace
def stop(source,destination):
    original(source,destination)
    if str(source)==m.load_receipt()['targets'][0]:
        __import__('os')._exit(91)
u.os.replace=stop
raise SystemExit(m.main(['update']))
"""
        self.invoke(script, code=91)
        self.assertFalse(target.exists())
        self.assertIn('Recovered', self.cmd(self.cli, 'update'))
        self.assertEqual(old['revision'], json.loads((target / '.flights-install.json').read_text())['revision'])
        self.assertEqual(old, self.receipt())

    def test_copy_edited_while_staging_is_preserved_without_switching_checkout(self):
        old = self.managed_install('--copy')
        self.advance()
        target = Path(old['targets'][0]) / 'SKILL.md'
        script = """original=u._stage
def edit(*args):
    candidate=original(*args)
    target=Path(m.load_receipt()['targets'][0])/'SKILL.md'
    target.write_text('Concurrent user edit.')
    return candidate
u._stage=edit
raise SystemExit(m.main(['update']))
"""
        self.invoke(script, code=2)
        self.assertEqual('Concurrent user edit.', target.read_text())
        self.assertEqual(old, self.receipt())
        self.assertEqual(old['revision'], self.cmd('git', '-C', self.managed, 'rev-parse', 'HEAD').strip())

    def test_interrupted_receipt_anchor_write_is_recoverable(self):
        old = self.managed_install('--copy')
        self.advance()
        script = """def stop(root,info):
    m.save(root/m.MANAGED,info)
    __import__('os')._exit(91)
m.write_receipt=stop
raise SystemExit(m.main(['update']))
"""
        self.invoke(script, code=91)
        self.assertNotEqual(old['revision'], self.receipt()['revision'])
        self.assertIn('Recovered', self.cmd(self.cli, 'update'))
        self.assertEqual(old, self.receipt())
        self.cmd(self.cli, 'update', '--check')

    def test_outside_edit_during_interruption_is_retained_until_operator_moves_it(self):
        old = self.managed_install('--copy')
        self.advance()
        script = """original=u._activate_entry
def stop(entry):
    original(entry)
    __import__('os')._exit(91)
u._activate_entry=stop
raise SystemExit(m.main(['update']))
"""
        self.invoke(script, code=91)
        target = Path(old['targets'][0])
        outside = target / 'outside-work'
        outside.write_text('Do not discard this edit.')
        self.cmd(self.cli, 'update', code=2)
        self.assertEqual('Do not discard this edit.', outside.read_text())
        outside.rename(self.home / 'preserved-work')
        self.cmd(self.cli, 'update')
        self.assertEqual(old, self.receipt())
        self.assertEqual('Do not discard this edit.', (self.home / 'preserved-work').read_text())


if __name__ == '__main__':
    unittest.main()
