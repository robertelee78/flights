"""Explicit managed-channel refresh with a durable, fail-closed recovery journal."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

from flights import manager as m

JOURNAL_SCHEMA = 'flights/update-v1'
_child_fds = ContextVar('flights_update_child_fds', default=())


@contextmanager
def _mutation_lock():
    with m.mutation_lock() as lock:
        token = _child_fds.set((lock.fileno(),))
        try:
            yield
        finally:
            _child_fds.reset(token)


def _run(*args, **kwargs):
    # A surviving child must keep exclusivity if the updater itself is killed.
    return subprocess.run(*args, pass_fds=_child_fds.get(), **kwargs)


def _directory(root):
    return m.state_dir() / ('update-' + hashlib.sha256(os.fsencode(root)).hexdigest())


def pending_update(root=m.ROOT):
    return os.path.lexists(_directory(root) / 'journal.json')


def _git(root, *args):
    # No index refresh, user hooks, replacement objects or filesystem monitors.
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS='1', GIT_TERMINAL_PROMPT='0')
    return _run(['git', '--no-optional-locks', '-c', 'core.hooksPath=/dev/null',
                           '-c', 'core.fsmonitor=false', '-C', str(root), *map(str, args)],
                          check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env).stdout


def _text(root, *args):
    return _git(root, *args).decode().strip()


def _channel(root, info):
    if (root != m.managed_root().resolve() or root.resolve() != root
            or _text(root, 'config', '--get', 'remote.origin.url') != info['url']
            or _text(root, 'branch', '--show-current') != info['branch']):
        raise m.Refusal('managed channel changed; restore the recorded origin and main branch')
    observed = m.identity(root)
    if any(observed.get(k) != info[k] for k in ('source', 'version', 'revision', 'digest', 'dirty')):
        raise m.Refusal('managed checkout differs from its receipt; preserve local work before updating')


def _stamp(path):
    if path.is_symlink():
        return {'kind': 'link', 'value': os.readlink(path)}
    if not path.exists():
        return {'kind': 'absent'}
    if path.is_dir():
        receipt = path / m.RECEIPT
        return {'kind': 'copy', 'digest': m.digest(path),
                'receipt': hashlib.sha256(receipt.read_bytes()).hexdigest() if receipt.is_file() else None}
    if path.is_file():
        return {'kind': 'file', 'digest': hashlib.sha256(path.read_bytes()).hexdigest()}
    raise m.Refusal('unsupported installation target: ' + str(path))


def _encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()


def _remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _remote_revision(root, info):
    lines = _text(root, 'ls-remote', '--exit-code', info['url'], 'refs/heads/' + info['branch']).splitlines()
    if len(lines) != 1:
        raise m.Refusal('recorded remote branch is missing or ambiguous')
    revision, ref = lines[0].split('\t')
    if ref != 'refs/heads/' + info['branch'] or len(revision) not in (40, 64) or any(c not in '0123456789abcdef' for c in revision):
        raise m.Refusal('invalid remote branch identity')
    return revision


def _stage(root, info, revision, work):
    _git(root, 'clone', '--quiet', '--no-hardlinks', '--no-checkout', root, work)
    _git(work, 'config', 'remote.origin.url', info['url'])
    _git(work, 'fetch', '--quiet', '--no-tags', 'origin',
         '+refs/heads/' + info['branch'] + ':refs/remotes/origin/' + info['branch'])
    fetched = _text(work, 'rev-parse', 'refs/remotes/origin/' + info['branch'])
    if fetched != revision:
        raise m.Refusal('remote branch changed during staging; run flights update again')
    try:
        _git(work, 'merge-base', '--is-ancestor', info['revision'], revision)
    except subprocess.CalledProcessError as exc:
        raise m.Refusal('update is not a proven fast-forward; local-only, divergent or shallow history') from exc
    _git(work, 'checkout', '--quiet', '--detach', revision)
    for directory in ('bin', 'flights', 'scripts'):
        base = work / directory
        if base.is_symlink() or not base.is_dir() or any(p.is_symlink() for p in base.rglob('*')):
            raise m.Refusal('staged tools must be ordinary managed files')
    if not os.access(work / 'bin/flights', os.X_OK):
        raise m.Refusal('staged bin/flights is not executable')
    try:
        _run(['/bin/sh', '-n', str(work / 'bin/flights')], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as exc:
        raise m.Refusal('staged command launcher is invalid') from exc
    # Validate the exact staged manager and pack, with this interpreter, not a PATH tool.
    probe = '''import ast,json,sys
from pathlib import Path
root=Path(sys.argv[1]); sys.path.insert(0,str(root))
for p in [*root.joinpath('flights').glob('*.py'), *root.joinpath('scripts').glob('*.py')]:
    ast.parse(p.read_bytes(),filename=str(p),feature_version=(3,9))
from flights import manager, update
from scripts.validate_pack import validate
errors=validate(root/'skills/flights')
if errors: raise ValueError('; '.join(errors))
if (not callable(update.update) or not callable(update.recover) or not callable(update.pending_update)
        or update.JOURNAL_SCHEMA != 'flights/update-v1'
        or not callable(manager.load_receipt) or not callable(manager.write_receipt)):
    raise ValueError('staged updater recovery interface is incompatible')
raise SystemExit(manager.main(['version']))
'''
    try:
        result = _run([sys.executable, '-IB', '-c', probe, str(work)], check=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except subprocess.CalledProcessError as exc:
        raise m.Refusal('staged manager or pack validation failed: ' + exc.stderr.strip()) from exc
    try:
        observed = json.loads(result.stdout)
        if observed['revision'] != revision or observed['dirty'] or observed['source'] != str(work):
            raise ValueError('staged identity mismatch')
        with tempfile.TemporaryDirectory(prefix='tool-probe-', dir=work.parent) as tools:
            (Path(tools) / 'python3').symlink_to(sys.executable)
            env = dict(os.environ, PATH=tools + os.pathsep + os.environ.get('PATH', ''))
            command = _run([str(work / 'bin/flights'), 'version'], check=True,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            if json.loads(command.stdout) != observed:
                raise ValueError('staged launcher does not execute the staged manager')
            # A replacement must continue blocking execution while this journal
            # exists, including when its own receipt is temporarily inconsistent.
            private_state = Path(tools) / 'state'
            guard = private_state / 'flights' / _directory(work).name / 'journal.json'
            guard.parent.mkdir(parents=True)
            guard.write_text('{}')
            env['XDG_STATE_HOME'] = str(private_state)
            blocked = _run([str(work / 'bin/flights'), 'version'],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            if blocked.returncode != 2:
                raise ValueError('staged manager does not block interrupted-update execution')
        candidate = dict(info, **{k: observed[k] for k in ('version', 'revision', 'digest', 'dirty')})
    except (KeyError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        raise m.Refusal('staged manager or launcher did not report its exact revision') from exc
    if info['integrations']:
        prepare = getattr(m, 'prepare_update_integrations', None)
        if prepare is None:
            raise m.Refusal('enrolled integrations need a qualified update handler; no integration was changed')
        candidate['integrations'] = prepare(info, candidate, work)
        if not isinstance(candidate['integrations'], dict) or set(candidate['integrations']) != set(info['integrations']):
            raise m.Refusal('integration refresh changed the enrolled components')
    return candidate


def _entries(root, before, after, no_guidance, token):
    # First prove ownership against the old receipt; a new copy receipt is not authority.
    selected = dict(before, guidance=[] if no_guidance else before['guidance'])
    m.preflight(selected)
    selected = dict(after, guidance=[] if no_guidance else after['guidance'])
    changes = m.preflight(selected, replace=True)
    entries = []
    for index, (path, source, mode) in enumerate(changes):
        stem = '.flights-update-' + token + '-' + str(index)
        if mode == 'copy':
            expected = {'kind': 'copy', 'digest': after['digest'],
                        'receipt': hashlib.sha256(_encoded(m.copy_receipt(after))).hexdigest()}
        elif mode == 'link':
            expected = {'kind': 'link', 'value': str(source)}
        else:
            expected = {'kind': 'file', 'digest': hashlib.sha256(source).hexdigest()}
        entries.append(dict(path=str(path), mode=mode, before=_stamp(path), after=expected,
                            stage=str(path.parent / (stem + '.new')),
                            backup=str(path.parent / (stem + '.old')),
                            content=source.hex() if mode == 'guidance' else str(source)))
    return entries


def _prepare_entry(entry, work, after):
    path, stage = Path(entry['path']), Path(entry['stage'])
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(stage) or os.path.lexists(entry['backup']):
        raise m.Refusal('update staging path already exists; recover before continuing')
    if entry['mode'] == 'copy':
        shutil.copytree(work / 'skills/flights', stage,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo', m.RECEIPT))
        m.save(stage / m.RECEIPT, m.copy_receipt(after))
    elif entry['mode'] == 'link':
        stage.symlink_to(entry['content'])
    else:
        target = Path(entry['path'])
        m.atomic(stage, bytes.fromhex(entry['content']))
        if target.exists():
            stage.chmod(target.stat().st_mode & 0o777)
    if _stamp(stage) != entry['after']:
        raise m.Refusal('staged installation target failed readback: ' + str(path))


def _activate_entry(entry):
    path, stage, backup = map(Path, (entry['path'], entry['stage'], entry['backup']))
    if _stamp(path) != entry['before'] or _stamp(stage) != entry['after']:
        raise m.Refusal('installation target changed during update: ' + str(path))
    if os.path.lexists(path):
        os.replace(path, backup)
    os.replace(stage, path)


def _tree(root, revision):
    result = {}
    for row in _git(root, 'ls-tree', '-rz', revision).split(b'\0'):
        if not row:
            continue
        metadata, name = row.split(b'\t', 1)
        mode, kind, oid = metadata.split()
        if kind != b'blob':
            raise m.Refusal('submodules cannot be recovered by the managed updater')
        result[os.fsdecode(name)] = (mode, oid)
    return result


def _recoverable_checkout(root, before, after):
    if (_text(root, 'config', '--get', 'remote.origin.url') != before['url']
            or _text(root, 'branch', '--show-current') != before['branch']
            or _text(root, 'rev-parse', 'HEAD') not in {before['revision'], after['revision']}):
        raise m.Refusal('checkout channel changed during interrupted update; preserve it before recovery')
    if _git(root, 'ls-files', '--others', '--exclude-standard', '-z'):
        raise m.Refusal('untracked work appeared during update; move it aside before recovery')
    old = _tree(root, before['revision'])
    work = _directory(root) / 'work'
    try:
        new = _tree(work if work.is_dir() else root, after['revision'])
    except subprocess.CalledProcessError as exc:
        # Recovery may itself have stopped after restoring the old checkout and
        # deleting its staging tree, before removing the journal.
        if (_text(root, 'rev-parse', 'HEAD') != before['revision']
                or _text(root, 'status', '--porcelain', '--untracked-files=all')):
            raise m.Refusal('candidate objects missing; inspect interrupted recovery before continuing') from exc
        new = old
    for row in _git(root, 'ls-files', '--stage', '-z').split(b'\0'):
        if not row:
            continue
        metadata, name = row.split(b'\t', 1)
        mode, oid, stage = metadata.split()
        name = os.fsdecode(name)
        if stage != b'0' or (mode, oid) not in (old.get(name), new.get(name)):
            raise m.Refusal('checkout index changed outside the update: ' + name)
    algorithm = hashlib.sha256 if len(next(iter(old.values()))[1]) == 64 else hashlib.sha1
    for name in old.keys() | new.keys():
        path = root / name
        if any(p.is_symlink() for p in path.parents if p != root and root in p.parents):
            raise m.Refusal('checkout directory changed during update: ' + name)
        if path.is_symlink():
            content, mode = os.fsencode(os.readlink(path)), b'120000'
        elif path.is_file():
            content = path.read_bytes()
            mode = b'100755' if path.stat().st_mode & 0o111 else b'100644'
        elif not path.exists():
            if None not in (old.get(name), new.get(name)):
                raise m.Refusal('checkout file removed outside the update: ' + name)
            continue
        else:
            raise m.Refusal('checkout file changed outside the update: ' + name)
        # Git object identity includes the header and is SHA-256 in SHA-256 repositories.
        current = (mode, algorithm(b'blob ' + str(len(content)).encode() + b'\0' + content).hexdigest().encode())
        if current not in (old.get(name), new.get(name)):
            raise m.Refusal('checkout file edited outside the update: ' + name)


def _read_journal(root):
    path = _directory(root) / 'journal.json'
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError('linked recovery state')
        journal = json.loads(path.read_text())
        before, after = journal['before'], journal['after']
        if (journal['schema'] != JOURNAL_SCHEMA or journal['root'] != str(root)
                or before['source'] != str(root) or after['source'] != str(root)
                or journal['phase'] not in ('prepared', 'complete')
                or len(journal['token']) != 32 or any(c not in '0123456789abcdef' for c in journal['token'])):
            raise ValueError('invalid recovery identity')
        allowed = set(before['targets'] + before['guidance'] + ([before['cli']] if before['cli'] else []))
        for index, entry in enumerate(journal['entries']):
            path = Path(entry['path'])
            stem = '.flights-update-' + journal['token'] + '-' + str(index)
            if (str(path) not in allowed or path.parent.resolve() != path.parent
                    or entry['mode'] not in ('copy', 'link', 'guidance')
                    or entry['stage'] != str(path.parent / (stem + '.new'))
                    or entry['backup'] != str(path.parent / (stem + '.old'))):
                raise ValueError('invalid recovery target')
        hashes = {hashlib.sha256(_encoded(info)).hexdigest() for info in (before, after)}
        receipt = root / m.MANAGED
        anchor = m.receipt_anchor(root)
        if (receipt.is_symlink() or anchor.is_symlink()
                or hashlib.sha256(receipt.read_bytes()).hexdigest() not in hashes
                or anchor.read_text() not in hashes):
            raise ValueError('recovery ownership record changed')
        return journal
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise m.Refusal('invalid update journal or ownership record; inspect recovery state before continuing') from exc


def _finish(root, journal):
    archive = m.state_dir() / 'backups' / journal['token']
    for index, entry in enumerate(journal['entries']):
        backup, stage = Path(entry['backup']), Path(entry['stage'])
        if os.path.lexists(backup):
            if _stamp(backup) != entry['before']:
                raise m.Refusal('update backup changed; recovery state retained: ' + str(backup))
            archive.mkdir(parents=True, exist_ok=True)
            destination = archive / (str(index) + '-' + Path(entry['path']).name)
            if os.path.lexists(destination):
                raise m.Refusal('update backup archive already exists: ' + str(destination))
            shutil.move(str(backup), str(destination))
        if os.path.lexists(stage):
            _remove(stage)
    # Removing the journal last keeps all other commands blocked until readback/cleanup.
    work = _directory(root) / 'work'
    if work.exists():
        shutil.rmtree(work)
    (_directory(root) / 'journal.json').unlink()
    _directory(root).rmdir()


def recover(root=m.ROOT):
    """Recover this root under the caller's mutation_lock; never overwrite outside edits."""
    if not pending_update(root):
        return False
    journal = _read_journal(root)
    before, after = journal['before'], journal['after']
    if journal['phase'] == 'complete':
        _channel(root, after)
        for entry in journal['entries']:
            if _stamp(Path(entry['path'])) != entry['after']:
                raise m.Refusal('completed update target changed; inspect it before recovery')
        if m.load_receipt(root) != after:
            raise m.Refusal('completed update receipt changed')
        _finish(root, journal)
        return True
    _recoverable_checkout(root, before, after)
    # Prove every destination before restoring any of them.
    for entry in journal['entries']:
        path, backup = Path(entry['path']), Path(entry['backup'])
        current = _stamp(path)
        if os.path.lexists(backup):
            if _stamp(backup) != entry['before'] or current not in (entry['after'], {'kind': 'absent'}):
                raise m.Refusal('target or backup changed outside update: ' + str(path))
        elif current != entry['before']:
            if entry['before'] != {'kind': 'absent'} or current != entry['after']:
                raise m.Refusal('target changed outside update: ' + str(path))
    for entry in reversed(journal['entries']):
        path, backup = Path(entry['path']), Path(entry['backup'])
        if os.path.lexists(backup):
            if os.path.lexists(path):
                _remove(path)
            os.replace(backup, path)
        elif entry['before'] == {'kind': 'absent'} and _stamp(path) == entry['after']:
            _remove(path)
    _git(root, 'reset', '--quiet', '--hard', before['revision'])
    _channel(root, before)
    m.write_receipt(root, before)
    _finish(root, journal)
    print('Recovered the previous flights installation; run flights update to retry.')
    return True


def update(argv):
    parser = argparse.ArgumentParser(prog='flights update')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--no-guidance', action='store_true', default=os.getenv('FLIGHTS_GUIDANCE') == '0')
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args(argv)
    root = m.ROOT
    if os.getenv('FLIGHTS_GUIDANCE', '1') not in ('0', '1'):
        raise m.Refusal('FLIGHTS_GUIDANCE must be 0 or 1')
    if args.check:
        if pending_update(root):
            raise m.Refusal('interrupted update; run flights update to recover before checking')
        info = m.load_receipt(root)
        _channel(root, info)
        remote = _remote_revision(root, info)
        print('flights current: ' + info['revision'] if remote == info['revision'] else
              'flights update available: ' + info['revision'] + ' -> ' + remote + '; fast-forward safety not yet checked')
        return
    with _mutation_lock():
        if recover(root):
            return
        before = m.load_receipt(root)
        _channel(root, before)
        # Refuse drift before contacting the remote or creating a staging checkout.
        m.preflight(dict(before, guidance=[] if args.no_guidance else before['guidance']))
        remote = _remote_revision(root, before)
        directory = _directory(root)
        if directory.is_symlink():
            raise m.Refusal('unsafe update staging directory')
        directory.mkdir(parents=True, exist_ok=True)
        work = directory / 'work'
        journaled = False
        try:
            if work.exists():
                # Abandoned pre-journal staging never changed installed code or targets.
                shutil.rmtree(work)
            if args.verbose:
                print('Staging and validating recorded main channel at ' + remote)
            after = _stage(root, before, remote, work)
            token = uuid.uuid4().hex
            entries = _entries(root, before, after, args.no_guidance, token)
            journal = dict(schema=JOURNAL_SCHEMA, root=str(root), token=token,
                           before=before, after=after, entries=entries, phase='prepared')
            # Detect edits made while fetching and validating, including receipt edits.
            if m.load_receipt(root) != before:
                raise m.Refusal('enrollment changed during staging')
            _channel(root, before)
            for entry in entries:
                if _stamp(Path(entry['path'])) != entry['before']:
                    raise m.Refusal('installation target changed during staging')
            if after == before and not entries:
                print('flights current: ' + before['revision'])
                return
            m.save(directory / 'journal.json', journal)
            journaled = True
            for entry in entries:
                _prepare_entry(entry, work, after)
            _channel(root, before)
            if m.load_receipt(root) != before:
                raise m.Refusal('enrollment changed before activation')
            if after['revision'] != before['revision']:
                _git(root, 'fetch', '--quiet', '--no-tags', str(work), after['revision'])
                _git(root, 'merge', '--quiet', '--ff-only', '--no-edit', after['revision'])
            for entry in entries:
                _activate_entry(entry)
            _channel(root, after)
            selected = dict(after, guidance=[] if args.no_guidance else after['guidance'])
            if m.preflight(selected):
                raise m.Refusal('installed target readback differs from the candidate')
            m.write_receipt(root, after)
            if m.load_receipt(root) != after:
                raise m.Refusal('updated receipt failed readback')
            journal['phase'] = 'complete'
            m.save(directory / 'journal.json', journal)
            _finish(root, journal)
            print('flights updated: ' + after['revision'] + '; digest ' + after['digest'])
            print('Restart running agent sessions to refresh skill discovery.')
        except BaseException as failure:
            if journaled:
                try:
                    recover(root)
                except BaseException as recovery_failure:
                    raise m.Refusal('update stopped; recovery remains required. Preserve reported outside edits, '
                                    'then run flights update. ' + str(recovery_failure)) from failure
            raise
        finally:
            if not pending_update(root) and directory.exists():
                shutil.rmtree(directory)
