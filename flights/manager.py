"""Distribution primitives shared by bootstrap and the installed manager."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from scripts.validate_pack import frontmatter, validate

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = 'https://github.com/robertelee78/flights.git'
RECEIPT = '.flights-install.json'
MANAGED = '.git/flights-install.json'
BEGIN = '<!-- flights:activation:begin -->'
END = '<!-- flights:activation:end -->'
GUIDANCE = f'{BEGIN}\nFor flight planning, open the flights skill first, then only the guide for the current decision. The traveler alone makes purchases.\n{END}\n'


class Refusal(Exception):
    pass


class Busy(Refusal):
    pass


def configured(name, fallback):
    return Path(os.environ.get(name) or fallback).expanduser().absolute()


def managed_root():
    return configured('FLIGHTS_HOME', configured('XDG_DATA_HOME', Path.home()/'.local/share')/'flights')


def state_dir():
    return configured('XDG_STATE_HOME', Path.home()/'.local/state')/'flights'


def git(root, *args):
    return subprocess.run(['git', '--no-optional-locks', '-C', root, *args], check=True, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()


def digest(tree):
    h = hashlib.sha256()
    for p in sorted(tree.rglob('*')):
        if p.is_symlink():
            raise Refusal('unexpected link in skill: ' + str(p))
        if p.is_file() and p != tree/RECEIPT and '__pycache__' not in p.parts and p.suffix not in {'.pyc', '.pyo'}:
            h.update(p.relative_to(tree).as_posix().encode() + b'\0')
            h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def identity(root):
    tree = root/'skills/flights'
    meta, _ = frontmatter((tree/'SKILL.md').read_text())
    version = meta.get('metadata.version')
    if not version:
        raise Refusal('missing flights skill version')
    tracked = (root/'.git').exists()
    return dict(source=str(root), version=version, digest=digest(tree),
                revision=git(root, 'rev-parse', 'HEAD') if tracked else 'unversioned',
                dirty=bool(tracked and git(root, 'status', '--porcelain', '--untracked-files=all')))


def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        stage = Path(tmp.name)
        try:
            tmp.write(content)
            tmp.flush()
            if path.exists():
                os.fchmod(tmp.fileno(), stat.S_IMODE(path.stat().st_mode))
            os.fsync(tmp.fileno())
            os.replace(stage, path)
        finally:
            stage.unlink(missing_ok=True)


def save(path, value):
    atomic(path, (json.dumps(value, sort_keys=True, indent=2)+'\n').encode())


def receipt_anchor(root):
    return state_dir() / ('receipt-' + hashlib.sha256(os.fsencode(root)).hexdigest())


def write_receipt(root, info):
    """Bind the complete enrollment, not just the upstream URL."""
    receipt = root / MANAGED
    save(receipt, info)
    atomic(receipt_anchor(root), hashlib.sha256(receipt.read_bytes()).hexdigest().encode())


def load_receipt(root=ROOT):
    path = root / MANAGED
    anchor = receipt_anchor(root)
    if not path.is_file() or path.is_symlink() or (root/'.git').is_symlink():
        raise Refusal('not a managed flights checkout; use the one-line installer')
    try:
        content = path.read_bytes()
        if anchor.is_symlink() or anchor.read_text() != hashlib.sha256(content).hexdigest():
            raise Refusal('managed receipt changed; inspect enrollment before continuing')
        info = json.loads(content)
        if (info['schema'] != 'flights/install-v1' or info['source'] != str(root)
                or info['remote'] != 'origin' or info['url'] != ORIGIN or info['branch'] != 'main'
                or info['mode'] not in {'link', 'copy'} or not info['targets']
                or not isinstance(info['integrations'],dict) or info['dirty'] is not False):
            raise Refusal('invalid managed checkout identity')
        for p in info['targets'] + info['guidance'] + ([info['cli']] if info['cli'] else []):
            if not Path(p).is_absolute() or Path(p).parent.resolve() != Path(p).parent:
                raise Refusal('managed destination moved')
        return info
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise Refusal('unreadable managed installation receipt or ownership record') from exc


@contextmanager
def mutation_lock():
    state = state_dir()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state/'mutation.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy('another flights operation is running') from None
        # Kernel ownership ends with the process, even on an unclean exit.
        lock.seek(0)
        lock.truncate()
        lock.write(f'{os.getpid()} {time.time_ns()}\n')
        lock.flush()
        yield lock


def targets(args):
    home = Path.home()
    roots = {'agents': (configured('AGENTS_SKILLS_DIR', home/'.agents/skills'), None),
             'codex': (configured('CODEX_HOME', home/'.codex')/'skills', 'AGENTS.md'),
             'claude': (configured('CLAUDE_CONFIG_DIR', home/'.claude')/'skills', 'CLAUDE.md'),
             'opencode': (configured('XDG_CONFIG_HOME', home/'.config')/'opencode/skills', 'AGENTS.md')}
    guides, paths = set(), set()
    for key in args.presets.split(','):
        key = key.strip()
        if key == 'none':
            continue
        if key != 'all' and key not in roots:
            raise Refusal('unknown preset: '+key)
        for directory, guide in roots.values() if key == 'all' else [roots[key]]:
            paths.add(directory.resolve()/'flights')
            if guide and not args.no_guidance:
                guides.add(directory.parent.resolve()/guide)
    paths.update(p.expanduser().resolve()/'flights' for p in args.target_dir)
    if not paths:
        raise Refusal('no target directories selected')
    return dict(targets=sorted(map(str, paths)), guidance=sorted(map(str, guides)),
                cli=None if args.no_cli else str(args.bin_dir.expanduser().resolve()/'flights'),
                mode='copy' if args.copy else 'link')


def guidance_bytes(path, *, remove=False):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise Refusal(f'unsafe guidance path: {path}')
    text = path.read_bytes().decode() if path.exists() else ''
    nl = '\r\n' if '\r\n' in text else '\n'
    block = GUIDANCE.replace('\n', nl)
    if BEGIN in text or END in text:
        if text.count(BEGIN) != 1 or text.count(END) != 1 or block not in text:
            raise Refusal(f'modified or malformed activation block: {path}')
        if remove:
            text = text.replace(block, '')
    elif not remove:
        text += (nl if text and not text.endswith('\n') else '') + block
    return text.encode()


def same_link(path, source):
    return path.is_symlink() and path.resolve() == source.resolve()


def matches_copy(path, info):
    if path.is_symlink() or not path.is_dir() or not (path/RECEIPT).is_file():
        return False
    try:
        return json.loads((path/RECEIPT).read_text()) == copy_receipt(info) and digest(path) == info['digest']
    except (OSError, ValueError, Refusal):
        return False


def copy_receipt(info):
    return {k: info[k] for k in ('schema','mode','source','version','revision','digest','dirty')}


def preflight(info, replace=False):
    root = Path(info['source'])
    destinations = [(Path(t), root/'skills/flights', info['mode']) for t in info['targets']]
    if info['cli']:
        destinations.append((Path(info['cli']), root/'bin/flights', 'link'))
    files = [p for p, _, _ in destinations] + list(map(Path, info['guidance']))
    for i,p in enumerate(files):
        if p.is_relative_to(root) or root.is_relative_to(p) or any(p.is_relative_to(q) or q.is_relative_to(p) for q in files[:i]):
            raise Refusal(f'overlapping installation paths: {p}')
        parent = next(a for a in p.parents if a.exists())
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            raise Refusal(f'unwritable installation target: {p}')
    changes = []
    for path, source, mode in destinations:
        current = matches_copy(path, info) if mode == 'copy' else same_link(path, source)
        if current:
            continue
        if os.path.lexists(path) and not replace:
            raise Refusal(f'conflict at {path}; --replace preserves a backup')
        changes.append((path, source, mode))
    for path in map(Path, info['guidance']):
        updated = guidance_bytes(path)
        if not path.exists() or path.read_bytes() != updated:
            changes.append((path, updated, 'guidance'))
    return changes


def activate(info, changes):
    previous = []
    try:
        for path, source, mode in changes:
            path.parent.mkdir(parents=True, exist_ok=True)
            backup = None
            if os.path.lexists(path):
                backups = state_dir()/'backups'
                backups.mkdir(parents=True, exist_ok=True)
                backup = Path(tempfile.mkdtemp(prefix=time.strftime('%Y%m%d-%H%M%S-'),dir=backups))/path.name
                if mode == 'guidance':
                    shutil.copy2(path, backup)
                else:
                    shutil.move(path, backup)
                print('backup', backup)
            if mode == 'guidance':
                atomic(path, source)
                previous.append((path, backup))
            elif mode == 'copy':
                previous.append((path, backup))
                shutil.copytree(source, path, ignore=shutil.ignore_patterns('__pycache__','*.pyc','*.pyo',RECEIPT))
                save(path/RECEIPT, copy_receipt(info))
            elif mode == 'link':
                previous.append((path, backup))
                path.symlink_to(source)
            print('install', path)
        if preflight(info):
            raise Refusal('installation readback differs')
    except BaseException:
        failed = []
        for path, backup in reversed(previous):
            try:
                if not path.is_symlink() and path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
                if backup:
                    shutil.move(backup, path)
            except OSError:
                failed.append(str(backup or path))
        if failed:
            raise Refusal('restore these installation backups manually: '+', '.join(failed))
        raise


def install(argv):
    parser = argparse.ArgumentParser(prog='install.sh')
    parser.add_argument('--source', type=Path)
    parser.add_argument('--presets', '--targets', default='all')
    parser.add_argument('--target-dir', type=Path, action='append', default=[])
    parser.add_argument('--bin-dir', type=Path, default=configured('FLIGHTS_BIN_DIR', Path.home()/'.local/bin'))
    parser.add_argument('--no-guidance', action='store_true', default=os.getenv('FLIGHTS_GUIDANCE')=='0')
    for switch in ('no-cli','copy','replace'):
        parser.add_argument('--'+switch, action='store_true')
    args = parser.parse_args(argv)
    if not args.source and ROOT != managed_root().resolve() and not (
            ROOT.name == 'repo' and ROOT.parent.name.startswith('.flights.')
            and ROOT.parent.parent == managed_root().resolve().parent):
        raise Refusal('run the supplied installer for a managed installation')
    if os.getenv('FLIGHTS_GUIDANCE','1') not in ('0','1'):
        raise Refusal('FLIGHTS_GUIDANCE must be 0 or 1')
    managed = args.source is None
    root = managed_root().resolve() if managed else args.source.resolve()
    if managed and root == ROOT and not argv:
        from flights.update import update
        return update([])
    with mutation_lock():
        problems = validate(ROOT/'skills/flights')
        if problems:
            raise Refusal('; '.join(problems))
        ident = identity(ROOT)
        if not os.access(ROOT/'bin/flights', os.X_OK):
            raise Refusal('bin/flights must be executable')
        if managed:
            if git(ROOT,'config','--get','remote.origin.url')!=ORIGIN or git(ROOT,'branch','--show-current')!='main' or ident['dirty']:
                raise Refusal('unexpected managed checkout, origin, branch or local changes')
            if root == ROOT:
                old = load_receipt(root)
                if any(old.get(k)!=v for k,v in ident.items()) or old.get('url')!=ORIGIN:
                    raise Refusal('managed receipt mismatch')
            elif os.path.lexists(root):
                raise Refusal('managed checkout destination already exists')
        elif ROOT != root:
            raise Refusal('unexpected source path')
        ident['source'] = str(root)
        info = dict(ident, schema='flights/install-v1', **targets(args))
        if managed:
            info.update(remote='origin', url=ORIGIN, branch='main', integrations={})
            if ROOT == root:
                if any(old.get(k)!=v for k,v in targets(args).items()):
                    raise Refusal('managed target selection changed; preserve the enrolled destinations')
                info['integrations']=old.get('integrations',{})
        changes = preflight(info, args.replace)
        new_checkout = managed and ROOT!=root
        if new_checkout:
            ROOT.rename(root)
        try:
            if managed and new_checkout:
                write_receipt(root, info)
            activate(info,changes)
        except BaseException:
            if new_checkout:
                receipt_anchor(root).unlink(missing_ok=True)
                root.rename(ROOT)
            raise
        channel = 'managed' if managed else 'development'
        print(f"flights {info['version']} {channel} {info['mode']} from {root} at {info['revision']} ({'dirty' if info['dirty'] else 'clean'}); digest {info['digest']}")
        if changes:
            print('Restart running agent sessions to refresh skill discovery.')
        if info['cli'] and str(Path(info['cli']).parent) not in os.get_exec_path():
            print('Add this directory to PATH:', Path(info['cli']).parent)


def prepare_update_integrations(before, candidate, staged_root):
    """Qualify enrolled components in the staged generation, never in the live checkout."""
    if set(before['integrations']) - {'host','browser','scheduler','safari'} or sys.version_info < (3, 12):
        raise Refusal('enrolled integrations need a qualified update handler')
    probe = '''import json,sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from flights import host, browser_setup, safari_setup
previous = json.load(sys.stdin)
result = {}
if 'scheduler' in previous:
    from flights import scheduler
    result['scheduler'] = scheduler.update(root, previous['scheduler'])
for name, hook in [('safari', safari_setup), ('host', host), ('browser', browser_setup)]:
    if name in previous:
        result[name] = hook.update(root, previous[name])
print(json.dumps(result))
'''
    # Keep the update lock alive in the staged qualifier if the launcher dies.
    from flights.update import _run
    try:
        process = _run([sys.executable, '-IB', '-c', probe, staged_root],
                       input=json.dumps(before['integrations']), capture_output=True,
                       text=True, timeout=900)
    except subprocess.TimeoutExpired as exc:
        raise Refusal('staged integration qualification timed out; no enrolled integration was activated') from exc
    if process.returncode:
        raise Refusal('staged integration failed qualification; close enrolled browser support, provide required signing locally, and inspect flights doctor')
    return json.loads(process.stdout)


def controlled_browser():
    """An operator command, never a destination or arbitrary browser tool."""
    from flights import browser_setup
    from flights.broker import EXTENSION_ORIGIN
    with mutation_lock():
        info = load_receipt()
        receipt = info['integrations'].get('browser')
        if not receipt:
            raise Refusal('run flights setup browser to enroll the dedicated runtime')
        checks = browser_setup.check(ROOT, receipt)
        if not checks[0]['ok']:
            raise Refusal(checks[0]['cause'])
        paths = browser_setup.paths(ROOT, receipt)
        args = [paths['chromium'], '--user-data-dir='+paths['profile'],
                '--disable-extensions-except='+paths['extension'],
                '--load-extension='+paths['extension'], '--no-first-run',
                '--no-default-browser-check', '--disable-background-networking',
                EXTENSION_ORIGIN+'control.html']
        return subprocess.run(args, env=browser_setup.launch_environment(paths),
                              cwd=paths['home'], stderr=subprocess.DEVNULL).returncode


def controlled_safari(action, site):
    """Operator-only fixed-site commands, never exposed through the model engine."""
    from flights import safari_setup
    from flights.update import pending_update
    with mutation_lock():
        if pending_update():
            raise Refusal('finish the interrupted update before using Safari support')
        info = load_receipt()
        receipt = info['integrations'].get('safari')
        if receipt is None:
            raise Refusal('run flights setup safari to enroll the optional signed app')
        return safari_setup.operator(ROOT, receipt, action, site)


def main(argv):
    try:
        if argv[:1] != ['update'] and argv != ['_install']:
            from flights.update import pending_update
            if pending_update():
                raise Refusal('interrupted update; run flights update to recover')
        if argv[:1] == ['_install']:
            return install(argv[1:]) or 0
        elif argv[:1] == ['update']:
            from flights.update import update
            return update(argv[1:]) or 0
        elif argv[:1] in (['local'], ['session'], ['preferences']):
            if sys.version_info < (3, 12):
                raise Refusal('use Python 3.12 or later for the local engine')
            if argv[0] == 'preferences':
                from flights.intent import preferences
                return preferences(argv[1:])
            if argv == ['local']:
                from flights.engine import local
                return local()
            if argv[0] == 'session':
                from flights.host import launch
                return launch(argv[1:]) or 0
            raise Refusal('flights local takes one JSON request on stdin')
        elif argv == ['tick']:
            from flights.watches import tick
            return tick()
        elif argv[:1] == ['public']:
            print(json.dumps({'schema': 'flights/v1', 'status': 'blocked',
                              'reason': 'qualified-session-required', 'next': 'Use flights session.'}))
            return 2
        elif argv[:1] == ['capabilities']:
            from flights.capabilities import main as capabilities
            return capabilities(argv[1:])
        elif argv[:2] == ['safari', 'build'] and len(argv) == 3:
            with mutation_lock():
                if pending_update():
                    raise Refusal('finish the interrupted update before building Safari support')
                output = Path(argv[2]).expanduser().absolute()
                if output.resolve().is_relative_to(ROOT):
                    raise Refusal('choose a build destination outside the Flights checkout')
                from flights.safari_setup import _command, PRODUCT
                result = _command([ROOT/'browser/native/build.sh', output], timeout=600)
                if result.returncode:
                    raise Refusal('Safari build failed; inspect Xcode locally. Signing output is withheld.')
                print('Built:', output / PRODUCT)
                return 0
        elif len(argv) == 3 and argv[0] == 'safari' and argv[1] in ('status', 'open', 'match') and argv[2] in ('delta', 'virgin'):
            return controlled_safari(argv[1], argv[2])
        elif len(argv) == 3 and argv[0] == 'safari' and argv[1] == 'research' and argv[2] in ('delta', 'virgin'):
            if sys.version_info < (3, 12):
                raise Refusal('use Python 3.12 or later for the local engine')
            from flights import safari_research
            return safari_research.main(argv[2])
        elif argv == ['browser']:
            return controlled_browser()
        elif argv == ['version']:
            print(json.dumps(identity(ROOT), sort_keys=True))
        elif argv in ([], ['help'], ['--help']):
            print('Usage: flights version | update [--check] [--no-guidance] [--verbose] | help\n'
                  '       flights status [--json] | doctor [--json] | setup COMPONENT | uninstall\n'
                  '       flights safari build OUTPUT_DIRECTORY | safari {status,open,match} {delta,virgin}\n'
                  '       flights safari research {delta,virgin} < inquiry.json\n'
                  '       flights local < request.json | session | browser | preferences {view,apply,correct,revoke,forget}\n'
                  '       flights capabilities [status|disable|enable] [--site SITE] [--json] | tick')
        elif argv[0] in ('status', 'doctor', 'setup', 'uninstall'):
            from flights.lifecycle import main as lifecycle
            return lifecycle(argv)
        else:
            raise Refusal('unknown command; run flights help')
        return 0
    except Busy as e:
        print(e, file=sys.stderr)
        return 75
    except (Refusal, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
    except (OSError, subprocess.CalledProcessError) as e:
        print(f'flights operation failed: {e}', file=sys.stderr)
        return 1
