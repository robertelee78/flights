"""Opt-in, per-user macOS clock; no site access, daemon, or private alert text.

Lifecycle callers own confirmation and the manager mutation lock. Updates only
validate the copied registration: the live job always names the canonical root.
The hourly clock does not promise wake from sleep, an unlocked session, source
availability, or delivery. The watch ledger owns cadence and catch-up.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import uuid

from flights import manager

SCHEMA = 'flights/integration-scheduler-v1'
RECORD = '.git/flights-scheduler.json'
LABEL = 'com.flights.concierge.tick'
VERSION = '1'
INTERVAL = 3600
REMEDY = 'Run flights setup scheduler to review repair; no watch is enrolled by setup.'


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def _encoded(record):
    return (json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def _directory(path, missing=False, user_owned=True):
    """Reject links and writable/foreign ancestors; allow root-owned sticky /tmp."""
    if not path.is_absolute() or '..' in path.parts:
        raise manager.Refusal('Scheduler path must be canonical and absolute.')
    for directory in reversed((path, *path.parents)):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            if missing:
                continue
            raise manager.Refusal('Scheduler directory is missing.') from None
        sticky_system = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX) and directory != path
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid())
                or (info.st_mode & 0o022 and not sticky_system)):
            raise manager.Refusal('Scheduler directory ownership is unsafe.')
    if user_owned and path.exists() and path.stat().st_uid != os.getuid():
        raise manager.Refusal('Scheduler directory is not owned by this user.')


def _read(path, private=True):
    _directory(path.parent)
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise manager.Refusal('Scheduler owned file is missing or unsafe.') from exc
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & (0o077 if private else 0o022) or info.st_size > 65536):
            raise manager.Refusal('Scheduler file ownership or permissions are unsafe.')
        return stream.read(65537)


def _root(root):
    root = Path(root)
    _directory(root)
    _directory(root / '.git')
    if root.resolve() != root:
        raise manager.Refusal('Scheduler root must not contain symbolic links.')
    return root


def _runtime():
    python = Path(sys.executable).resolve(strict=True)
    _directory(python.parent, user_owned=False)
    # bin/flights uses python3. Pin that exact search result, not a login PATH.
    if (sys.version_info < (3, 12) or (python.parent / 'python3').resolve() != python
            or not os.access(python, os.X_OK)):
        raise manager.Refusal('Scheduler needs Python 3.12+ with a matching adjacent python3 launcher.')
    for path in (python.parent / 'python3', python):
        info = path.stat()
        if info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022 or not stat.S_ISREG(info.st_mode):
            raise manager.Refusal('Scheduler Python ownership is unsafe.')
    return str(python)


def _environment():
    return {'HOME': str(Path.home()), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LANG': 'en_US.UTF-8'}


def _run(arguments):
    try:
        return subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=15, env=_environment(), close_fds=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise manager.Refusal('Scheduler OS operation is unavailable or timed out.') from exc


def _target():
    return 'gui/{}/{}'.format(os.getuid(), LABEL)


def _job(agent=None):
    result = _run(['/bin/launchctl', 'print', _target()])
    if result.returncode == 113 and b'Could not find service' in result.stderr:
        return False
    if result.returncode:
        raise manager.Refusal('Cannot inspect scheduler job in this graphical login session.')
    if agent is not None:
        output = result.stdout.decode('utf-8', 'replace')
        paths = re.findall(r'^\s*path = (.+)$', output, re.M)
        arguments = re.search(r'^\s*arguments = \{\n(.*?)^\s*\}', output, re.M | re.S)
        expected = plistlib.loads(_read(agent))['ProgramArguments']
        if (paths != [str(agent)] or arguments is None
                or [line.strip() for line in arguments[1].splitlines()] != expected):
            raise manager.Refusal('Scheduler label is occupied by a foreign or drifted job.')
    return True


def _configuration(root):
    if sys.platform != 'darwin' or os.getuid() == 0:
        raise manager.Refusal('Scheduler requires a non-root macOS graphical user session.')
    home = Path.home()
    _directory(home)
    _directory(home / 'Library/LaunchAgents', missing=True)
    _read(root / 'bin/flights', private=False)
    if not os.access(root / 'bin/flights', os.X_OK):
        raise manager.Refusal('Managed bin/flights must be executable.')
    return {'schema': 'flights/scheduler-registration-v1', 'install_root': str(root),
            'home': str(home), 'uid': os.getuid(), 'python': _runtime(),
            'state_home': str(manager.state_dir().parent.resolve()),
            'data_home': str(manager.configured('XDG_DATA_HOME', home / '.local/share').resolve()),
            'agent': str(home / 'Library/LaunchAgents' / (LABEL + '.plist'))}


def _plist(record):
    environment = {'HOME': record['home'], 'PATH': str(Path(record['python']).parent) + ':/usr/bin:/bin:/usr/sbin:/sbin',
                   'LANG': 'en_US.UTF-8', 'FLIGHTS_HOME': record['install_root'],
                   'XDG_STATE_HOME': record['state_home'], 'XDG_DATA_HOME': record['data_home']}
    # env -i prevents launchd's ambient API keys, proxies and harness grants from
    # becoming the background tick's environment. No private values are accepted.
    arguments = ['/usr/bin/env', '-i'] + [key + '=' + value for key, value in environment.items()]
    arguments += [str(Path(record['install_root']) / 'bin/flights'), 'tick']
    return plistlib.dumps({'Label': LABEL, 'ProgramArguments': arguments,
                          'StartInterval': INTERVAL, 'RunAtLoad': True,
                          'LimitLoadToSessionType': 'Aqua', 'ProcessType': 'Background',
                          'StandardOutPath': '/dev/null', 'StandardErrorPath': '/dev/null'}, sort_keys=True)


def _receipt(record):
    content = _encoded(record)
    return {'schema': SCHEMA, 'version': VERSION, 'paths': [RECORD],
            'ownership': {RECORD: _digest(content)}, 'digest': _digest(content),
            'install_root': record['install_root'], 'enrollment_id': record['enrollment_id']}


def _record(root, receipt):
    if (not isinstance(receipt, dict) or receipt.get('schema') != SCHEMA
            or receipt.get('version') != VERSION or receipt.get('paths') != [RECORD]
            or not isinstance(receipt.get('ownership'), dict) or set(receipt['ownership']) != {RECORD}
            or not isinstance(receipt.get('enrollment_id'), str)
            or not re.fullmatch('[a-f0-9]{32}', receipt['enrollment_id'])):
        raise manager.Refusal('Invalid scheduler integration receipt.')
    content = _read(root / RECORD)
    if _digest(content) != receipt['ownership'][RECORD] or _digest(content) != receipt.get('digest'):
        raise manager.Refusal('Scheduler registration ownership changed.')
    try:
        record = json.loads(content)
        canonical = _root(record['install_root'])
        # Ownership must survive interpreter and XDG changes. The immutable
        # receipt binds the original plist, not today's launch environment.
        if (receipt != _receipt(record) or record['install_root'] != str(canonical)
                or record['uid'] != os.getuid() or record['home'] != str(Path.home())
                or record['agent'] != str(Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist'))):
            raise manager.Refusal('Scheduler registration differs from its enrolled ownership.')
    except (ValueError, KeyError, TypeError) as exc:
        raise manager.Refusal('Invalid scheduler registration.') from exc
    if _read(Path(record['agent'])) != _plist(record):
        raise manager.Refusal('Scheduler LaunchAgent changed; refusing replacement or removal.')
    return record


def _environment_changed(record):
    desired = _configuration(Path(record['install_root']))
    return any(record[key] != value for key, value in desired.items())


def preview(root, previous):
    root = _root(root)
    record = _record(root, previous) if previous is not None else _configuration(root)
    if record['install_root'] != str(root):
        raise manager.Refusal('Setup must use the canonical installed root, not an update stage.')
    agent = Path(record['agent'])
    if previous is None:
        if os.path.lexists(root / RECORD) or os.path.lexists(agent):
            raise manager.Refusal('Unowned scheduler registration or LaunchAgent already exists.')
        if _job():
            raise manager.Refusal('Scheduler label is occupied by a foreign job.')
        loaded = False
    else:
        loaded = _job(agent)
    return {'component': 'scheduler', 'paths': [str(root / RECORD), str(agent)],
            'command': [str(root / 'bin/flights'), 'tick'], 'interval_seconds': INTERVAL,
            'loaded': loaded, 'repair_environment': previous is not None and _environment_changed(record),
            'scope': 'Opt-in hourly local clock, including login; no wake guarantee. '
            'No watch, source access, account access or notification is authorized by scheduler setup.'}


def _create(path, content):
    _directory(path.parent)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise manager.Refusal('Scheduler destination already exists or is unsafe.') from exc
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink()
        raise


def _unload(agent):
    if not _job(agent):
        return
    _run(['/bin/launchctl', 'bootout', _target()])
    # Absence, not a raced launchctl exit code, is the removal postcondition.
    if _job(agent):
        raise manager.Refusal('Scheduler unload failed; owned files retained for safe removal.')


def setup(root, previous):
    root = _root(root)
    plan = preview(root, previous)
    if previous is not None and plan['loaded'] and not plan['repair_environment']:
        return previous
    old = _record(root, previous) if previous is not None else None
    record = _configuration(root)
    record['enrollment_id'] = old['enrollment_id'] if old else uuid.uuid4().hex
    agent = Path(record['agent'])
    created = []
    bootstrap_attempted = False
    try:
        if previous is None:
            for directory in (agent.parent.parent, agent.parent):
                if not directory.exists():
                    directory.mkdir(mode=0o700)
                _directory(directory)
            for path, content in ((agent, _plist(record)), (root / RECORD, _encoded(record))):
                _create(path, content)
                created.append((path, content))
        elif plan['repair_environment']:
            _unload(agent)
            _record(root, previous)
            manager.atomic(agent, _plist(record))
            manager.atomic(root / RECORD, _encoded(record))
        if _job(agent):
            raise manager.Refusal('Scheduler job appeared during setup; refusing enrollment.')
        bootstrap_attempted = True
        result = _run(['/bin/launchctl', 'bootstrap', 'gui/' + str(os.getuid()), str(agent)])
        if result.returncode or not _job(agent):
            raise manager.Refusal('Scheduler bootstrap failed.')
        return _receipt(record)
    except BaseException:
        # bootstrap can fail after loading. Prove ownership before bootout and
        # retain evidence if the OS refuses rollback, rather than orphan a job.
        if bootstrap_attempted:
            _unload(agent)
        if plan['repair_environment']:
            # A failing bootstrap must not strand an unowned new registration.
            for path, current, original in ((agent, _plist(record), _plist(old)),
                                            (root / RECORD, _encoded(record), _encoded(old))):
                if _read(path) == current:
                    manager.atomic(path, original)
            if plan['loaded'] and not _job(agent):
                _record(root, previous)
                _run(['/bin/launchctl', 'bootstrap', 'gui/' + str(os.getuid()), str(agent)])
        for path, content in reversed(created):
            if _read(path) != content:
                raise manager.Refusal('Scheduler rollback found changed owned files; retained for inspection.')
            path.unlink()
        raise


def check(root, receipt):
    try:
        root = _root(root)
        record = _record(root, receipt)
        if record['install_root'] != str(root):
            raise manager.Refusal('Scheduler is not pinned to this installed root.')
        if _environment_changed(record):
            raise manager.Refusal('Scheduler launch environment changed; review repair.')
        if not _job(Path(record['agent'])):
            raise manager.Refusal('Scheduler is not loaded in this graphical login session.')
        ok, cause = True, 'Owned hourly clock loaded; watches and source permissions remain separately opt-in.'
    except (manager.Refusal, OSError, ValueError, TypeError, KeyError) as exc:
        ok, cause = False, str(exc)
    return [{'capability': 'scheduler', 'ok': ok, 'cause': cause,
             'remedy': '' if ok else REMEDY, 'optional': False}]


def removal_preview(root, receipt):
    root = _root(root)
    record = _record(root, receipt)
    if record['install_root'] != str(root):
        raise manager.Refusal('Removal must use the canonical installed root.')
    loaded = _job(Path(record['agent']))
    return {'unload': _target(), 'loaded': loaded, 'remove': [record['agent'], str(root / RECORD)],
            'retain': 'Private watch data and notification history; no other LaunchAgents are touched.'}


def remove(root, receipt):
    removal_preview(root, receipt)
    root = _root(root)
    record = _record(root, receipt)
    agent = Path(record['agent'])
    _unload(agent)
    _record(root, receipt)
    agent.unlink()
    (root / RECORD).unlink()


def update(staged_root, previous):
    """Validate an already enrolled job without changing live or staged files.

    The updater copies .git registration into the staged checkout and atomically
    activates it with this unchanged receipt. It must hold tick exclusion itself.
    A changed Python, HOME, environment roots or plist requires explicit setup,
    not a speculative live reload during staging.
    """
    if previous is None:
        raise manager.Refusal('Scheduler update cannot enroll an opted-out integration.')
    stage = _root(staged_root)
    record = _record(stage, previous)
    installed = Path(record['install_root'])
    if stage == installed:
        raise manager.Refusal('Scheduler update requires a separate staged checkout.')
    _record(installed, previous)
    if _environment_changed(record):
        raise manager.Refusal('Repair scheduler enrollment before updating.')
    _read(stage / 'bin/flights', private=False)
    if not os.access(stage / 'bin/flights', os.X_OK):
        raise manager.Refusal('Staged bin/flights must be executable.')
    if not _job(Path(record['agent'])):
        raise manager.Refusal('Scheduler is not loaded; repair explicitly before update.')
    return previous


def is_locked():
    """True on a locked, non-console, ambiguous or uninspectable user session.

    ioreg metadata is local and read-only. An absent explicit lock value is
    unknown, not evidence of unlock; no accessibility or account grant is used.
    """
    if sys.platform != 'darwin':
        return True
    try:
        result = _run(['/usr/sbin/ioreg', '-a', '-n', 'Root', '-d', '1'])
        if result.returncode:
            return True
        root = plistlib.loads(result.stdout)
        if isinstance(root, list):
            if len(root) != 1:
                return True
            root = root[0]
        active = [session for session in root['IOConsoleUsers']
                  if session.get('kCGSSessionUserIDKey') == os.getuid()
                  and session.get('kCGSSessionOnConsoleKey') is True]
        if len(active) != 1:
            return True
        # macOS versions expose either the root console lock or the session
        # lock. Missing data is unknown; conflicting or non-boolean data locks.
        values = [mapping[key] for mapping, key in ((root, 'IOConsoleLocked'),
                                                   (active[0], 'CGSSessionScreenIsLocked'))
                  if key in mapping]
        return not values or any(value is not False for value in values)
    except (manager.Refusal, ValueError, KeyError, TypeError, IndexError, AttributeError, plistlib.InvalidFileException):
        return True


_NOTIFICATION_SCRIPT = '''ObjC.import('Cocoa');
function run(argv) {
    var note = $.NSUserNotification.alloc.init;
    note.identifier = argv[0];
    note.title = 'Flights';
    note.informativeText = 'A watch update is available. Open local watch status for details.';
    $.NSUserNotificationCenter.defaultUserNotificationCenter.deliverNotification(note);
}
'''


def notify(event_id):
    """Submit a generic alert using a repeatable, non-private OS identifier.

    True means the OS bridge accepted submission, not that a human saw it.
    macOS permission, Focus, unsupported NSUserNotification and OS crashes can
    prevent delivery; the ledger must keep bounded retry/failure state. No
    exactly-once delivery or removal of OS-retained history is promised.
    """
    if sys.platform != 'darwin' or not isinstance(event_id, str) or not re.fullmatch('[A-Za-z0-9_-]{1,128}', event_id):
        return False
    if is_locked():
        return False
    identifier = 'flights-' + _digest(event_id.encode())
    try:
        return _run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', _NOTIFICATION_SCRIPT,
                     '--', identifier]).returncode == 0
    except manager.Refusal:
        return False
