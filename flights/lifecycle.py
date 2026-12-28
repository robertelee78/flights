"""Read-only lifecycle diagnostics and explicitly confirmed managed removal.

Integrations are registered by their owning component in INTEGRATIONS. A hook
provides preview(root, receipt), setup(root, previous), check(root, receipt),
and remove(root, receipt). setup returns a versioned, JSON-serializable receipt
containing schema, version, paths, ownership and digest; remove must verify its
own ownership and raise Refusal if it cannot safely remove everything. Hooks
must not enroll other components. No integration is enrolled by default.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from flights import browser_setup, host, manager, safari_setup, scheduler

# Removal must remain available after a runtime downgrade.
INTEGRATIONS = {'host': host, 'browser': browser_setup, 'scheduler': scheduler, 'safari': safari_setup}
COMPONENTS = ('host', 'browser', 'scheduler', 'safari')


def _parser(command):
    parser = argparse.ArgumentParser(prog='flights ' + command)
    if command in ('status', 'doctor'):
        parser.add_argument('--json', action='store_true')
    elif command == 'setup':
        parser.add_argument('component', choices=COMPONENTS)
    return parser


def _check(name, ok, cause, remedy, optional=False):
    return dict(capability=name, ok=ok, cause=cause, remedy=remedy, optional=optional)


def _inspection(info, skip_component=None):
    root = manager.ROOT
    checks = []
    actual = manager.identity(root)
    same = all(actual[k] == info[k] for k in ('source', 'version', 'revision', 'digest', 'dirty'))
    checks.append(_check('installation', same, 'matches managed receipt' if same else 'installed revision or skill content differs from receipt',
                         '' if same else 'Restore the managed installation; restart the agent session before sensitive work.'))
    channel = (manager.git(root, 'config', '--get', 'remote.origin.url') == info['url']
               and manager.git(root, 'branch', '--show-current') == info['branch'])
    checks.append(_check('managed channel', channel, 'origin and branch match' if channel else 'origin or branch differs from receipt',
                         '' if channel else 'Restore the recorded origin and branch before management operations.'))
    engine_runtime = sys.version_info >= (3, 12)
    checks.append(_check('engine runtime', engine_runtime,
                         'Python 3.12 or later' if engine_runtime else 'Python 3.12 or later is required for the engine',
                         '' if engine_runtime else 'Install Python 3.12 or later before using the engine.', True))
    if engine_runtime:
        from flights.storage_protection import MacOSProtection, StorageError
        try:
            MacOSProtection().verify(Path.home()/'Library/Application Support/flights')
            checks.append(_check('storage volume', True, 'verified encrypted volume', '', True))
        except StorageError as exc:
            checks.append(_check('storage volume', False, str(exc),
                                 'Use an unlocked FileVault volume to persist research.', True))
    for target in info['targets']:
        path = Path(target)
        good = manager.matches_copy(path, info) if info['mode'] == 'copy' else manager.same_link(path, root/'skills/flights')
        checks.append(_check('skill target', good, str(path) + (': matches' if good else ': missing or modified'),
                             '' if good else 'Inspect the target and run the installer to repair it; restart the agent session.'))
    if info['cli']:
        path = Path(info['cli'])
        good = manager.same_link(path, root/'bin/flights')
        checks.append(_check('command', good, str(path) + (': matches' if good else ': missing or modified'),
                             '' if good else 'Inspect the command path and run the installer to repair it.'))
    for path in map(Path, info['guidance']):
        try:
            good = path.is_file() and manager.guidance_bytes(path, remove=True) != path.read_bytes()
        except (manager.Refusal, UnicodeError):
            good = False
        checks.append(_check('activation guidance', good, str(path) + (': present' if good else ': missing or modified'),
                             '' if good else 'Inspect the guidance file and repair its flights activation block.'))
    for name in COMPONENTS:
        hook, receipt = INTEGRATIONS.get(name), info['integrations'].get(name)
        if hook is None:
            checks.append(_check(name, False, 'not available in this revision' if receipt is None else 'enrolled integration has no owner in this revision',
                                 'Use sanitized planning; this integration is not available.' if receipt is None else 'Restore the revision that owns this integration.', receipt is None))
        elif receipt is None:
            checks.append(_check(name, False, 'not enrolled', 'Run flights setup ' + name + ' to review enrollment.', True))
        elif name != skip_component:
            checks.extend(hook.check(root, receipt))
    for name in info['integrations'].keys() - COMPONENTS:
        checks.append(_check(name, False, 'unrecognized enrolled integration', 'Restore the revision that owns this integration.'))
    checks.append(_check('loaded session', False, 'loaded session identity is not available to the manager',
                         'Compare the loaded version and revision with the installed identity; restart if different or unknown.', True))
    return actual, checks


def _report(command, as_json):
    try:
        info = manager.load_receipt()
        actual, checks = _inspection(info)
    except (manager.Refusal, OSError, ValueError, subprocess.CalledProcessError) as exc:
        if not as_json:
            raise manager.Refusal('Cannot inspect managed installation: ' + str(exc)) from exc
        check = _check('installation', False, 'Cannot inspect managed installation: ' + str(exc),
                       'Inspect the managed installation and its ownership record.')
        print(json.dumps(dict(schema='flights/' + command + '-v1', ok=False,
                              version=None, revision=None, checks=[check],
                              remediation=[check['remedy']]), sort_keys=True))
        return 2
    ok = all(c['ok'] or c['optional'] for c in checks)
    result = dict(schema='flights/' + command + '-v1', ok=ok, version=actual['version'],
                  revision=actual['revision'], source=actual['source'], digest=actual['digest'],
                  dirty=actual['dirty'], checks=checks,
                  remediation=[c['remedy'] for c in checks if not c['ok'] and c['remedy']])
    if as_json:
        print(json.dumps(result, sort_keys=True))
    else:
        print('flights {} {} at {} ({})'.format(command, actual['version'], actual['revision'], actual['source']))
        print('digest:', actual['digest'], 'dirty:', actual['dirty'])
        for c in checks:
            print('{}: {}{}'.format(c['capability'], c['cause'], ('; ' + c['remedy']) if c['remedy'] else ''))
    return 0 if ok else 2


def _confirm(title, detail):
    # Arguments are passed as data, never interpolated into AppleScript.
    script = ('on run argv\n'
              'display dialog (item 2 of argv) with title (item 1 of argv) '
              'buttons {"Cancel", "Continue"} default button "Cancel" cancel button "Cancel"\n'
              'end run')
    try:
        result = subprocess.run(['/usr/bin/osascript', '-e', script, '--', title, detail],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise manager.Refusal('Native confirmation unavailable; use a graphical macOS session.') from exc
    if result.returncode == 0:
        return True
    if result.returncode == 1 and '-128' in result.stderr:
        return False
    raise manager.Refusal('Native confirmation unavailable; use a graphical macOS session.')


def _integration_receipt(value):
    if (not isinstance(value, dict) or not isinstance(value.get('schema'), str)
            or not value['schema'].startswith('flights/integration-')
            or not isinstance(value.get('version'), str) or not value['version']
            or not isinstance(value.get('paths'), list)
            or not isinstance(value.get('ownership'), dict)
            or not isinstance(value.get('digest'), str) or not value['digest']):
        raise manager.Refusal('invalid integration receipt')
    json.dumps(value)
    return value


def _setup(component):
    if sys.version_info < (3, 12):
        raise manager.Refusal('Python 3.12 or later is required for integration setup.')
    with manager.mutation_lock():
        info = manager.load_receipt()
        hook = INTEGRATIONS.get(component)
        if hook is None:
            raise manager.Refusal(component + ' integration is not available in this revision')
        actual, checks = _inspection(info, skip_component=component)
        # Permit requalification of this component only. Its preview verifies
        # ownership; unrelated required checks must still pass.
        if any(not c['ok'] and not c['optional'] and c['capability'] != component for c in checks):
            raise manager.Refusal('installation is inconsistent; run flights doctor before setup')
        previous = info['integrations'].get(component)
        if previous is not None:
            _integration_receipt(previous)
        preview = hook.preview(manager.ROOT, previous)
        print('Setup preview:', preview, flush=True)
        if not _confirm('Set up flights ' + component + '?', str(preview)):
            print('Setup cancelled; nothing changed.')
            return 0
        if manager.load_receipt() != info or hook.preview(manager.ROOT, previous) != preview:
            raise manager.Refusal('integration changed during confirmation; review setup again')
        info['integrations'][component] = _integration_receipt(hook.setup(manager.ROOT, previous))
        manager.write_receipt(manager.ROOT, info)
        print('Setup complete:', component)
        return 0


def _owned_copy(path, info):
    if not manager.matches_copy(path, info):
        return False
    source = manager.ROOT / 'skills/flights'
    def entries(tree, source_tree):
        result = set()
        for item in tree.rglob('*'):
            rel = item.relative_to(tree)
            if source_tree and (any(part == '__pycache__' for part in rel.parts)
                                or item.suffix in ('.pyc', '.pyo') or rel == Path(manager.RECEIPT)):
                continue
            if not source_tree and rel == Path(manager.RECEIPT):
                continue
            result.add((rel.as_posix(), item.is_dir()))
        return result
    return entries(path, False) == entries(source, True)


def _owned_checkout(root, info):
    try:
        actual = manager.identity(root)
        if any(actual[k] != info[k] for k in ('source', 'version', 'revision', 'digest', 'dirty')):
            return False
        if manager.git(root, 'status', '--porcelain', '--ignored', '--untracked-files=all'):
            return False
        tracked = set()
        for name in manager.git(root, 'ls-files', '-z').split('\0'):
            if name:
                path = Path(name)
                tracked.add(path)
                tracked.update(p for p in path.parents if p != Path('.'))
        for directory, dirs, files in os.walk(root, followlinks=False):
            base = Path(directory).relative_to(root)
            if base == Path('.'):
                dirs[:] = [name for name in dirs if name != '.git']
            if any(base / name not in tracked for name in dirs + files):
                return False
        if manager.git(root, 'remote') != 'origin':
            return False
        refs = manager.git(root, 'for-each-ref', '--format=%(refname)').splitlines()
        if set(refs) - {'refs/heads/main', 'refs/remotes/origin/main', 'refs/remotes/origin/HEAD'}:
            return False
        worktrees = manager.git(root, 'worktree', 'list', '--porcelain').splitlines()
        if sum(line.startswith('worktree ') for line in worktrees) != 1:
            return False
        metadata = root / '.git'
        allowed = {'HEAD', 'config', 'description', 'hooks', 'info', 'objects', 'refs',
                   'logs', 'index', 'packed-refs', 'flights-install.json', 'FETCH_HEAD',
                   'ORIG_HEAD', 'COMMIT_EDITMSG', 'branches'}
        for receipt in info['integrations'].values():
            for relative in receipt['paths']:
                path = Path(relative)
                if path.parent == Path('.git') and relative in receipt['ownership'] and (root/path).is_file():
                    allowed.add(path.name)
        if any(p.name not in allowed for p in metadata.iterdir()):
            return False
        if any(p.name != 'exclude' for p in (metadata / 'info').iterdir()):
            return False
        if any(not p.name.endswith('.sample') for p in (metadata / 'hooks').iterdir()):
            return False
        return True
    except (manager.Refusal, OSError, ValueError, subprocess.CalledProcessError):
        return False


def _removal_plan(info):
    root = manager.ROOT
    plan = []
    # Stop the clock before removing any dependency it could launch.
    for name in sorted(info['integrations'], key=lambda key: key != 'scheduler'):
        receipt = info['integrations'][name]
        hook = INTEGRATIONS.get(name)
        if hook is None:
            raise manager.Refusal('cannot remove unrecognized integration: ' + name)
        _integration_receipt(receipt)
        plan.append(('integration', name, str(hook.removal_preview(root, receipt))))
    for target in info['targets']:
        p = Path(target)
        owned = _owned_copy(p, info) if info['mode'] == 'copy' else manager.same_link(p, root/'skills/flights')
        plan.append(('target' if owned else 'retain', str(p), 'owned skill' if owned else 'missing or modified'))
    if info['cli']:
        p = Path(info['cli'])
        owned = manager.same_link(p, root/'bin/flights')
        plan.append(('link' if owned else 'retain', str(p), 'owned command' if owned else 'missing or modified'))
    for p in map(Path, info['guidance']):
        try:
            updated = manager.guidance_bytes(p, remove=True)
            owned = p.is_file() and updated != p.read_bytes()
        except (manager.Refusal, UnicodeError):
            owned = False
        plan.append(('guidance' if owned else 'retain', str(p), 'owned activation block' if owned else 'missing or modified'))
    owned_root = _owned_checkout(root, info)
    plan.append(('checkout' if owned_root else 'retain', str(root), 'managed checkout' if owned_root else 'checkout modified'))
    return plan


def _uninstall():
    with manager.mutation_lock():
        info = manager.load_receipt()
        plan = _removal_plan(info)
        lines = ['{}: {} ({})'.format(*item) for item in plan]
        lines.append('Private data and backups are retained.')
        print('Removal preview:\n' + '\n'.join(lines), flush=True)
        if not _confirm('Remove flights?', '\n'.join(lines)):
            print('Removal cancelled; nothing changed.')
            return 0
        if manager.load_receipt() != info or _removal_plan(info) != plan:
            raise manager.Refusal('installation changed during confirmation; review removal again')
        # An integration removes its own jobs, grants and registrations before the pack.
        for kind, name, detail in plan:
            if kind == 'integration':
                INTEGRATIONS[name].remove(manager.ROOT, info['integrations'][name])
                del info['integrations'][name]
                manager.write_receipt(manager.ROOT, info)
                print('removed integration:', name)
        for kind, name, detail in plan:
            path = Path(name)
            if kind == 'target':
                if path.is_symlink():
                    path.unlink()
                else:
                    shutil.rmtree(path)
            elif kind == 'link':
                path.unlink()
            elif kind == 'guidance':
                manager.atomic(path, manager.guidance_bytes(path, remove=True))
            elif kind == 'retain':
                print('retained:', name, '(' + detail + ')')
                continue
            elif kind == 'checkout':
                continue
            else:
                continue
            print('removed:', name)
        if any(item[0] == 'checkout' for item in plan) and _owned_checkout(manager.ROOT, info):
            shutil.rmtree(manager.ROOT)
            manager.receipt_anchor(manager.ROOT).unlink(missing_ok=True)
            print('removed managed checkout:', manager.ROOT)
        print('Private data and backups retained. Restart running agent sessions.')
        return 0


def main(argv):
    command = argv[0]
    args = _parser(command).parse_args(argv[1:])
    if command in ('status', 'doctor'):
        return _report(command, args.json)
    if command == 'setup':
        return _setup(args.component)
    return _uninstall()
