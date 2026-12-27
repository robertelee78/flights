import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from flights import browser_setup as browser
from flights import manager


class BrowserSetup(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='flights-browser-unit-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_download_refuses_wrong_hash_without_retaining_artifact(self):
        payload = b'not the approved browser'
        artifact = {'url': 'https://cdn.playwright.dev/example.zip', 'filename': 'example.zip',
                    'size': len(payload), 'sha256': hashlib.sha256(b'approved').hexdigest()}
        response = io.BytesIO(payload)
        response.url = artifact['url']
        with patch('urllib.request.urlopen', return_value=response):
            with self.assertRaisesRegex(manager.Refusal, 'hash mismatch'):
                browser._download(artifact, self.root / 'example.zip')
        self.assertFalse((self.root / 'example.zip').exists())

    def test_download_refuses_oversize_and_unapproved_sources(self):
        artifact = {'url': 'https://cdn.playwright.dev/example.zip', 'filename': 'example.zip',
                    'size': 1, 'sha256': 'a' * 64}
        response = io.BytesIO(b'oversize')
        response.url = artifact['url']
        with patch('urllib.request.urlopen', return_value=response):
            with self.assertRaisesRegex(manager.Refusal, 'size mismatch'):
                browser._download(artifact, self.root / 'example.zip')
        self.assertFalse((self.root / 'example.zip').exists())
        for url in ('http://cdn.playwright.dev/example.zip', 'https://example.com/example.zip'):
            with self.subTest(url=url), self.assertRaisesRegex(manager.Refusal, 'Unapproved'):
                browser._download(dict(artifact, url=url), self.root / 'example.zip')

    def test_extract_refuses_parent_escape_and_escaping_link(self):
        archive = self.root / 'browser.zip'
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('../outside', b'bad')
        with self.assertRaisesRegex(manager.Refusal, 'Unsafe path'):
            browser._extract(archive, self.root / 'extract')
        with zipfile.ZipFile(archive, 'w') as bundle:
            item = zipfile.ZipInfo('link')
            item.external_attr = 0o120777 << 16
            bundle.writestr(item, '../../outside')
        with self.assertRaisesRegex(manager.Refusal, 'Unsafe link'):
            browser._extract(archive, self.root / 'extract')
        self.assertFalse((self.root / 'outside').exists())

    def owned(self, name='a'):
        runtime = self.root / 'versions' / (name * 24)
        runtime.mkdir(parents=True)
        (runtime / 'browser').write_bytes(b'pinned')
        native = runtime / 'home/NativeMessagingHosts/com.flights.concierge.json'
        native.parent.mkdir(parents=True)
        native.write_text('{}')
        owner = {'runtime': str(runtime), 'native_manifest': str(native),
                 'manifest_hash': browser._hash(native), 'tree': browser._tree(runtime)}
        manager.save(runtime / 'owner.json', owner)
        return runtime, {'runtime': str(runtime), 'owner': browser._hash(runtime / 'owner.json')}

    def registration(self, root, record):
        for key, filename in (('native_manifest', 'com.flights.concierge.json'),
                              ('host_launcher', 'browser-host'), ('profile_owner', 'profile-owner.json')):
            path = self.root / 'shared' / filename
            path.parent.mkdir(exist_ok=True)
            if not path.exists():
                path.write_text('{}')
            record['paths'][key] = str(path)
        record['shared'] = {record['paths'][key]: browser._hash(record['paths'][key])
                            for key in ('native_manifest', 'host_launcher', 'profile_owner')}
        manager.save(root / browser.RECORD, record)
        return {'schema': browser.SCHEMA, 'paths': [browser.RECORD],
                'ownership': {browser.RECORD: browser._hash(root / browser.RECORD)},
                'digest': browser._digest(record)}

    def test_changed_runtime_refuses_owned_removal(self):
        runtime, receipt = self.owned()
        browser._owned_runtime(receipt)
        (runtime / 'browser').write_bytes(b'altered')
        with self.assertRaisesRegex(manager.Refusal, 'content changed'):
            browser._owned_runtime(receipt)
        self.assertTrue(runtime.exists())

    def test_remove_preserves_profile_and_private_data_and_refuses_open_browser(self):
        runtime, entry = self.owned()
        profile, data = self.root / 'profiles/interactive', self.root / 'data'
        profile.mkdir(parents=True)
        data.mkdir()
        (profile / 'state').write_text('browser-owned')
        (data / 'state').write_text('private')
        record = {'schema': 'flights/browser-registration-v1', 'runtimes': [entry],
                  'paths': {'runtime': str(runtime), 'profile': str(profile), 'data': str(data)}}
        receipt = self.registration(self.root, record)
        preview = browser.removal_preview(self.root, receipt)
        self.assertEqual([str(profile), str(data)], preview['retain'])
        manifest = Path(record['paths']['native_manifest'])
        original = manifest.read_bytes()
        manifest.write_text('{"path":"unowned"}')
        with self.assertRaisesRegex(manager.Refusal, 'registration changed'):
            browser.remove(self.root, receipt)
        manifest.write_bytes(original)
        (profile / 'SingletonLock').symlink_to('synthetic-active-browser')
        with self.assertRaises(manager.Busy):
            browser.remove(self.root, receipt)
        self.assertTrue(runtime.exists())
        (profile / 'SingletonLock').unlink()
        browser.remove(self.root, receipt)
        self.assertFalse(runtime.exists())
        self.assertFalse((self.root / browser.RECORD).exists())
        self.assertEqual('browser-owned', (profile / 'state').read_text())
        self.assertEqual('private', (data / 'state').read_text())

    def test_discard_update_removes_only_new_owned_runtime(self):
        previous_runtime, previous_entry = self.owned('a')
        candidate_runtime, candidate_entry = self.owned('b')
        installed, stage = self.root / 'installed', self.root / 'stage'
        def registration(root, entries, runtime):
            record = {'schema': 'flights/browser-registration-v1',
                      'install_root': str(installed), 'runtimes': entries,
                      'paths': {'runtime': str(runtime), 'profile': str(self.root / 'profiles/interactive')}}
            return self.registration(root, record)
        previous = registration(installed, [previous_entry], previous_runtime)
        candidate = registration(stage, [previous_entry, candidate_entry], candidate_runtime)
        self.assertEqual([str(candidate_runtime)], browser.discard_update(stage, candidate, previous))
        self.assertTrue(previous_runtime.exists())
        self.assertFalse(candidate_runtime.exists())
        browser._record(installed, previous)

    def test_environment_does_not_inherit_personal_browser_or_secrets(self):
        with patch.dict(os.environ, {'HOME': '/personal', 'OPENAI_API_KEY': 'private', 'PYTHONPATH': '/untrusted'}):
            env = browser.launch_environment({'home': str(self.root)})
        self.assertEqual(str(self.root), env['HOME'])
        self.assertNotIn('OPENAI_API_KEY', env)
        self.assertNotIn('PYTHONPATH', env)

    def test_unsupported_platform_and_python_fail_closed(self):
        directory = self.root / 'browser'
        directory.mkdir()
        lock = {'schema': 'flights/browser-lock-v1', 'platform': 'darwin-arm64', 'python': ['3.12']}
        (directory / 'lock.json').write_text(json.dumps(lock))
        with patch.object(browser.sys, 'platform', 'linux'):
            with self.assertRaisesRegex(manager.Refusal, 'supported CPython'):
                browser._lock(self.root)
        with patch.object(browser.sys, 'platform', 'darwin'), patch.object(browser.platform, 'machine', return_value='arm64'), patch.object(browser.sys, 'version_info', (3, 99)):
            with self.assertRaisesRegex(manager.Refusal, 'supported CPython'):
                browser._lock(self.root)

    def test_preview_refuses_unowned_registration_before_provisioning(self):
        registration = self.root / browser.RECORD
        registration.parent.mkdir()
        registration.write_text('unowned')
        with self.assertRaisesRegex(manager.Refusal, 'Unowned browser registration'):
            browser.preview(self.root, None)
        self.assertEqual('unowned', registration.read_text())

    def test_update_cannot_enroll_browser(self):
        with self.assertRaisesRegex(manager.Refusal, 'opted-out'):
            browser.update(self.root, None)


if __name__ == '__main__':
    unittest.main()
