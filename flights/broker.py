"""Synthetic-only, native-message browser authority. No airline adapter is qualified.

The capability gate may consume ``capabilities()`` and sanitized ``records``.
Nothing in the model-facing engine can mint or import a browser grant.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import struct
import sys
import time

from flights.private import dialog
from flights.capabilities import Matrix, SITE, fixture_context
from flights.manager import Refusal
import sqlite3

EXTENSION_ID = 'ncaofbaljlkhhciigcdmdpijineiegcj'
EXTENSION_ORIGIN = 'chrome-extension://' + EXTENSION_ID + '/'
FIXTURE_URL = EXTENSION_ORIGIN + 'fixture.html'
PROTOCOL = 'flights-browser/v1'
MAX_MESSAGE = 16384
VERSION = '0.1.0'
ACTIONS = {
    'search': ('research', 'selected'),
    'revalidate': ('selected', 'revalidated'),
    'passenger': ('revalidated', 'revalidated'),
    'seat': ('revalidated', 'preparing'),
    'review': ('preparing', 'review'),
}
SAFE_STATES = {'research', 'selected', 'revalidated', 'preparing', 'review'}
SNAPSHOT_FIELDS = {'state', 'revision', 'party', 'total', 'currency', 'seat', 'account', 'passenger',
                   'transfer', 'equipment'}


class Denied(ValueError):
    """A payload-free, stable reason code."""


def capabilities():
    """#20 boundary: technical synthetic evidence is not live qualification."""
    return {'adapter': 'controlled-fixture', 'version': VERSION,
            'scope': 'synthetic-only', 'live': False, 'background': False,
            'actions': sorted(ACTIONS), 'origin': EXTENSION_ORIGIN,
            'states': sorted(SAFE_STATES), 'authority': 'local-dialog-only'}


def _snapshot(value):
    if not isinstance(value, dict) or value.keys() != SNAPSHOT_FIELDS:
        raise Denied('untrusted_observation')
    if (value['state'] not in SAFE_STATES or value['revision'] != 'r1'
            or type(value['party']) is not int or value['party'] != 2
            or type(value['total']) is not int or value['total'] != 120000
            or value['currency'] != 'USD' or value['seat'] not in {'none', 'window'}
            or value['account'] != 'anonymous'
            or value['passenger'] not in {'none', 'confirmed'}
            or value['transfer'] != 'through' or value['equipment'] != 'a320'):
        raise Denied('selection_mismatch')
    if value['seat'] != ('window' if value['state'] in {'preparing', 'review'} else 'none'):
        raise Denied('selection_mismatch')
    if value['state'] in {'research', 'selected'} and value['passenger'] != 'none':
        raise Denied('selection_mismatch')
    if value['state'] in {'preparing', 'review'} and value['passenger'] != 'confirmed':
        raise Denied('selection_mismatch')
    return dict(value)


class Broker:
    """One native connection, one tab, one expiring workflow, one pending step.

    ``approve`` is a trusted in-process UI dependency, never request data. The
    native entry point always supplies the native macOS dialog. Tests may inject
    a synthetic local surface; that facility is not a native protocol operation.
    """
    def __init__(self, data_dir, *, approve=dialog, fields=None, clock=time.monotonic):
        self.data = Path(data_dir)
        self.approve = approve
        self.fields = fields or (lambda title, detail: dialog(title, detail, profile=True))
        self.clock = clock
        self.tab = None
        self.state = 'stopped'
        self.passenger = False
        self.matrix = Matrix(self.data)
        self.context = fixture_context()
        self.enabled, self.generation = self.matrix.switch()
        self.grant = None
        self.pending = None
        self.records = []
        self.lock = self.data / 'controlled-checkout.lock'

    def _record(self, outcome, reason):
        # Never persist tokens, page text, tab URLs, fields or exception details.
        record = {'adapter': 'controlled-fixture', 'version': VERSION,
                  'state': self.state, 'outcome': outcome, 'reason': reason}
        self.records.append(record)
        return record

    def detach(self, reason='user_control', *, state='stopped'):
        self.grant = None
        self.pending = None
        self.state = state
        return {'status': 'detached', 'reason': reason, 'state': state}

    def _scope(self, msg):
        if (not self.enabled or self.matrix.switch() != (True,self.generation)
                or self.grant is None or self.clock() >= self.grant['until']
                or msg.get('grant') != self.grant['token'] or msg.get('tab') != self.tab
                or msg.get('url') != FIXTURE_URL or msg.get('revision') != 'r1'):
            raise Denied('grant_denied')

    def _activate(self, msg):
        self.enabled, self.generation = self.matrix.switch()
        if not self.enabled:
            raise Denied('site_disabled')
        if (type(msg['tab']) is not int or msg['tab'] < 1 or msg['url'] != FIXTURE_URL
                or msg['version'] != VERSION):
            raise Denied('unapproved_surface')
        snapshot = _snapshot(msg['snapshot'])
        resume = self.state == 'user_control' and self.tab == msg['tab']
        if self.lock.exists() and not resume:
            raise Denied('checkout_locked')
        if snapshot['state'] not in {'research', 'selected', 'revalidated'}:
            raise Denied('fresh_selection_required')
        self.detach('activation')
        if self.approve('Activate controlled browser preparation?',
                        'SYNTHETIC ONLY — Sample Air, itinerary fixture-r1, revision r1.\n'
                        '2 synthetic travelers; USD 1200.00; missing costs: none.\n'
                        'Reversible window-seat edit only. No holds, terms, Continue or purchases.\n'
                        'Resume confirms the anonymous synthetic account and exact selection.') is None:
            return self.detach('activation_cancelled')
        if self.matrix.switch() != (True,self.generation) or self.context != fixture_context():
            raise Denied('grant_denied')
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not resume:
            try:
                fd = os.open(self.lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                raise Denied('checkout_locked') from None
            with os.fdopen(fd, 'w') as stream:
                stream.write('controlled-fixture\n')
        self.tab = msg['tab']
        self.state = snapshot['state']
        self.passenger = snapshot['passenger'] == 'confirmed'
        self.grant = {'token': secrets.token_urlsafe(32), 'until': self.clock() + 300}
        return {'status': 'active', 'grant': self.grant['token'], 'state': self.state}

    def _action(self, msg):
        self._scope(msg)
        if self.pending is not None:
            raise Denied('step_in_flight')
        action = msg['action']
        if action != 'read' and action not in ACTIONS:
            raise Denied('action_denied')
        if action in ACTIONS and ACTIONS[action][0] != self.state:
            raise Denied('state_mismatch')
        if action == 'seat' and not self.passenger:
            raise Denied('passenger_required')
        entry = None
        if action == 'passenger':
            if self.passenger:
                raise Denied('state_mismatch')
            entry = self.fields('Passenger details — this Mac only',
                                'They are entered into this synthetic checkout only.\n'
                                'Nothing is stored, printed or reported.')
            if (not isinstance(entry, dict) or not isinstance(entry.get('name'), str)
                    or not entry['name'].strip() or len(entry['name']) > 120):
                raise Denied('passenger_cancelled')
        nonce = secrets.token_urlsafe(24)
        self.pending = {'nonce': nonce, 'action': action, 'until': self.clock() + 15}
        command = {'status': 'command', 'step': nonce, 'action': action,
                   'tab': self.tab, 'url': FIXTURE_URL, 'revision': 'r1', 'state': self.state}
        if entry is not None:
            command['name'] = entry['name'].strip()
        return command

    def _complete(self, msg):
        self._scope(msg)
        step = self.pending
        self.pending = None  # A timeout, mismatch or duplicate can never replay a click.
        if not step or msg['step'] != step['nonce'] or self.clock() >= step['until']:
            raise Denied('step_denied')
        if msg['operation'] == 'refuse':
            # A trusted adapter could not verify the requested control. Never
            # accept a caller-selected action, reason or positive observation.
            self.matrix.observe(self.context, step['action'], 'blocked', 'page_denied',
                                generation=self.generation)
            raise Denied('page_denied')
        expected = self.state if step['action'] == 'read' else ACTIONS[step['action']][1]
        try:
            observation = _snapshot(msg['snapshot'])
            if observation['state'] != expected:
                raise Denied('postcondition_failed')
            if step['action'] == 'passenger' and observation['passenger'] != 'confirmed':
                raise Denied('postcondition_failed')
        except Denied as exc:
            self.matrix.observe(self.context, step['action'], 'blocked', str(exc), generation=self.generation)
            raise
        self.matrix.observe(self.context, step['action'], 'observed', 'postcondition_verified', generation=self.generation)
        self.state = expected
        self.passenger = observation['passenger'] == 'confirmed'
        if expected == 'review':
            self._record('observed', 'last_nonbinding_review')
            return self.detach('handoff', state='handoff')
        self._record('observed', 'postcondition_verified')
        return {'status': 'ok', 'state': self.state, 'observation': observation}

    def handle(self, msg):
        try:
            if not isinstance(msg, dict) or msg.get('schema') != PROTOCOL:
                raise Denied('protocol_denied')
            op = msg.get('operation')
            fields = {
                'activate': {'tab', 'url', 'version', 'snapshot'},
                'action': {'grant', 'tab', 'url', 'revision', 'action'},
                'complete': {'grant', 'tab', 'url', 'revision', 'step', 'snapshot'},
                'refuse': {'grant', 'tab', 'url', 'revision', 'step'},
                'user_control': set(), 'cancel': set(), 'disable': set(),
                'interrupt': set(), 'abandon': set(), 'status': set(),
            }
            if op not in fields or msg.keys() != fields[op] | {'schema', 'operation'}:
                raise Denied('operation_denied')
            enabled, generation = self.matrix.switch()
            if not enabled or generation != self.generation or self.context != fixture_context():
                self.detach('scope_changed')
            self.enabled = enabled
            if op == 'activate':
                result = self._activate(msg)
            elif op == 'action':
                result = self._action(msg)
            elif op in ('complete', 'refuse'):
                result = self._complete(msg)
            elif op == 'status':
                result = {'status': 'ok', 'state': self.state, 'enabled': self.enabled,
                          'attached': self.grant is not None, 'capability': capabilities()}
            elif op == 'abandon':
                self.detach('abandoned')
                if self.approve('Abandon the controlled checkout?',
                                'Synthetic fixture only. Clears the exclusive local checkout lock; '
                                'does not change or cancel any booking.') is None:
                    result = {'status': 'cancelled', 'state': self.state}
                else:
                    self.lock.unlink(missing_ok=True)
                    result = {'status': 'ok', 'state': self.state}
            else:
                if op == 'disable':
                    self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
                    self.matrix.set_enabled(SITE,False)
                    self.enabled = False
                result = self.detach(op, state='user_control' if op == 'user_control' else 'stopped')
            return dict(schema=PROTOCOL, **result)
        except (Denied, TypeError, KeyError, ValueError, OSError, sqlite3.Error, Refusal) as exc:
            reason = str(exc) if isinstance(exc, Denied) else 'malformed_message'
            self.detach(reason)
            self._record('blocked', reason)
            return {'schema': PROTOCOL, 'status': 'blocked', 'reason': reason, 'state': self.state}


def public_fixture(runtime, *, scenario='normal'):
    """Visible, fresh, signed-out Playwright over pipes; synthetic fixed URL only.

    ``runtime`` is a verified BrowserSetup paths result supplied by the trusted
    controller, never a model request. There is no URL, script or storage input.
    """
    if scenario not in {'normal', 'authentication', 'challenge', 'account', 'cancel'}:
        raise Denied('unsupported_public_scenario')
    from playwright.sync_api import sync_playwright
    import tempfile

    fixture = Path(__file__).resolve().parents[1] / 'browser' / 'fixtures' / 'public.html'
    html = fixture.read_text(encoding='utf-8')
    if scenario in {'authentication', 'challenge', 'account'}:
        html = html.replace('<h1>', '<p data-auth="blocked">Human control required</p><h1>', 1)
    url = 'https://controlled.invalid/public.html'
    # TMPDIR is scoped to this browser, not global environment or a user profile.
    with tempfile.TemporaryDirectory(prefix='flights-public-') as temporary:
        home = Path(temporary) / 'home'
        home.mkdir()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=runtime['chromium'], headless=False,
                env={**os.environ, 'TMPDIR': temporary, 'HOME': str(home),
                     'CFFIXED_USER_HOME': str(home)})
            context = None
            try:
                context = browser.new_context(service_workers='block')
                context.route('**/*', lambda route: route.fulfill(
                    status=200, content_type='text/html', body=html)
                    if route.request.url == url else route.abort())
                page = context.new_page()
                page.goto(url, wait_until='domcontentloaded')
                if page.locator('[data-auth], input[type=password]').count():
                    return {'status': 'blocked', 'reason': 'public_authentication_boundary',
                            'disposed': True}
                if scenario == 'cancel':
                    return {'status': 'cancelled', 'reason': 'public_cancelled', 'disposed': True}
                if page.locator('#isolation').inner_text() != 'fresh':
                    raise Denied('public_storage_contaminated')
                page.get_by_role('button', name='Search anonymous synthetic fares', exact=True).click()
                if page.locator('#result').inner_text() != 'Synthetic fare USD 1200.00':
                    raise Denied('public_postcondition_failed')
                return {'status': 'ok', 'reason': 'synthetic_public_observed',
                        'fresh': True, 'disposed': True}
            finally:
                if context is not None:
                    context.close()
                browser.close()


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate')
    return result


def native_host(data_dir, *, input_stream=None, output_stream=None, approve=dialog, fields=None):
    """Chrome framing only, bounded messages, no listener or request-supplied code."""
    source = input_stream if input_stream is not None else sys.stdin.buffer
    target = output_stream if output_stream is not None else sys.stdout.buffer
    broker = Broker(data_dir, approve=approve, fields=fields)
    try:
        while True:
            header = source.read(4)
            if not header:
                return 0
            if len(header) != 4:
                return 2
            size = struct.unpack('=I', header)[0]
            if not 0 < size <= MAX_MESSAGE:
                return 2
            raw = source.read(size)
            if len(raw) != size:
                return 2
            try:
                request = json.loads(raw, object_pairs_hook=_unique,
                                     parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                response = broker.handle(request)
            except (ValueError, UnicodeError, RecursionError):
                broker.detach('malformed_message')
                response = {'schema': PROTOCOL, 'status': 'blocked', 'reason': 'malformed_message'}
            encoded = json.dumps(response, allow_nan=False, separators=(',', ':')).encode('utf-8')
            target.write(struct.pack('=I', len(encoded)) + encoded)
            target.flush()
    finally:
        broker.detach('connection_closed')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Dedicated synthetic browser native host')
    parser.add_argument('command', choices=['native-host'])
    parser.add_argument('--data-dir', required=True)
    parser.add_argument('origin', nargs='?')
    args = parser.parse_args(argv)
    if args.origin != EXTENSION_ORIGIN:
        return 2
    return native_host(args.data_dir)


if __name__ == '__main__':
    sys.exit(main())
