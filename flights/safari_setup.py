"""Optional team-signed Safari app; never manages Safari profiles or permissions."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile

from flights import manager

SCHEMA = 'flights/integration-safari-v1'
RECORD = '.git/flights-safari.json'
APP_ID = 'com.flights.concierge'
EXTENSION_ID = APP_ID + '.Extension'
PRODUCT = Path('DerivedData/Build/Products/Release/Flights.app')
REMEDY = ('Run flights setup safari; open ~/Applications/Flights.app once to register it, '
          'then enable Flights yourself in Safari Settings > Extensions.')


def _hash(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _tree(app):
    """Bind every entry, mode and byte, refusing links and foreign ownership."""
    if app.is_symlink() or not app.is_dir() or app.resolve() != app:
        raise manager.Refusal('Safari app location is missing or linked.')
    h = hashlib.sha256()
    for path in [app, *sorted(app.rglob('*'))]:
        info = path.lstat()
        if info.st_uid != os.getuid() or stat.S_ISLNK(info.st_mode) or info.st_mode & 0o022:
            raise manager.Refusal('Safari app must be user-owned, unlinked and not writable by others.')
        if not stat.S_ISDIR(info.st_mode) and not stat.S_ISREG(info.st_mode):
            raise manager.Refusal('Unsupported Safari app entry.')
        h.update(path.relative_to(app).as_posix().encode() + b'\0')
        h.update(str(stat.S_IMODE(info.st_mode)).encode() + b'\0')
        h.update(b'D' if path.is_dir() else b'F' + bytes.fromhex(_hash(path)))
    return h.hexdigest()


def _destination():
    app = Path.home() / 'Applications/Flights.app'
    if (app.parent.resolve() != app.parent or (app.parent.exists()
            and (app.parent.stat().st_uid != os.getuid() or app.parent.stat().st_mode & 0o022))):
        raise manager.Refusal('Safari app installation parent must be user-owned, unlinked and not writable by others.')
    return app


def _source(root):
    identity = manager.identity(root)
    result = subprocess.run(['git', '-C', root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                            check=True, capture_output=True)
    h = hashlib.sha256()
    for name in sorted(set(result.stdout.split(b'\0')) - {b''}):
        path = root / os.fsdecode(name)
        if path.is_file():
            h.update(name + b'\0' + _hash(path).encode() + b'  -\n')
        else:
            h.update(b'missing:' + name + b'\0')
    return identity['version'], identity['revision'] + ':' + h.hexdigest()


def _command(args, timeout=30, input=None):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, input=input)
    except (OSError, subprocess.TimeoutExpired) as exc:
        # Build/signing diagnostics can contain the operator's identity.
        raise manager.Refusal('Safari app command unavailable or timed out; no approval was changed.') from exc


def _signature(app, version, build, team_hash=None):
    if sys.platform != 'darwin':
        raise manager.Refusal('Managed Safari support requires macOS, Xcode and operator-provided team signing.')
    extension = app / 'Contents/PlugIns/Flights Extension.appex'
    expected_team = None
    for bundle, identifier in ((app, APP_ID), (extension, EXTENSION_ID)):
        verified = _command(['/usr/bin/codesign', '--verify', '--deep', '--strict', '--all-architectures', bundle])
        details = _command(['/usr/bin/codesign', '--display', '--verbose=4', bundle])
        team = re.search(r'^TeamIdentifier=([A-Z0-9]{10})$', details.stderr, re.M)
        if verified.returncode or details.returncode or not team:
            raise manager.Refusal('Safari app requires a valid strict Apple team signature; ad-hoc builds are not managed.')
        team = team.group(1)
        if expected_team is not None and team != expected_team:
            raise manager.Refusal('Safari app and extension signing teams differ.')
        expected_team = team
        requirement = 'anchor apple generic and identifier "' + identifier + '" and certificate leaf[subject.OU] = "' + team + '"'
        if _command(['/usr/bin/codesign', '--verify', '--strict', '-R', '=' + requirement, bundle]).returncode:
            raise manager.Refusal('Safari app signing identity does not match its bundle.')
        try:
            info = plistlib.loads((bundle / 'Contents/Info.plist').read_bytes())
            entitlements = _command(['/usr/bin/codesign', '--display', '--entitlements', ':-', bundle])
            grants = plistlib.loads(entitlements.stdout.encode())
            if (entitlements.returncode or info.get('CFBundleIdentifier') != identifier
                    or info.get('CFBundleExecutable') != ('Flights' if bundle == app else 'Flights Extension')
                    or not os.access(bundle / 'Contents/MacOS' / info['CFBundleExecutable'], os.X_OK)
                    or info.get('FlightsVersion') != version or info.get('FlightsBuild') != build
                    or info.get('FlightsAppGroup') != team + '.' + APP_ID
                    or grants.get('com.apple.security.application-groups') != [team + '.' + APP_ID]
                    or (bundle == extension and grants.get('com.apple.security.app-sandbox') is not True)):
                raise ValueError('bundle contract mismatch')
        except (OSError, ValueError, plistlib.InvalidFileException) as exc:
            raise manager.Refusal('Safari app signed metadata, entitlements or version do not match.') from exc
    actual = hashlib.sha256(expected_team.encode()).hexdigest()
    if team_hash is not None and actual != team_hash:
        raise manager.Refusal('Safari app signing team changed; explicit removal and enrollment are required.')
    return actual


def _record(root, receipt, *, current=True):
    try:
        path = root / RECORD
        if (receipt['schema'] != SCHEMA or receipt['paths'] != [RECORD, str(_destination())]
                or path.is_symlink() or path.resolve() != path or not path.is_file()
                or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o022
                or receipt['ownership'][RECORD] != _hash(path)):
            raise ValueError('ownership mismatch')
        record = json.loads(path.read_text())
        app = _destination()
        if (record['schema'] != 'flights/safari-registration-v1' or record['app'] != str(app)
                or record['version'] != receipt['version'] or _digest(record) != receipt['digest']
                or record['tree'] != receipt['ownership'][str(app)] or _tree(app) != record['tree']):
            raise ValueError('app changed')
        if current and (record['install_root'] != str(root) or _source(root) != (record['version'], record['build'])):
            raise ValueError('version mismatch')
        _signature(app, record['version'], record['build'], record['team_hash'])
        return record
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise manager.Refusal('Safari app or owned receipt changed; inspect flights doctor before repair.') from exc


def app_path(root, receipt):
    """Return the owned, signed, source-bound app; hold mutation_lock through use."""
    _record(Path(root), receipt)
    return _destination()


def _idle(app):
    # Do not inspect tabs, Safari data, accounts or extension containers.
    result = _command(['/bin/ps', '-axww', '-o', 'comm='])
    if result.returncode:
        raise manager.Refusal('Cannot establish whether Safari support is idle.')
    executables = {str(app / 'Contents/MacOS/Flights'),
                   str(app / 'Contents/PlugIns/Flights Extension.appex/Contents/MacOS/Flights Extension')}
    if any(line.strip() in executables for line in result.stdout.splitlines()):
        raise manager.Busy('Quit Flights and Safari before setup, update or removal; active support is never replaced.')


def preview(root, previous):
    root = Path(root)
    if sys.platform != 'darwin':
        raise manager.Refusal('Managed Safari support requires macOS, Xcode and operator-provided team signing.')
    app = _destination()
    if previous is None:
        if os.path.lexists(root / RECORD) or os.path.lexists(app):
            raise manager.Refusal('Unowned Safari app or registration exists; nothing will be overwritten.')
    else:
        _record(root, previous, current=False)
    _idle(app)
    if not re.fullmatch('[A-Z0-9]{10}', os.environ.get('FLIGHTS_DEVELOPMENT_TEAM', '')):
        raise manager.Refusal('Provide FLIGHTS_DEVELOPMENT_TEAM for this process; signing identity is not stored in diagnostics.')
    version, build = _source(root)
    return dict(component='safari', version=version, build=build, app=str(app),
                scope='Build and install a team-signed Flights app only. Xcode is required. '
                      'Open the installed app once for registration; only you enable the extension '
                      'and site permissions in Safari Settings. '
                      'No airline enrollment, browser data access or fare-search qualification is included.')


def _build(root, output, previous):
    version, build = _source(root)
    result = _command([root / 'browser/native/build.sh', output], timeout=600)
    if result.returncode:
        raise manager.Refusal('Safari team build failed; inspect Xcode signing locally. Signing output is withheld.')
    app = output / PRODUCT
    tree = _tree(app)
    team_hash = _signature(app, version, build)
    if team_hash != hashlib.sha256(os.environ['FLIGHTS_DEVELOPMENT_TEAM'].encode()).hexdigest():
        raise manager.Refusal('Safari build did not use the operator-provided signing team.')
    if previous is not None and team_hash != previous['team_hash']:
        raise manager.Refusal('Safari signing team changed; remove and explicitly reenroll instead.')
    if _source(root) != (version, build):
        raise manager.Refusal('Flights source changed during the Safari build; nothing activated.')
    return dict(schema='flights/safari-registration-v1', version=version, build=build,
                install_root=previous['install_root'] if previous else str(root),
                app=str(_destination()), tree=tree, team_hash=team_hash)


def _save(root, record):
    manager.save(root / RECORD, record)
    return dict(schema=SCHEMA, version=record['version'], paths=[RECORD, record['app']],
                ownership={RECORD: _hash(root / RECORD), record['app']: record['tree']}, digest=_digest(record))


def setup(root, previous):
    root = Path(root)
    preview(root, previous)
    old = _record(root, previous, current=False) if previous else None
    app = _destination()
    app.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.flights-safari-', dir=app.parent) as temporary:
        directory = Path(temporary)
        record = _build(root, directory / 'build', old)
        _idle(app)
        if previous:
            _record(root, previous, current=False)
        elif os.path.lexists(app) or os.path.lexists(root / RECORD):
            raise manager.Refusal('Safari installation appeared during staging; nothing overwritten.')
        backup = directory / 'previous.app'
        prior_bytes = (root / RECORD).read_bytes() if previous else None
        if previous:
            os.replace(app, backup)
        try:
            os.replace(directory / 'build' / PRODUCT, app)
            receipt = _save(root, record)
            app_path(root, receipt)
            return receipt
        except BaseException:
            if app.exists():
                shutil.rmtree(app)
            if backup.exists():
                os.replace(backup, app)
            if prior_bytes is None:
                (root / RECORD).unlink(missing_ok=True)
            else:
                manager.atomic(root / RECORD, prior_bytes)
            raise


def update(root, previous):
    if previous is None:
        raise manager.Refusal('Safari is opted out; update cannot enroll it.')
    root = Path(root)
    preview(root, previous)
    old = _record(root, previous, current=False)
    if _source(root) == (old['version'], old['build']):
        return previous
    # The updater owns this disposable directory and journals the app exchange.
    output = root.parent / 'safari-build'
    if os.path.lexists(output):
        raise manager.Refusal('Safari update staging already exists; recover before retrying.')
    record = _build(root, output, old)
    return _save(root, record)


def check(root, receipt):
    try:
        app = app_path(root, receipt)
    except (manager.Refusal, OSError, subprocess.CalledProcessError) as exc:
        return [dict(capability='safari', ok=False, optional=False, cause=str(exc), remedy=REMEDY)]
    checks = [dict(capability='safari', ok=True, optional=False, cause='owned team-signed app matches this revision', remedy='')]
    enabled = False
    for flag, expected, label in (('--extension-status', 'enabled', 'Safari extension activation'),
                                  ('--bridge-check', 'connected', 'Safari version-bound bridge')):
        try:
            if flag == '--bridge-check' and not enabled:
                ok = False
            else:
                result = _command([app / 'Contents/MacOS/Flights', flag])
                ok = result.returncode == 0 and result.stdout.strip() == expected
            if flag == '--extension-status':
                enabled = ok
        except manager.Refusal:
            ok = False
        checks.append(dict(capability='safari', ok=ok, optional=False,
                           cause=label + (': confirmed' if ok else ': not confirmed'),
                           remedy='' if ok else REMEDY + ' Reload Safari after an update; bridge proof is not airline search proof.'))
    return checks


def removal_preview(root, receipt):
    record = _record(Path(root), receipt, current=False)
    _idle(_destination())
    return dict(remove=[record['app'], RECORD], revoke='Flights native airline enrollments and pending grants',
                retain='Safari profiles, website data, history, passwords and browser-owned extension settings. '
                       'Disable Flights and revoke its site permissions yourself in Safari Settings > Extensions.')


def remove(root, receipt):
    root = Path(root)
    removal_preview(root, receipt)
    app = _destination()
    result = _command([app / 'Contents/MacOS/Flights', '--revoke-all'])
    if result.returncode:
        raise manager.Refusal('Safari enrollment revocation failed; app and receipt retained.')
    _record(root, receipt, current=False)
    _idle(app)
    shutil.rmtree(app)
    (root / RECORD).unlink()


def operator(root, receipt, action, site):
    commands = {'status': ('--site-status', 'enrolled'), 'open': ('--open-search', 'opened'),
                'match': ('--match-account', 'matched')}
    if action not in commands or site not in ('delta', 'virgin'):
        raise manager.Refusal('Use flights safari {status,open,match} {delta,virgin}.')
    app = app_path(root, receipt)
    flag, expected = commands[action]
    result = _command([app / 'Contents/MacOS/Flights', flag, site], timeout=45 if action == 'match' else 30)
    status = result.stdout.strip()
    codes = {'enrolled': 0, 'opened': 0, 'matched': 0, 'not-enrolled': 2, 'permission-missing': 2, 'busy': 2,
             'unbound': 2, 'mismatch': 2, 'auth-required': 2, 'ambiguous': 2, 'off-origin': 2, 'unavailable-control': 2,
             'denied': 2, 'team-build-required': 2, 'failed': 1, 'unknown': 1, 'no-extension-reply': 1,
             'unconfirmed': 1, 'bridge-storage-unavailable': 1, 'bridge-watch-unavailable': 1}
    if (status not in codes or result.returncode != codes[status]
            or (codes[status] == 0 and status != expected)):
        status = 'unconfirmed'
    print('Safari ' + site + ': ' + status)
    return codes[status]
