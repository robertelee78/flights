"""Stage complete ticket alternatives and publish a shared chat/board snapshot."""
from __future__ import annotations

import json
from flights import awards, class_evidence, class_ordering, intent, network, partitions, quotes, ranking, routes
from flights import snapshots, ticket_prices
from flights.storage import Storage


_TABLE = ('CREATE TABLE IF NOT EXISTS comparison_options ('
          'run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, revision INTEGER NOT NULL, '
          'collection TEXT NOT NULL, policy TEXT NOT NULL, offer TEXT NOT NULL, version INTEGER NOT NULL, '
          'fingerprint TEXT NOT NULL, row_json TEXT NOT NULL, PRIMARY KEY(run_id,revision,collection,offer))')


def _stage(store, request, scope, now):
    data = request['payload']
    quotes._fields(data, ('action','collection','intent','plan_id','design_id','basis','price','evidence'))
    quotes._require(data['basis'] in ('cash','awards'), 'Select the cash or awards evidence contract.')
    fingerprint = network._digest(data)
    key = 'classes:' + network._digest([*scope[:2], request['request_id']])
    db = store.connection
    cached = db.execute('SELECT payload FROM storage_records WHERE id=? AND run_id=?', (key,scope[0])).fetchone()
    if cached:
        value = json.loads(cached[0])
        quotes._require(value['fingerprint'] == fingerprint, 'Comparison request identifier conflict.')
        return dict(value['reply'],historical=True)
    directions, party, design = partitions.resolve(store,request,data['plan_id'],data['design_id'])
    evaluator = awards.evaluate if data['basis']=='awards' else ticket_prices.evaluate
    price = evaluator(directions,party,design,data['price'],now)
    row = class_evidence.normalize(directions,party,design,price,data['intent'],data['evidence'],now)
    row['plan_id'] = data['plan_id']
    row['design_id'] = design['id']
    snapshots._rows([row])
    policy = network._digest(data['intent'])
    with store.transaction():
        db.execute(_TABLE)
        previous = db.execute('SELECT policy FROM comparison_options WHERE run_id=? AND revision=? AND collection=? LIMIT 1',scope).fetchone()
        quotes._require(not previous or previous[0] == policy, 'Changed traveler requirements need a new comparison.')
        old = db.execute('SELECT version,fingerprint FROM comparison_options WHERE run_id=? AND revision=? '
                         'AND collection=? AND offer=?',(*scope,row['id'])).fetchone()
        quotes._require(not old or old[0] < row['revision'] or old[1] == fingerprint,
                        'Use a higher offer revision for changed evidence.')
        if not old or old[1] != fingerprint:
            db.execute('INSERT OR REPLACE INTO comparison_options VALUES (?,?,?,?,?,?,?,?)',
                       (*scope,policy,row['id'],row['revision'],fingerprint,network._json(row)))
            # An existing snapshot is immutable. Its decisions cannot be used
            # for a new selection after a fare or evidence revision changes.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ranking_snapshot_heads'").fetchone():
                db.execute('DELETE FROM ranking_snapshot_heads WHERE run_id=?',(scope[0],))
        reply = dict(collection=scope[2],offer_id=row['id'],offer_revision=row['revision'],
                     state=row['state'],reasons=row['reasons'],payment_basis=row['payment_basis'],
                     boundaries=row['boundaries'],authority='supplied-only')
        db.execute('INSERT INTO storage_records VALUES (?,?,?,?)',
                   (key,scope[0],'comparison-option',network._json(dict(fingerprint=fingerprint,reply=reply))))
    return reply


def _publish(store,request,scope,now):
    data = request['payload']
    quotes._fields(data, ('action','collection'))
    db = store.connection
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='comparison_options'").fetchone():
        raise ranking.RankingError('Stage a ticket design first.')
    rows, missing = [], 0
    for raw, in db.execute('SELECT row_json FROM comparison_options WHERE run_id=? AND revision=? AND collection=? '
                           'ORDER BY offer LIMIT 2001',scope):
        row = json.loads(raw)
        try:
            partitions.resolve(store,request,row['plan_id'],row['design_id'])
        except routes.RouteError:
            missing += 1
            continue
        rows.append(row)
    quotes._require(len(rows)+missing <= 2000, 'Split the comparison by date without dropping alternatives.')
    quotes._require(rows, 'No current designs. Refresh stale plans and restage the affected options.')
    horizons = class_ordering.order(rows,now)
    priority = {p['id']:i for i,p in enumerate(horizons['current']['picks'])}
    historical = {p['id']:i for i,p in enumerate(horizons['as_observed']['picks'])}
    rows.sort(key=lambda row:(priority.get(row['id'],len(priority)),
                              historical.get(row['id'],len(historical)),row['id']))
    unresolved = sum(r['state'] != 'eligible' for r in rows)
    coverage = dict(total=len(rows)+missing,closed=len(rows)-unresolved,missing=missing,
                    unresolved=unresolved,conditional=sum(r['state']=='conditional' for r in rows),
                    complete=False,authority='supplied-only',statement='Partial: staged ticket designs only',
                    known_holes=['invalidated-ticket-designs'] if missing else [],
                    denominators=[scope[2]],sources=sorted({t['seller'] for r in rows for t in r['tickets'] if t.get('seller')}))
    snapshot = snapshots.save(store,*scope[:2],request['request_id'],rows,coverage,horizons,now)
    result = snapshots.view(snapshot,dict(snapshot_id=snapshot['id'],limit=10))
    if len(json.dumps(result)) > 240000:
        return dict(snapshot_id=snapshot['id'], revision=snapshot['revision'], total=len(rows),
                    coverage=coverage, next='Use results with limit 1 to inspect this comparison.')
    return result


def execute(request):
    data = request['payload']
    try:
        scope = (request['run_id'],request['revision'],quotes._token(data.get('collection')))
        with Storage() as store:
            now = int(store.clock())
            if data.get('action') == 'stage':
                return _stage(store,request,scope,now)
            quotes._require(data.get('action') == 'publish','Choose stage or publish.')
            return _publish(store,request,scope,now)
    except (quotes.QuoteError, snapshots.SnapshotError, routes.RouteError, intent.IntentError) as exc:
        raise ranking.RankingError(str(exc)) from None
