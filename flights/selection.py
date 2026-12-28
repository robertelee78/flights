"""An operator-confirmed proposal is not an airline access grant."""
from __future__ import annotations

import json
import secrets
import sqlite3

from flights import manager, private, public_search, quotes, ranking, snapshots
from flights.public_web import Stop
from flights.selected_access import SelectedAccess
from flights.storage import Storage, StorageError


_SELLERS = {'DL':'delta', 'VS':'virgin-atlantic', 'delta':'delta', 'virgin-atlantic':'virgin-atlantic'}
_SCOPE = {'snapshot_id','offer_id','offer_revision'}
_PENDING = 'selected-airline-proposal/v1'


def _choice(store, run, revision, data, now):
    snapshot = snapshots.load(store,run,revision,data['snapshot_id'],now)
    chosen = ranking._choose(snapshot,data,now)
    row = next(r for r in snapshot['rows'] if r['id']==chosen['offer_id'])
    if (row['state'] != 'eligible' or row.get('payment_basis','cash') != 'cash'
            or len(row['tickets']) != 1 or len(row['path']) != 1 or row.get('total_minor') is None
            or row.get('currency') != 'USD' or row['fit'] != 'fit-verified'
            or row.get('family') and row.get('adult_access') != 'verified'):
        raise Stop('verified-single-cash-ticket-required')
    path = row['path'][0]
    site = _SELLERS.get(path['seller'])
    if (not site or path['seller'] != row['tickets'][0]['seller'] or path['market'] != 'US'
            or not path['offer'] or path['party_size'] != len(row['party']) or not path['flights']):
        raise Stop('unsupported-selected-seller')
    itinerary = ' / '.join('{marketed} {origin}-{destination} {date}'.format(**leg) for leg in path['flights'])
    if len(itinerary) > 120:
        raise Stop('selection-exceeds-private-display')
    return dict(site=site,itinerary=itinerary,revision=f"{snapshot['id']}:{row['id']}:{row['revision']}",
                party=len(row['party']),total_minor=row['total_minor'],currency='USD',missing='Final airline recheck pending')


def propose(store,request,current):
    data = request['payload']
    if data.keys() != _SCOPE or not current():
        raise Stop('exact-selection-required')
    run, revision = request['run_id'],request['revision']
    now = int(store.clock())
    try:
        choice = _choice(store,run,revision,data,now)
        if private.dialog('Use this exact option for an attended sign-in trial?',
                          SelectedAccess._detail(choice) + '\nOpen the named airline yourself in the dedicated browser. '
                          'You control sign-in. The extension cannot read your page or submit passenger details.') is None:
            raise Stop('cancelled')
        if not current() or _choice(store,run,revision,data,int(store.clock())) != choice:
            raise Stop('selection-changed')
    except (snapshots.SnapshotError, ranking.RankingError, quotes.QuoteError, KeyError, TypeError):
        raise Stop('selection-unavailable') from None
    value = dict(selection=data,revision=revision,expires=now+300,nonce=secrets.token_hex(16))
    with store.transaction() as db:
        db.execute('DELETE FROM storage_jobs WHERE id=?',(_PENDING,))
        db.execute('INSERT INTO storage_jobs VALUES (?,?,?,?)',(_PENDING,run,_PENDING,json.dumps(value)))
    return dict(state='observed',reason='selected-trial-proposed',site=choice['site'],expires_at=value['expires'],
                granted=False, sign_in_verified=False, purchase_authority=False)


def execute(request,current):
    with manager.mutation_lock():
        if not current():
            raise Stop('qualified-session-required')
        public_search._enrolled()
        with Storage() as store:
            return propose(store,request,current)


class PendingChoice:
    """Native process resolves a protected pointer, never a caller-supplied choice."""
    def __init__(self,root):
        self.root = root
        self.nonce = None

    def __call__(self):
        try:
            with Storage(root=self.root) as store:
                row = store.connection.execute('SELECT run_id,payload FROM storage_jobs WHERE id=? AND kind=?',
                                               (_PENDING,_PENDING)).fetchone()
                if not row:
                    return None
                data = json.loads(row[1])
                now = int(store.clock())
                if now >= data['expires'] or self.nonce is not None and self.nonce != data['nonce']:
                    return None
                scope = _choice(store,row[0],data['revision'],data['selection'],now)
                self.nonce = data['nonce']
                return scope
        except (StorageError, Stop, sqlite3.Error, snapshots.SnapshotError, ranking.RankingError,
                quotes.QuoteError, ValueError, TypeError, KeyError, OSError):
            return None

    def clear(self):
        if self.nonce is not None:
            with Storage(root=self.root) as store, store.transaction() as db:
                db.execute("DELETE FROM storage_jobs WHERE id=? AND json_extract(payload,'$.nonce')=?",(_PENDING,self.nonce))
        self.nonce = None
