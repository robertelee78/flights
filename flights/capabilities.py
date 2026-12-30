"""Versioned local evidence. An observed operation is not an authorization."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from contextlib import contextmanager

from flights import manager, private

SITE = 'controlled-fixture'
ACTIONS = ('search', 'read', 'revalidate', 'passenger', 'seat', 'review')
STATES = ('unverified', 'observed', 'blocked', 'unsupported', 'regressed')
LIVE = ('public_search', 'route_expansion', 'airline_quote', 'transfer_evidence',
        'equipment', 'seat_map', 'sign_in', 'form_fill', 'review_handoff', 'watch',
        'multi_city', 'hotel_rate', 'ground_quote')


@dataclass(frozen=True)
class Context:
    site: str
    adapter: str
    page: str
    market: str = 'test'
    locale: str = 'en'
    flow: str = 'attended'
    terms: str = 'local-fixture'
    restrictions: str = 'synthetic-only'

    def __post_init__(self):
        for value in asdict(self).values():
            if not isinstance(value,str) or not re.fullmatch(r'[a-zA-Z0-9._-]{1,96}',value):
                raise ValueError('Capability identities must be opaque labels.')

    @property
    def key(self):
        return json.dumps(asdict(self), sort_keys=True)


def _known(site):
    if site == SITE:
        return True
    from flights.public_search import adapters
    return site in adapters()


def fixture_context():
    tree = manager.ROOT / 'browser/extension'
    adapter = hashlib.sha256()
    for path in [manager.ROOT/'flights/broker.py', tree/'manifest.json', tree/'background.js', tree/'adapter.js']:
        adapter.update(path.read_bytes())
    page = hashlib.sha256((tree/'fixture.html').read_bytes() + (tree/'fixture.js').read_bytes())
    return Context(SITE, adapter.hexdigest(), page.hexdigest())


class Matrix:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.path = self.directory / 'capabilities.sqlite3'

    @contextmanager
    def _open(self, write=False):
        if not write and not self.path.exists():
            yield None
            return
        if self.directory.is_symlink() or self.path.is_symlink():
            raise manager.Refusal('Unsafe capability store.')
        if write:
            self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            self.path.touch(mode=0o600, exist_ok=True)
        if self.path.stat().st_uid != os.getuid() or self.path.stat().st_mode & 0o077:
            raise manager.Refusal('Private capability storage required.')
        db = sqlite3.connect(self.path.resolve().as_uri()+('?mode=rw' if write else '?mode=ro'),uri=True)
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
                db.execute('CREATE TABLE IF NOT EXISTS switches(site TEXT PRIMARY KEY, enabled INTEGER NOT NULL, generation INTEGER NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, site TEXT, context TEXT, action TEXT, state TEXT, observed TEXT, reason TEXT)')
                db.execute('CREATE INDEX IF NOT EXISTS latest ON history(context, action, id)')
                db.execute('CREATE TABLE IF NOT EXISTS background_grants(context TEXT PRIMARY KEY, site TEXT, generation INTEGER, evidence INTEGER)')
            yield db
            if write:
                db.commit()
        finally:
            db.close()

    @staticmethod
    def _switch(db, site):
        if db:
            row = db.execute('SELECT enabled,generation FROM switches WHERE site=?',(site,)).fetchone()
            if row:
                return bool(row[0]),row[1]
        return _known(site), 0

    def switch(self, site=SITE):
        with self._open() as db:
            return self._switch(db,site)

    def set_enabled(self, site, enabled):
        if not _known(site) or type(enabled) is not bool:
            raise manager.Refusal('Unknown site switch.')
        with self._open(write=True) as db:
            current, generation = self._switch(db,site)
            if enabled != current:
                db.execute('INSERT OR REPLACE INTO switches VALUES (?,?,?)',(site,enabled,generation+1))
                db.execute('DELETE FROM background_grants WHERE site=?',(site,))

    @staticmethod
    def _latest(db, scope, action):
        if db:
            row = db.execute('SELECT state,observed,reason FROM history WHERE context=? AND action=? ORDER BY id DESC LIMIT 1',
                             (scope.key,action)).fetchone()
            if row:
                return row
        return 'unverified',None,'no_matching_evidence'

    def observe(self, scope, action, state, reason, *, generation):
        # Invoked only on a broker postcondition, never by the CLI or a page.
        if (not _known(scope.site) or action not in (ACTIONS if scope.site == SITE else ('read',)) or state not in STATES
                or reason not in ('postcondition_verified','postcondition_failed','selection_mismatch',
                                  'untrusted_observation','unsupported_surface','page_denied')):
            raise manager.Refusal('Invalid capability evidence.')
        with self._open(write=True) as db:
            if self._switch(db,scope.site) != (True,generation):
                raise manager.Refusal('The site grant has been revoked.')
            last = self._latest(db,scope,action)[0]
            if last in ('observed','regressed') and state != 'observed':
                state = 'regressed'
            now = datetime.now(timezone.utc).isoformat(timespec='seconds')
            db.execute('INSERT INTO history(site,context,action,state,observed,reason) VALUES(?,?,?,?,?,?)',
                       (scope.site,scope.key,action,state,now,reason))

    def background(self, scope, enabled):
        if scope.flow != 'background' or scope.site == SITE or type(enabled) is not bool:
            raise manager.Refusal('Expected an exact public background read scope.')
        report = self.report(scope)
        if enabled:
            if not report['enabled'] or report['actions']['read']['state'] != 'observed' or scope.restrictions != 'background-permitted':
                raise manager.Refusal('This source has no current permitted background qualification.')
            stamp = datetime.fromisoformat(report['actions']['read']['observed_at'])
            if not 0 <= (datetime.now(timezone.utc) - stamp).total_seconds() < 30*86400:
                raise manager.Refusal('Background qualification is stale.')
            if private.dialog('Enable public background checks?', scope.site + ' · ' + scope.page +
                              '\nOnly for separately enrolled watches. No account access.') is None:
                return report['background']=='enabled'
        elif private.dialog('Disable background checks?',scope.site+' · '+scope.page) is None:
            return report['background']=='enabled'
        with self._open(write=True) as db:
            if not enabled:
                db.execute('DELETE FROM background_grants WHERE context=?',(scope.key,))
                return False
            if (self._switch(db,scope.site) != (True,report['generation'])
                    or self._latest(db,scope,'read')[0] != 'observed'):
                raise manager.Refusal('Source changed during approval.')
            db.execute("INSERT OR REPLACE INTO background_grants SELECT ?,?,?,max(id) FROM history WHERE context=? AND action='read'",
                       (scope.key,scope.site,report['generation'],scope.key))
        return True

    def report(self, scope):
        with self._open() as db:
            enabled, generation = self._switch(db,scope.site)
            actions = {}
            for action in (ACTIONS if scope.site == SITE else ('read',)):
                state, observed, reason = self._latest(db,scope,action)
                actions[action] = dict(state=state,observed_at=observed,reason=reason,
                                       supported=enabled and state=='observed' and scope.flow=='attended')
            background = False
            if (db and enabled and scope.flow == 'background' and scope.restrictions == 'background-permitted'
                    and actions['read']['state'] == 'observed'
                    and db.execute("SELECT 1 FROM sqlite_master WHERE name='background_grants' AND type='table'").fetchone()):
                stamp = datetime.fromisoformat(actions['read']['observed_at'])
                age = (datetime.now(timezone.utc) - stamp).total_seconds()
                background = 0 <= age < 30*86400 and bool(db.execute(
                    "SELECT 1 FROM background_grants WHERE context=? AND generation=? AND evidence="
                    "(SELECT max(id) FROM history WHERE context=? AND action='read')",
                    (scope.key,generation,scope.key)).fetchone())
            prior = db.execute('SELECT count(*) FROM history WHERE site=? AND context<>?',
                               (scope.site,scope.key)).fetchone()[0] if db else 0
        return dict(schema='flights/capabilities-v1', scope=asdict(scope), enabled=enabled,
                    generation=generation, actions=actions, superseded_observations=prior,
                    live={name:'unsupported' for name in LIVE}, background='enabled' if background else 'disabled',
                    authority='fresh native confirmation required',
                    continuation='Use manual airline review for all live travel.')


def main(argv):
    try:
        return _command(argv)
    except (private.ConsentError, sqlite3.Error) as exc:
        raise manager.Refusal('Capability evidence or local approval unavailable. Run flights doctor.') from exc


def _command(argv):
    parser = argparse.ArgumentParser(prog='flights capabilities')
    parser.add_argument('action',nargs='?', choices=('status','disable','enable'),default='status')
    parser.add_argument('--json',action='store_true')
    parser.add_argument('--site', default=SITE)
    parser.add_argument('--kind', choices=('departures','arrivals','carriers','schedule','one_way','return','partners'))
    parser.add_argument('--party', choices=('solo','group','family'))
    args = parser.parse_args(argv)
    if args.party and args.kind not in ('one_way','return'):
        raise manager.Refusal('Party scope applies to ticket checks only.')
    from flights import browser_setup
    from flights.public_search import adapters, scope
    if not _known(args.site):
        raise manager.Refusal('Unknown site. Use flights capabilities status --json for the roster.')
    from flights.rosters import SITES, scope as roster_scope
    if args.kind == 'partners' and args.site in ('amex','delta','virgin-atlantic'):
        from flights.partner_reads import scope as kind_scope
    elif args.kind in ('one_way','return') and args.site == 'condor':
        from functools import partial
        from flights.ticket_search import scope as ticket_scope
        kind_scope = partial(ticket_scope, party=args.party or 'solo')
    elif args.kind and args.kind not in SITES.get(args.site, ()):
        raise manager.Refusal('Unsupported site and read operation.')
    else:
        kind_scope = roster_scope
    info = manager.load_receipt()
    receipt = info['integrations'].get('browser')
    if not receipt:
        if args.action != 'status':
            raise manager.Refusal('No browser enrolled.')
        report = {'schema':'flights/capabilities-v1','enabled':False,'actions':{},
                  'live':{name:'unsupported' for name in LIVE},'background':'disabled',
                  'continuation':'Run flights setup browser for the controlled exercise.'}
    else:
        matrix = Matrix(browser_setup.paths(manager.ROOT,receipt)['data'])
        if args.action == 'disable':
            matrix.set_enabled(args.site,False)
        elif args.action == 'enable':
            if private.dialog('Re-enable this site?', args.site + '\nOld grants stay revoked. A fresh decision is required.') is not None:
                matrix.set_enabled(args.site,True)
        context = fixture_context() if args.site == SITE else scope(args.site)
        report = matrix.report(kind_scope(args.site, args.kind) if args.kind else context)
        if args.site != SITE:
            report['continuation'] = 'Only the named public read is in scope. A lead is not a verified fare.'
    report['site'] = args.site
    report['public_sites'] = sorted(adapters())
    if args.json:
        print(json.dumps(report,sort_keys=True))
    else:
        print(args.site + ':', 'enabled' if report['enabled'] else 'disabled')
        for action, evidence in report['actions'].items():
            print(action, evidence['state'], evidence['observed_at'] or 'not observed', evidence['reason'])
        print(report['continuation'])
    return 0
