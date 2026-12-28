"""Explicitly enrolled, hash-pinned browser runtime; no personal browser access."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import urllib.parse
import urllib.request
import venv
import zipfile

from flights import manager

SCHEMA = 'flights/integration-browser-v1'
RECORD = '.git/flights-browser.json'
HOST = 'com.flights.concierge'
REMEDY = 'Run flights setup browser; reload the dedicated browser extension.'


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _lock(root):
    lock = json.loads((root / 'browser/lock.json').read_text())
    if (lock.get('schema') != 'flights/browser-lock-v1' or lock.get('platform') != 'darwin-arm64'
            or sys.platform != 'darwin' or platform.machine() != 'arm64'
            or platform.python_implementation() != 'CPython'
            or '{}.{}'.format(*sys.version_info[:2]) not in lock.get('python', [])):
        raise manager.Refusal('Pinned browser requires macOS arm64 and a supported CPython (see browser/lock.json).')
    return lock


def _base(root):
    base = manager.configured('XDG_DATA_HOME', Path.home() / '.local/share') / 'flights-browser'
    if base.resolve() != base or root == base or root in base.parents:
        raise manager.Refusal('Browser runtime must be outside the repository, without linked parents.')
    return base


def _assets(root):
    files = [root / 'browser/lock.json', root / 'native/browser-host']
    files += sorted((root / 'browser/extension').rglob('*'))
    files += sorted((root / 'flights').glob('*.py'))
    files += sorted((root / 'native').glob('*.swift'))
    result = {}
    for path in files:
        if path.is_symlink() or path.resolve() != path:
            raise manager.Refusal('Linked browser integration asset refused.')
        if path.is_file():
            result[path.relative_to(root).as_posix()] = _hash(path)
    manifest = json.loads((root / 'browser/extension/manifest.json').read_text())
    key = base64.b64decode(manifest['key'], validate=True)
    extension_id = ''.join(chr(ord('a') + int(c, 16)) for c in hashlib.sha256(key).hexdigest()[:32])
    return result, manifest['version'], extension_id


def _selected(lock):
    abi = 'cp{}{}'.format(*sys.version_info[:2])
    return [a for a in lock['wheels'] if a['name'] != 'greenlet' or ('-' + abi + '-' + abi + '-') in a['filename']]


def _layout(root, lock, runtime, base):
    home = runtime / 'home'
    return {k: str(v) for k, v in {
        'runtime': runtime, 'python': runtime / 'env/bin/python',
        'chromium': runtime / 'chromium' / lock['chromium']['executable'],
        'home': home, 'profile': base / 'profiles/interactive',
        'extension': runtime / 'extension', 'data': base / 'data',
        'native_manifest': base / 'profiles/interactive/NativeMessagingHosts' / (HOST + '.json'),
        'host_launcher': base / 'browser-host',
        'profile_owner': base / 'profiles/interactive/.flights-profile.json',
    }.items()}


def paths(root, receipt=None):
    """Return managed paths; a supplied receipt is verified before returning them."""
    root = Path(root).resolve()
    if receipt is not None:
        return dict(_record(root, receipt)['paths'])
    return dict(_plan(root, None)['paths'])


def launch_environment(values):
    """Keep the browser and its native-host lookup out of the personal HOME."""
    home = Path(values['home'])
    return {'HOME': str(home), 'CFFIXED_USER_HOME': str(home), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin',
            'TMPDIR': str(home / 'tmp'), 'LANG': 'en_US.UTF-8',
            'XDG_CONFIG_HOME': str(home / 'config'), 'XDG_CACHE_HOME': str(home / 'cache'),
            'XDG_DATA_HOME': str(home / 'data'), 'PYTHONDONTWRITEBYTECODE': '1'}


def _plan(root, previous):
    if previous is None and os.path.lexists(root / RECORD):
        raise manager.Refusal('Unowned browser registration already exists.')
    lock = _lock(root)
    assets, extension_version, extension_id = _assets(root)
    base = _base(root)
    install_root = str(root)
    state_home = str(manager.state_dir().parent)
    if previous is not None:
        old = _record(root, previous)
        install_root = old['install_root']
        state_home = old['state_home']
        if Path(old['paths']['runtime']).parent != base / 'versions':
            raise manager.Refusal('Browser runtime home changed; restore its enrolled location.')
    identity = {'lock': _digest(lock), 'assets': assets, 'python': _hash(Path(sys.executable).resolve()),
                'python_version': platform.python_version(), 'install_root': install_root}
    # Engine-only updates requalify metadata without copying the same browser.
    runtime_identity = dict(identity, assets={name: value for name, value in assets.items()
                                             if not name.startswith('flights/')})
    runtime = base / 'versions' / _digest(runtime_identity)[:24]
    return {'component': 'browser', 'identity': identity, 'paths': _layout(root, lock, runtime, base),
            'extension_id': extension_id, 'extension_version': extension_version,
            'playwright': lock['playwright'], 'chromium': lock['chromium']['version'],
            'install_root': install_root, 'state_home': state_home,
            'private_root': str(Path.home() / 'Library/Application Support/flights'),
            'scope': 'Dedicated browser HOME and profile only; no personal Chrome settings. '
                     'Downloads pinned public assets; no airline access. Browser profile and private data survive removal.'}


def _shared(plan):
    values = plan['paths']
    launcher = ('#!/bin/sh\nexec /usr/bin/env XDG_STATE_HOME=' + shlex.quote(plan['state_home'])
                + ' XDG_DATA_HOME=' + shlex.quote(str(Path(values['runtime']).parent.parent.parent)) + ' '
                + shlex.quote(str(Path(sys.executable).resolve())) + ' -I -B '
                + shlex.quote(str(Path(plan['install_root']) / 'native/browser-host')) + ' '
                + shlex.quote(plan['install_root']) + ' ' + shlex.quote(values['data']) + ' \"$@\"\n')
    manifest = {'name': HOST, 'description': 'Flights dedicated browser broker',
                'path': values['host_launcher'], 'type': 'stdio',
                'allowed_origins': ['chrome-extension://' + plan['extension_id'] + '/']}
    marker = {'schema': 'flights/browser-profile-v1', 'install_root': plan['install_root'],
              'profile': values['profile']}
    return {values['host_launcher']: launcher.encode(),
            values['native_manifest']: (_json(manifest) + '\n').encode(),
            values['profile_owner']: (_json(marker) + '\n').encode()}


def preview(root, previous):
    plan = _plan(Path(root).resolve(), previous)
    if os.path.lexists(Path(plan['paths']['profile']) / 'SingletonLock'):
        raise manager.Busy('Close the dedicated browser before setup or update.')
    shared = _shared(plan)
    for name, content in shared.items():
        path = Path(name)
        if previous is not None:
            if path.read_bytes() != content:
                raise manager.Refusal('Browser native registration requires explicit removal and reenrollment.')
        elif os.path.lexists(path):
            if name != plan['paths']['profile_owner'] or path.is_symlink() or path.read_bytes() != content:
                raise manager.Refusal('Unowned dedicated browser registration already exists.')
    profile = Path(plan['paths']['profile'])
    marker = Path(plan['paths']['profile_owner'])
    if previous is None and profile.exists() and not marker.exists() and any(p.is_file() or p.is_symlink() for p in profile.rglob('*')):
        raise manager.Refusal('Existing browser profile has no matching ownership marker.')
    return plan


def _download(artifact, destination):
    url = urllib.parse.urlsplit(artifact['url'])
    if (url.scheme != 'https' or url.hostname not in {'files.pythonhosted.org', 'cdn.playwright.dev'}
            or url.username or url.password or url.query or url.fragment
            or Path(artifact['filename']).name != artifact['filename']
            or not re.fullmatch('[a-f0-9]{64}', artifact['sha256'])):
        raise manager.Refusal('Unapproved browser artifact source or hash.')
    digest = hashlib.sha256()
    size = 0
    try:
        with urllib.request.urlopen(artifact['url'], timeout=60) as source, destination.open('xb') as target:
            if urllib.parse.urlsplit(source.url).scheme != 'https':
                raise manager.Refusal('Browser artifact redirected off HTTPS.')
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                size += len(chunk)
                if size > artifact['size']:
                    raise manager.Refusal('Browser artifact size mismatch.')
                digest.update(chunk)
                target.write(chunk)
        if size != artifact['size'] or digest.hexdigest() != artifact['sha256']:
            raise manager.Refusal('Browser artifact hash mismatch; nothing activated.')
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def _extract(archive, destination):
    """Preserve executable modes and internal framework links, never escaping links."""
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            path = destination / item.filename
            if Path(item.filename).is_absolute() or '..' in Path(item.filename).parts:
                raise manager.Refusal('Unsafe path in browser archive.')
            mode = item.external_attr >> 16
            if stat.S_ISLNK(mode):
                target = bundle.read(item).decode()
                resolved = (path.parent / target).resolve()
                if Path(target).is_absolute() or destination.resolve() not in resolved.parents:
                    raise manager.Refusal('Unsafe link in browser archive.')
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(target)
            elif item.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                # An earlier archive entry must not turn an ancestor into a link.
                if path.resolve() != path.absolute():
                    raise manager.Refusal('Archive file traverses a link.')
                path.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(item) as source, path.open('xb') as target:
                    shutil.copyfileobj(source, target, 1024 * 1024)
                path.chmod((mode & 0o755) or 0o644)


def _tree(runtime):
    digest = hashlib.sha256()
    for path in sorted(runtime.rglob('*')):
        relative = path.relative_to(runtime)
        if relative.parts[0] == 'home' or relative == Path('owner.json'):
            continue
        digest.update(relative.as_posix().encode() + b'\0')
        if path.is_symlink():
            digest.update(b'L' + os.fsencode(os.readlink(path)))
        elif path.is_file():
            digest.update(b'F' + bytes.fromhex(_hash(path)))
        else:
            digest.update(b'D')
        digest.update(str(stat.S_IMODE(path.lstat().st_mode)).encode() + b'\0')
    return digest.hexdigest()


def _run(command, env):
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise manager.Refusal('Pinned browser qualification failed to execute.') from exc
    if result.returncode:
        raise manager.Refusal('Pinned browser qualification failed: ' + result.stderr[-1500:])
    return result.stdout.strip()


def _qualify(values, lock):
    env = launch_environment(values)
    observed = _run([values['python'], '-I', '-B', '-c',
                     'import importlib.metadata,json; from playwright.sync_api import sync_playwright; '
                     'print(json.dumps({n:importlib.metadata.version(n) for n in '
                     '["playwright","greenlet","pyee","typing_extensions"]}))'], env)
    versions = json.loads(observed)
    if versions != {a['name']: a['version'] for a in _selected(lock)}:
        raise manager.Refusal('Installed Playwright dependencies differ from pinned versions.')
    version = _run([values['chromium'], '--version'], env)
    if version.split()[-1] != lock['chromium']['version']:
        raise manager.Refusal('Actual Chromium version differs from the pinned artifact.')
    return {'dependencies': versions, 'browser': version}


def _owned_runtime(entry):
    runtime = Path(entry['runtime'])
    if runtime.resolve() != runtime or not runtime.is_dir():
        raise manager.Refusal('Owned browser runtime missing or linked.')
    owner = runtime / 'owner.json'
    if owner.is_symlink() or _hash(owner) != entry['owner']:
        raise manager.Refusal('Browser runtime ownership changed; refusing mutation.')
    record = json.loads(owner.read_text())
    if record.get('runtime') != str(runtime) or record.get('tree') != _tree(runtime):
        raise manager.Refusal('Browser runtime content changed; refusing use or removal.')
    return record


def _record(root, receipt):
    if (not isinstance(receipt, dict) or receipt.get('schema') != SCHEMA
            or receipt.get('paths') != [RECORD] or set(receipt.get('ownership', {})) != {RECORD}):
        raise manager.Refusal('Invalid browser integration receipt.')
    path = root / RECORD
    if path.resolve() != path or _hash(path) != receipt['ownership'][RECORD]:
        raise manager.Refusal('Browser registration ownership changed.')
    record = json.loads(path.read_text())
    if record.get('schema') != 'flights/browser-registration-v1' or receipt.get('digest') != _digest(record):
        raise manager.Refusal('Browser registration and receipt differ.')
    base = Path(record['paths']['runtime']).parent.parent
    for entry in record['runtimes']:
        runtime = Path(entry['runtime'])
        if runtime.parent != base / 'versions' or not re.fullmatch('[a-f0-9]{24}', runtime.name):
            raise manager.Refusal('Browser ownership path escapes its versions directory.')
        _owned_runtime(entry)
    expected_shared = {record['paths'][key] for key in ('native_manifest', 'host_launcher', 'profile_owner')}
    if set(record.get('shared', {})) != expected_shared:
        raise manager.Refusal('Invalid dedicated browser registration ownership.')
    for name, digest in record['shared'].items():
        path = Path(name)
        if path.resolve() != path or _hash(path) != digest:
            raise manager.Refusal('Dedicated native registration changed; refusing mutation.')
    return record


def setup(root, previous):
    root = Path(root).resolve()
    plan = preview(root, previous)
    lock = _lock(root)
    old = _record(root, previous) if previous is not None else None
    registration = root / RECORD
    values = plan['paths']
    runtime = Path(values['runtime'])
    retained = list(old['runtimes']) if old else []
    found = next((entry for entry in retained if entry['runtime'] == str(runtime)), None)
    if found is None:
        if os.path.lexists(runtime):
            raise manager.Refusal('Unowned browser runtime already exists.')
        base = runtime.parent.parent
        for directory in (base, runtime.parent, base / 'profiles', base / 'data'):
            if directory.exists():
                if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
                    raise manager.Refusal('Browser-owned directory is not private: ' + str(directory))
            else:
                directory.mkdir(parents=True, mode=0o700)
        runtime.mkdir(mode=0o700)
        try:
            for name in ('home', 'home/tmp', 'artifacts'):
                (runtime / name).mkdir(parents=True, exist_ok=True, mode=0o700)
            selected = _selected(lock)
            for artifact in selected + [lock['chromium']]:
                _download(artifact, runtime / 'artifacts' / artifact['filename'])
            venv.EnvBuilder(with_pip=True).create(runtime / 'env')
            requirements = runtime / 'requirements.txt'
            requirements.write_text(''.join('{} --hash=sha256:{}\n'.format(runtime / 'artifacts' / a['filename'], a['sha256']) for a in selected))
            env = launch_environment(values)
            _run([values['python'], '-I', '-B', '-m', 'pip', 'install', '--no-index', '--no-deps',
                  '--no-compile', '--require-hashes', '--disable-pip-version-check', '-r', str(requirements)], env)
            _extract(runtime / 'artifacts' / lock['chromium']['filename'], runtime / 'chromium')
            shutil.copytree(root / 'browser/extension', values['extension'])
            proof = _qualify(values, lock)
            owner = {'schema': 'flights/browser-runtime-v1', 'runtime': str(runtime),
                     'tree': _tree(runtime), 'proof': proof}
            manager.save(runtime / 'owner.json', owner)
            retained.append({'runtime': str(runtime), 'owner': _hash(runtime / 'owner.json')})
        except BaseException:
            shutil.rmtree(runtime)
            raise
    else:
        _owned_runtime(found)
        _qualify(values, lock)
    # Registration is stable across staged updates; no browser account data is read.
    shared = _shared(plan)
    if old is None:
        for directory in (Path(values['profile']), Path(values['native_manifest']).parent):
            if not directory.exists():
                directory.mkdir(parents=True, mode=0o700)
            if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
                raise manager.Refusal('Dedicated browser profile directory is not private.')
        for name, content in shared.items():
            path = Path(name)
            if not os.path.lexists(path):
                manager.atomic(path, content)
                path.chmod(0o700 if name == values['host_launcher'] else 0o600)
    ownership = {name: _hash(name) for name in shared}
    record = dict(plan, schema='flights/browser-registration-v1', runtimes=retained, shared=ownership)
    manager.save(registration, record)
    registration.chmod(0o600)
    return {'schema': SCHEMA, 'version': lock['playwright'], 'paths': [RECORD],
            'ownership': {RECORD: _hash(registration)}, 'digest': _digest(record),
            'mode': 'controlled-and-attended-public', 'runtime': str(runtime), 'install_root': plan['install_root']}


def update(root, previous):
    """Stage a replacement without changing the previous runtime or its registration."""
    if previous is None:
        raise manager.Refusal('Browser update cannot enroll an opted-out integration.')
    return setup(root, previous)


def discard_update(stage, candidate, previous):
    """Discard only new owned runtime versions while the previous receipt is active."""
    stage = Path(stage).resolve()
    record = _record(stage, candidate)
    installed = Path(record['install_root'])
    if installed == stage or previous is None:
        raise manager.Refusal('Browser update discard requires a separate stage and active previous receipt.')
    old = _record(installed, previous)
    retained = {entry['runtime']: entry for entry in old['runtimes']}
    if os.path.lexists(Path(record['paths']['profile']) / 'SingletonLock'):
        raise manager.Busy('Close the dedicated browser before discarding its staged update.')
    discard = []
    for entry in record['runtimes']:
        if entry['runtime'] in retained:
            if entry != retained[entry['runtime']]:
                raise manager.Refusal('Staged update changed previous runtime ownership.')
        else:
            _owned_runtime(entry)
            discard.append(entry['runtime'])
    for runtime in discard:
        shutil.rmtree(runtime)
    return discard


def check(root, receipt):
    try:
        root = Path(root).resolve()
        record = _record(root, receipt)
        expected = _plan(root, receipt)
        if receipt.get('version') != expected['playwright']:
            raise manager.Refusal('Browser integration version differs from its pinned runtime.')
        if any(record[key] != expected[key] for key in ('identity', 'paths', 'extension_id', 'extension_version')):
            raise manager.Refusal('Browser, extension, Python or broker revision drifted.')
        _qualify(record['paths'], _lock(root))
        cause, ok = 'Pinned browser verified. Public reads require confirmation. No live checkout is qualified.', True
    except (manager.Refusal, OSError, ValueError, KeyError, TypeError) as exc:
        cause, ok = str(exc), False
    return [{'capability': 'browser', 'ok': ok, 'cause': cause, 'remedy': '' if ok else REMEDY, 'optional': False}]


def removal_preview(root, receipt):
    record = _record(Path(root).resolve(), receipt)
    return {'registration': RECORD, 'remove_runtimes': [entry['runtime'] for entry in record['runtimes']],
            'remove_registration': [record['paths']['native_manifest'], record['paths']['host_launcher']],
            'retain': [record['paths']['profile'], record['paths']['data']],
            'scope': 'Close the dedicated browser first. Personal Chrome is untouched; private data and profile retained.'}


def remove(root, receipt):
    root = Path(root).resolve()
    record = _record(root, receipt)
    profile = Path(record['paths']['profile'])
    if os.path.lexists(profile / 'SingletonLock'):
        raise manager.Busy('Close the dedicated browser before removal.')
    for entry in record['runtimes']:
        _owned_runtime(entry)
    for entry in record['runtimes']:
        shutil.rmtree(entry['runtime'])
    for key in ('native_manifest', 'host_launcher'):
        Path(record['paths'][key]).unlink()
    (root / RECORD).unlink()
