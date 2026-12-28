"""Qualified OMP entry point for local planning and attended, signed-out reads.

No global agent configuration is installed. The registration is an owned,
root-relative qualification record, consumed only by ``flights session``.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import threading
import subprocess
import sys
import tempfile

from flights import manager

SCHEMA = 'flights/integration-host-v1'
RECORD = '.git/flights-host.json'
EXTENSION = 'host/omp.mjs'
TOOLS = ['flights_board', 'flights_guide', 'flights_local', 'flights_public']
PROOF_MODEL = 'openai-codex/gpt-6.3-astra'
REMEDY = 'Run flights setup host to qualify the installed OMP; restart flights session.'


def _hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _file(root, relative):
    path = root / relative
    if path.resolve() != path or not path.is_file():
        raise manager.Refusal('host asset missing or linked outside its managed path: ' + relative)
    return path


def _snapshot(root):
    identity = manager.identity(root)
    files = [Path('bin/flights'), Path(EXTENSION)]
    files.extend(path.relative_to(root) for path in sorted((root / 'flights').glob('*.py')))
    files.extend(path.relative_to(root) for path in sorted((root / 'scripts').glob('*.py')))
    files.extend(path.relative_to(root) for path in sorted((root / 'native').glob('*.swift')))
    files.extend(path.relative_to(root) for path in sorted((root / 'skills/flights').rglob('*')) if path.is_file())
    assets = {path.as_posix(): _hash(_file(root, path.as_posix())) for path in files}
    return {'identity': {key: identity[key] for key in ('version', 'revision', 'digest')}, 'assets': assets}


def _environment(home):
    # Never inherit provider keys, brokers, preloads, proxy URLs or agent settings.
    path = str(Path(sys.executable).resolve().parent) + ':/usr/bin:/bin:/usr/sbin:/sbin'
    return {'HOME': str(home), 'PATH': path, 'TMPDIR': str(home),
            'XDG_CONFIG_HOME': str(home / 'config'), 'XDG_CACHE_HOME': str(home / 'cache'),
            'XDG_DATA_HOME': str(home / 'data'), 'XDG_STATE_HOME': str(home / 'state'),
            'PI_CONFIG_DIR': str(home / '.omp'), 'PI_CODING_AGENT_DIR': str(home / '.omp/agent'),
            'PI_NO_TITLE': '1', 'PI_AUTO_QA': '0', 'NO_COLOR': '1',
            'OMP_DAEMON_DIR': str(home / 'daemon'), 'OMP_DAEMON_IDLE_GRACE_MS': '1',
            'TERM': os.environ.get('TERM', 'xterm-256color'), 'LANG': 'en_US.UTF-8'}


def _omp():
    executable = shutil.which('omp')
    if not executable:
        raise manager.Refusal('OMP is not installed. ' + REMEDY)
    executable = Path(executable).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='flights-omp-version-') as temporary:
        home = Path(temporary)
        try:
            result = subprocess.run([str(executable), '--version'], cwd=home,
                                    env=_environment(home), capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise manager.Refusal('Cannot identify the actual OMP executable. ' + REMEDY) from exc
    version = result.stdout.strip()
    match = re.fullmatch(r'omp/(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9.-]+)?', version)
    if result.returncode or not match or tuple(map(int, match.groups())) < (19, 8, 14):
        raise manager.Refusal('OMP 19.8.14 or later with trusted-extension isolation is required.')
    return {'executable': str(executable), 'version': version, 'sha256': _hash(executable)}


def _command(root, omp, rpc, model=PROOF_MODEL):
    command = [omp['executable'], '--trusted-extension', str(root / EXTENSION),
               '--tools', ','.join(TOOLS), '--only-mcp', '__flights_no_mcp__',
               '--no-skills', '--no-rules', '--no-context-files', '--no-lsp',
               '--no-pty', '--no-session', '--no-title', '--offline', '--no-prewalk',
               '--model', model,
               '--system-prompt', 'Start with flights_guide SKILL.md. Use flights_local for sanitized planning. '
               'Use flights_public for requested public reads after the relevant leaf. Discover directed schedules before pricing. '
               'Use flights_board for a requested offline comparison window only. '
               'The operator must confirm on this Mac. No accounts, private data, holds or purchases.']
    if rpc:
        command.extend(['--mode', 'rpc', '--no-ui'])
    return command


def _launch_environment(home, root, snapshot, proof_fd, guide=None):
    env = _environment(home)
    cli_env = {'HOME': str(Path.home()), 'PATH': env['PATH']}
    for name in ('XDG_STATE_HOME', 'XDG_DATA_HOME', 'FLIGHTS_HOME'):
        if os.environ.get(name):
            cli_env[name] = os.environ[name]
    env.update(FLIGHTS_HOST_ROOT=str(root), FLIGHTS_HOST_SNAPSHOT=_json(snapshot),
               FLIGHTS_HOST_CLI_ENV=_json(cli_env), FLIGHTS_HOST_PROOF_FD=str(proof_fd))
    if guide is not None:
        env['FLIGHTS_HOST_GUIDE'] = _json(guide)
    return env


def _serve(channel, current):
    """Only this session's inherited descriptor, never a filesystem socket."""
    from flights import public_search
    from flights.board import BoardSession
    with channel.makefile('rb') as stream, closing(BoardSession()) as board:
        while True:
            raw = stream.readline(8193)
            if not raw or len(raw) > 8192 or not raw.endswith(b'\n'):
                return
            if raw == b'flights-channel/v1\n':
                reply = b'ready'
            else:
                # No host tool, environment flag or JSON field can supply current().
                reply = _json(public_search.respond(raw, current, board)).encode()
            channel.sendall(len(reply).to_bytes(4, 'big') + reply)


def _session(command, home, env, proof, current, frames=None):
    # Startup probes exercise the same transport without granting live access.
    local, remote = socket.socketpair()
    with local, remote:
        kwargs = {} if frames is None else dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                stderr=subprocess.PIPE, text=True)
        env['FLIGHTS_HOST_CHANNEL_FD'] = str(remote.fileno())
        with subprocess.Popen(command, cwd=home, env=env, pass_fds=(proof.fileno(), remote.fileno()),
                              **kwargs) as process:
            remote.close()
            def serve():
                try:
                    _serve(local, lambda: process.poll() is None and current())
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    local.close()
            server = threading.Thread(target=serve, daemon=True)
            server.start()
            try:
                if frames is None:
                    return process.wait()
                stdout, stderr = process.communicate(frames, timeout=25)
                return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                if local.fileno() >= 0:
                    try:
                        local.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                server.join(timeout=1)


def _probe(root, omp, snapshot, guide=None):
    # Closing stdin drains RPC after session_start, without a model prompt.
    with tempfile.TemporaryDirectory(prefix='flights-omp-proof-') as temporary:
        home = Path(temporary)
        with tempfile.TemporaryFile() as proof:
            env = _launch_environment(home, root, snapshot, proof.fileno(), guide)
            frames = '\n'.join(_json(frame) for frame in (
                {'id': 'state', 'type': 'get_state'},
                # Wait for startup discovery to settle before disposing its
                # isolated home; this performs no model inference.
                {'id': 'models', 'type': 'get_available_models'},
                {'id': 'shell-denial', 'type': 'bash', 'command': 'printf flights-host-shell-probe'},
            )) + '\n'
            try:
                # Permit the isolated daemon's local socket, not network traffic.
                # Blocking its bind leaves a detached startup-failure writer
                # racing teardown of this short-lived home.
                profile = '(version 1)(allow default)(deny network*)(allow network* (local unix-socket) (remote unix-socket))'
                command = ['/usr/bin/sandbox-exec', '-p', profile]
                process = _session(command + _command(root, omp, True), home, env, proof, lambda: False, frames)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise manager.Refusal('OMP qualification did not complete without model calls. ' + REMEDY) from exc
            proof.seek(0)
            raw = proof.read(256 * 1024 + 1)
    events = []
    try:
        events = [json.loads(line) for line in raw.splitlines()]
        frames = [json.loads(line) for line in process.stdout.splitlines() if line.startswith('{')]
        loaded = next(event for event in events if event.get('type') == 'qualified')
        shell = next(frame for frame in frames if frame.get('id') == 'shell-denial')
        ready = any(frame.get('type') == 'ready' for frame in frames)
        errors = any(frame.get('type') in ('extension_error', 'agent_start') for frame in frames)
        if (process.returncode != 0 or len(raw) > 256 * 1024 or not ready or errors
                or shell.get('data', {}).get('output') != 'flights: generic execution denied'
                or loaded.get('active_tools') != TOOLS or loaded.get('identity') != snapshot['identity']
                or loaded.get('denied') != ['bash', 'read', 'write', 'edit', 'eval', 'browser', 'task', 'indirect', 'forged_approval']):
            raise ValueError('incomplete host proof')
    except (ValueError, KeyError, StopIteration, TypeError) as exc:
        reason = next((event.get('reason') for event in events if event.get('type') == 'denied'), None)
        detail = (': ' + reason) if isinstance(reason, str) else ''
        raise manager.Refusal('OMP failed the restricted-tool or extension-load proof' + detail + '. ' + REMEDY) from exc
    return loaded


def _record(root, receipt):
    if (not isinstance(receipt, dict) or receipt.get('schema') != SCHEMA
            or receipt.get('paths') != [RECORD] or not isinstance(receipt.get('ownership'), dict)
            or receipt['ownership'].keys() != {RECORD}):
        raise manager.Refusal('invalid host ownership receipt')
    path = _file(root, RECORD)
    if _hash(path) != receipt['ownership'][RECORD]:
        raise manager.Refusal('host registration changed; refusing to replace or remove it')
    try:
        record = json.loads(path.read_text())
    except (ValueError, UnicodeError) as exc:
        raise manager.Refusal('unreadable host registration') from exc
    if (not isinstance(record, dict) or record.get('schema') != 'flights/host-qualification-v1'
            or not isinstance(record.get('snapshot'), dict)
            or receipt.get('digest') != hashlib.sha256(_json(record['snapshot']).encode()).hexdigest()
            or receipt.get('version') != record.get('omp', {}).get('version')):
        raise manager.Refusal('host qualification and ownership receipt differ')
    return record


def preview(root, previous):
    root = Path(root).resolve()
    if sys.platform != 'darwin':
        raise manager.Refusal('The host pilot is qualified only on macOS.')
    if previous is not None:
        _record(root, previous)
    elif os.path.lexists(root / RECORD):
        raise manager.Refusal('unowned host registration already exists')
    omp = _omp()
    snapshot = _snapshot(root)
    return {'component': 'host', 'host': omp, 'identity': snapshot['identity'],
            'digest': hashlib.sha256(_json(snapshot).encode()).hexdigest(),
            'paths': [RECORD], 'tools': TOOLS[:], 'mode': 'local-and-attended-public',
            'scope': 'Isolated OMP invocation only; no global agent configuration or credentials.'}


def setup(root, previous):
    root = Path(root).resolve()
    expected = preview(root, previous)
    snapshot = _snapshot(root)
    proof = _probe(root, expected['host'], snapshot)
    if preview(root, previous) != expected:
        raise manager.Refusal('host changed during qualification; rerun setup')
    record = {'schema': 'flights/host-qualification-v1', 'omp': expected['host'],
              'snapshot': snapshot, 'proof': proof, 'mode': 'local-and-attended-public'}
    manager.save(root / RECORD, record)
    os.chmod(root / RECORD, 0o600)
    return {'schema': SCHEMA, 'version': expected['host']['version'], 'paths': [RECORD],
            'ownership': {RECORD: _hash(root / RECORD)}, 'digest': expected['digest'],
            'mode': 'local-and-attended-public'}


def update(root, previous):
    """Qualify a staged revision before activation; return its replacement receipt.

    The updater must carry the previous owned registration into the stage, invoke
    this using the candidate's interpreter/module, and publish both this returned
    receipt and the staged registration atomically with the candidate checkout.
    This hook performs no data migration and never enrolls another component.
    """
    return setup(root, previous)


def check(root, receipt):
    try:
        root = Path(root).resolve()
        record = _record(root, receipt)
        if record['omp'] != _omp() or record['snapshot'] != _snapshot(root):
            raise manager.Refusal('OMP version, executable, engine or loaded guide revision drifted')
        cause, ok = 'qualified isolated OMP; public reads require separate browser setup and confirmation', True
    except (manager.Refusal, OSError, ValueError, KeyError, TypeError) as exc:
        cause, ok = str(exc), False
    return [{'capability': 'host', 'ok': ok, 'cause': cause,
             'remedy': '' if ok else REMEDY, 'optional': False}]


def removal_preview(root, receipt):
    _record(Path(root).resolve(), receipt)
    return {'registration': RECORD, 'action': 'remove owned host registration'}


def remove(root, receipt):
    root = Path(root).resolve()
    _record(root, receipt)
    (root / RECORD).unlink()


def launch(argv):
    parser = argparse.ArgumentParser(prog='flights session')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--rpc', action='store_true', help='controlled OMP RPC transport')
    mode.add_argument('--qualify', action='store_true', help='repeat model-free qualification')
    mode.add_argument('--guide', help='read a linked guide through the actual OMP extension')
    parser.add_argument('--from', dest='parent', help='previously linked guide for --guide')
    parser.add_argument('--model', default=PROOF_MODEL,
                        help='provider/model for this session; no credentials or settings are retained')
    args = parser.parse_args(argv)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9._:+-]{0,127}', args.model):
        raise manager.Refusal('Use an explicit provider/model identifier, not a path or credential.')
    if args.parent and not args.guide:
        raise manager.Refusal('--from requires --guide')
    root = manager.ROOT.resolve()
    info = manager.load_receipt(root)
    receipt = info['integrations'].get('host')
    checks = check(root, receipt)
    if not all(item['ok'] for item in checks):
        raise manager.Refusal(checks[0]['cause'] + '. ' + REMEDY)
    record = _record(root, receipt)
    guide = {'path': args.guide, **({'from': args.parent} if args.parent else {})} if args.guide else None
    proof = _probe(root, record['omp'], record['snapshot'], guide)
    if args.qualify or args.guide:
        print(json.dumps(proof['guide'] if args.guide else proof, sort_keys=True))
        return 0
    with tempfile.TemporaryDirectory(prefix='flights-omp-session-') as temporary:
        home = Path(temporary)
        with tempfile.TemporaryFile() as output:
            env = _launch_environment(home, root, record['snapshot'], output.fileno())
            def current():
                live = manager.load_receipt(root)['integrations'].get('host')
                return live == receipt and check(root, live)[0]['ok']
            return _session(_command(root, record['omp'], args.rpc, args.model), home, env, output, current)
