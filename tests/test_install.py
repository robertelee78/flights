import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REMOTE = 'https://github.com/robertelee78/flights.git'


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.env = {'HOME': str(self.home), 'PATH': os.environ['PATH'],
                    'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0'}
        self.bin = self.home/'.local/bin/flights'
        self.managed = self.home/'.local/share/flights'
        self.common = self.home/'.agents/skills/flights'

    def cmd(self, *args, stdin=None, code=0):
        p = subprocess.run(args, cwd=self.home, env=self.env, input=stdin,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(code, p.returncode, p.stderr + p.stdout)
        return p.stdout + p.stderr

    def local(self, *args, code=0):
        return self.cmd('/bin/bash', ROOT/'install.sh', '--source', ROOT, *args, code=code)

    def origin(self):
        # Exercise the real clone over a private Git transport mapping, without network.
        self.remote = self.home/'upstream'
        self.cmd('git', 'init', '-q', '-b', 'main', self.remote)
        for name in ['bin','skills','scripts','flights']:
            shutil.copytree(ROOT/name, self.remote/name, ignore=shutil.ignore_patterns('__pycache__'))
        for name in ['native','host','browser']:
            if (ROOT/name).is_dir():
                shutil.copytree(ROOT/name, self.remote/name)
        shutil.copy2(ROOT/'install.sh', self.remote/'install.sh')
        self.publish()
        self.cmd('git', 'config', '--global', f'url.{self.remote}.insteadOf', REMOTE)

    def publish(self):
        self.cmd('git', '-C', self.remote, 'add', '.')
        self.cmd('git', '-C', self.remote, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')

    def bootstrap(self, *args, code=0):
        return self.cmd('/bin/bash', '-s', '--', *args, stdin=(ROOT/'install.sh').read_text(), code=code)

    def test_managed(self):
        self.origin()
        self.bootstrap()
        info = json.loads(self.cmd(self.bin,'version'))
        self.assertEqual(str(self.managed), info['source'])
        self.assertFalse(info['dirty'])
        for folder in ['.agents', '.claude', '.codex', '.config/opencode']:
            self.assertTrue((self.home/folder/'skills/flights').samefile(self.managed/'skills/flights'))
        self.assertNotIn('Restart',self.bootstrap())
        self.assertEqual(1,(self.home/'.claude/CLAUDE.md').read_text().count('flights:activation:begin'))

    def test_conflict_preflight_backup(self):
        target = self.home/'z target/flights'
        target.mkdir(parents=True)
        (target/'mine').write_text('preserved')
        self.local('--target-dir', target.parent, code=2)
        self.assertFalse(self.common.exists())
        self.assertFalse(self.bin.exists())
        self.local('--target-dir', target.parent, '--replace')
        self.assertTrue(target.is_symlink())
        self.assertEqual(['preserved'], [p.read_text() for p in (self.home/'.local/state').rglob('mine')])

    def test_custom_copy_and_opt_out(self):
        opts = ['--presets','none','--target-dir',self.home/'space target','--no-cli','--copy']
        self.local(*opts)
        self.assertNotIn('Restart', self.local(*opts))
        target = self.home/'space target/flights'
        self.assertFalse(target.is_symlink())
        self.assertTrue((target/'plan/intake/GUIDE.md').is_file())
        self.assertEqual('copy',json.loads((target/'.flights-install.json').read_text())['mode'])
        self.assertFalse(self.bin.exists())
        self.assertFalse(self.common.exists())
        (target/'SKILL.md').write_text('edited')
        self.local(*opts,code=2)
        self.assertEqual('edited',(target/'SKILL.md').read_text())

    def test_guidance_and_invalid_targets(self):
        self.local('--presets', 'none',code=2)
        self.local('--presets', 'unknown',code=2)
        file = self.home/'.codex/AGENTS.md'
        file.parent.mkdir()
        file.write_bytes(b'custom\r\n')
        file.chmod(0o600)
        self.local('--presets','codex, claude','--no-guidance')
        self.assertFalse((self.home/'.claude/CLAUDE.md').exists())
        self.assertEqual(file.read_bytes(),b'custom\r\n')
        self.local('--presets','codex')
        self.assertTrue(file.read_bytes().startswith(b'custom\r\n<!-- flights:activation:begin -->\r\n'))
        self.assertEqual(file.stat().st_mode & 0o777,0o600)
        file.write_text('<!-- flights:activation:begin -->')
        self.local('--presets','codex',code=2)
