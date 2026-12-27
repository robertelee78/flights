"""Local, restartable route discovery. No browser or fare calls."""
from __future__ import annotations

import hashlib
import json

from flights import dates, rosters, routes, schedule_coverage
from flights.path_join import Graph
from flights.public_web import Stop
from flights.routes import RouteError
from flights.storage import Storage


_SCHEMA = (
    'CREATE TABLE IF NOT EXISTS network_heads ('
    'id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, '
    'revision INTEGER NOT NULL, scope TEXT UNIQUE NOT NULL, inputs TEXT NOT NULL, cursor TEXT, '
    'counts TEXT NOT NULL, observed_at INTEGER NOT NULL)',
    'CREATE TABLE IF NOT EXISTS network_rows ('
    'network TEXT NOT NULL REFERENCES network_heads(id) ON DELETE CASCADE, section TEXT NOT NULL, '
    'position INTEGER NOT NULL, ref TEXT, payload TEXT NOT NULL, PRIMARY KEY(network,section,position), '
    'UNIQUE(network,section,ref))',
    'CREATE TABLE IF NOT EXISTS network_tests ('
    'network TEXT NOT NULL REFERENCES network_heads(id) ON DELETE CASCADE, path TEXT NOT NULL, '
    'protection TEXT NOT NULL, finding TEXT NOT NULL, evidence TEXT NOT NULL, flights TEXT NOT NULL, '
    'PRIMARY KEY(network,path,protection))',
    "CREATE INDEX IF NOT EXISTS network_shorter ON network_rows(network, json_extract(payload,'$.direction'), "
    "json_extract(payload,'$.connections')) WHERE section='paths'",
)
_TRIP = {'origin', 'destination', 'outbound', 'return_date'}
_INPUT = {'observations', 'zones', 'segments', 'through'}
_CLASSES = ('protected', 'same_day_independent', 'overnight_protected', 'overnight_independent')
_BATCH = 1000


def _check(ok, reason='Invalid network request. Check the operation guide.'):
    if not ok:
        raise RouteError(reason)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _trip(trip):
    _check(isinstance(trip, dict) and trip.keys() == _TRIP)
    for field in ('origin', 'destination'):
        routes._code(trip[field], routes._AIRPORT)
    _check(trip['origin'] != trip['destination'])
    day = routes._date(trip['outbound'])
    if trip['return_date'] is not None:
        _check(routes._date(trip['return_date']) >= day)
    return trip


def _load(db, request, handle):
    _check(isinstance(handle, str))
    row = db.execute('SELECT inputs,cursor,counts,observed_at FROM network_heads WHERE id=? AND run_id=? AND revision=?',
                     (handle, request['run_id'], request['revision'])).fetchone()
    _check(row, 'Missing or stale network checkpoint. Resume the current run and revision.')
    return dict(network_id=handle, inputs=json.loads(row[0]), cursor=json.loads(row[1]) if row[1] else None,
                counts=json.loads(row[2]), observed_at=row[3])


def _put(db, head, section, rows):
    start = head['counts'].get(section, 0)
    def values():
        for n, row in enumerate(rows, start):
            data = _json(row)
            _check(len(data) <= 170000, 'An evidence row exceeds the host limit. Split duplicate source observations.')
            ref = row['id'] if section in ('paths', 'flights') else None
            yield head['network_id'], section, n, ref, data
    db.executemany('INSERT INTO network_rows VALUES (?,?,?,?,?)', values())
    head['counts'][section] = start + len(rows)


def _summary(head):
    counts = head['counts']
    return dict(network_id=head['network_id'], trip=head['inputs']['trip'], counts=counts,
                progress='interrupted' if head['cursor'] is not None else 'enumerated',
                coverage='partial' if counts['gaps'] or head['cursor'] is not None else 'supplied-scope-only',
                observed_at=head['observed_at'], pricing='not-requested')


def _build(store, request, previous, now):
    db, data = store.connection, request['payload']
    run, revision = request['run_id'], request['revision']
    new = data['action'] != 'resume'
    if previous:
        inputs = previous['inputs']
    else:
        inputs = dict(trip=_trip(data['trip']), observations=[], zones={}, segments=[], through=[])
    if new:
        _check(all(type(data.get(k, [])) is list for k in ('observations', 'segments', 'through')))
        zones = data.get('zones', {})
        _check(isinstance(zones, dict))
        for airport, zone in zones.items():
            routes._code(airport, routes._AIRPORT)
            dates._zone(zone)
        inputs['zones'].update(zones)
        inputs['segments'].extend(data.get('segments', []))
        inputs['through'].extend(data.get('through', []))
        for item in data.get('segments', []):
            routes._segment(item)
        inputs['observations'].extend(data.get('observations', []))
        _check(len(inputs['segments']) <= 20000 and len(inputs['through']) <= 20000,
               'Network input limit. Retain this checkpoint and split the date scope.')
    try:
        records = {ref: rosters.observation(store, run, revision, ref) for ref in inputs['observations']
                   if isinstance(ref, str)}
    except Stop:
        raise RouteError('Unknown schedule observation in this run and revision.') from None
    _check(len(records) == len(inputs['observations']), 'Use each schedule observation once.')
    # A failed refresh cannot erase a previously seen route. Keep the latest
    # positive lead alongside the new gap, without calling it a fresh read.
    latest, positive = {}, {}
    for ref, row in records.items():
        query = _json(row['query'])
        for index in (latest, positive) if row['result']['results'] else (latest,):
            if query not in index or records[index[query]]['observed_at'] <= row['observed_at']:
                index[query] = ref
    inputs['observations'] = list(dict.fromkeys([*positive.values(), *latest.values()]))
    _check(len(inputs['observations']) <= 2000, 'Too many schedule sources. Retain the checkpoint and split the date scope.')
    trip = inputs['trip']
    coverage = schedule_coverage.collect(trip, {k: records[k] for k in inputs['observations']}, inputs['zones'],
                                         inputs['segments'], now if new else previous['observed_at'])
    graph = Graph(trip, inputs['segments'] + coverage['segments'], inputs['through'])
    if new:
        scope = _digest([run, revision, trip])
        unchanged = []
        if previous:
            old = previous['network_id']
            for test in db.execute('SELECT path,protection,finding,evidence,flights FROM network_tests WHERE network=?', (old,)):
                # Carry forward only assessments whose exact physical evidence
                # survived; a new alias, conflict or clock invalidates the test.
                signatures = json.loads(test[-1])
                if all(ref in graph.flights and _digest(graph.flights[ref]) == digest
                       for ref, digest in signatures.items()):
                    unchanged.append(test)
            db.execute('DELETE FROM network_heads WHERE id=?', (old,))
        else:
            _check(not db.execute('SELECT 1 FROM network_heads WHERE scope=?', (scope,)).fetchone(),
                   'Network already started. Use status and extend the current checkpoint.')
        handle = 'net-' + _digest([scope, request['request_id'], inputs])
        head = dict(network_id=handle, inputs=inputs, cursor=None, counts={}, observed_at=now)
        db.execute('INSERT OR IGNORE INTO storage_runs(id,created_at) VALUES (?,?)', (run, now))
        db.execute('INSERT INTO network_heads VALUES (?,?,?,?,?,NULL,?,?)',
                   (handle, run, revision, scope, _json(inputs), '{}', now))
        db.executemany('INSERT INTO network_tests VALUES (?,?,?,?,?,?)', ((handle, *row) for row in unchanged))
        for section in ('edges', 'gaps', 'sources'):
            _put(db, head, section, coverage[section])
        _put(db, head, 'flights', graph.flights.values())
    else:
        head = previous
        _check(head['cursor'] is not None, 'Already enumerated. Inspect paths or extend the evidence.')
    rows, head['cursor'] = graph.walk(head['cursor'], _BATCH)
    _put(db, head, 'paths', rows)
    db.execute('UPDATE network_heads SET cursor=?, counts=? WHERE id=?',
               (_json(head['cursor']) if head['cursor'] is not None else None, _json(head['counts']), head['network_id']))
    return _summary(head)


def _page(db, head, data):
    section, start = data['section'], data.get('offset', 0)
    _check(isinstance(section, str) and section in head['counts'])
    count = head['counts'][section]
    _check(type(start) is int and 0 <= start <= count)
    rows, size = [], 0
    for value, in db.execute('SELECT payload FROM network_rows WHERE network=? AND section=? AND position>=? '
                             'ORDER BY position LIMIT 40', (head['network_id'], section, start)):
        if size + len(value) > 180000:
            break
        rows.append(json.loads(value))
        size += len(value)
    end = start + len(rows)
    return dict(_summary(head), section=section, rows=rows, next_offset=end if end < count else None)


def _item(db, handle, section, ref):
    _check(isinstance(ref, str))
    row = db.execute('SELECT payload FROM network_rows WHERE network=? AND section=? AND ref=?',
                     (handle, section, ref)).fetchone()
    _check(row, 'Unknown flight or path in this network.')
    return json.loads(row[0])


def _pricing(db, head, path, protection, explicit):
    _check(protection in _CLASSES and type(explicit) is bool)
    _check(path['connections'] or protection == 'protected', 'A nonstop has no transfer boundary.')
    handle = head['network_id']
    excluded = db.execute('SELECT finding FROM network_tests WHERE network=? AND path=? AND protection=?',
                          (handle, path['id'], protection)).fetchone()
    provisional = bool(head['counts']['gaps'] or head['cursor'] is not None or path['state'] != 'candidate')
    if path['state'] == 'rejected' or excluded == ('excluded',):
        eligible, reason = False, 'hard-exclusion'
    elif path['connections'] < 2:
        eligible, reason = True, 'shorter-route'
    elif explicit:
        eligible, reason = True, 'requested-reserve'
    elif head['cursor'] is not None:
        eligible, reason = False, 'enumeration-in-progress'
    else:
        # A missing price, untested leg, or exclusion in another protection
        # class is not evidence that this shorter option failed.
        eligible, reason = True, 'no-viable-shorter-in-scope'
        unresolved, viable = db.execute(
            """SELECT count(*), max(t.finding='viable') FROM network_rows r LEFT JOIN network_tests t
               ON r.network=t.network AND r.ref=t.path AND t.protection=?
               WHERE r.network=? AND r.section='paths' AND json_extract(r.payload,'$.direction')=?
               AND json_extract(r.payload,'$.connections') BETWEEN ? AND 1
               AND json_extract(r.payload,'$.state')!='rejected' AND t.finding IS NOT 'excluded'""",
            (protection, handle, path['direction'], int(protection != 'protected'))).fetchone()
        if unresolved:
            eligible, reason = False, 'shorter-viable' if viable else 'shorter-unresolved'
    return dict(network_id=handle, path_id=path['id'], direction=path['direction'], protection=protection,
                eligible=eligible, reason=reason, provisional=provisional, pricing='not-requested')


def seller_check(store, request, selection):
    """Validate a protected return search at the attended boundary, not a fare."""
    db = store.connection
    _check(isinstance(selection, dict) and selection.keys() == {'network_id', 'outbound', 'return', 'include_reserve'})
    _check(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='network_heads'").fetchone())
    head = _load(db, request, selection['network_id'])
    _check(head['inputs']['trip'] == {k: request['payload'][k] for k in _TRIP})
    for direction in ('outbound', 'return'):
        path = _item(db, head['network_id'], 'paths', selection[direction])
        _check(path['direction'] == direction)
        decision = _pricing(db, head, path, 'protected', selection['include_reserve'])
        _check(decision['eligible'], 'Route deferred or excluded.')


def run(store, request):
    data = request['payload']
    action = data.get('action')
    required = {
        'open': {'trip'}, 'status': {'trip'}, 'extend': set(), 'resume': set(), 'page': {'section'},
        'inspect': {'section', 'id'}, 'assess': {'path_id', 'protection', 'finding', 'evidence'},
        'pricing': {'path_id', 'protection', 'include_reserve'},
    }
    _check(isinstance(action, str) and action in required)
    fields = required[action] | {'action'}
    if action not in ('open', 'status'):
        fields.add('network_id')
    optional = _INPUT if action in ('open', 'extend') else {'offset'} if action == 'page' else set()
    _check(fields <= data.keys() <= fields | optional)
    run, revision = request['run_id'], request['revision']
    with store.transaction() as db:
        for sql in _SCHEMA:
            db.execute(sql)
        key = 'network:' + _digest([run, revision, request['request_id']])
        mutation = action in ('open', 'extend', 'resume', 'assess')
        if mutation:
            prior = db.execute('SELECT payload FROM storage_records WHERE id=? AND run_id=?', (key, run)).fetchone()
            if prior:
                saved = json.loads(prior[0])
                _check(saved['request'] == _digest(request), 'Network request ID conflict.')
                return dict(saved['result'], historical=True)
        if action == 'status':
            scope = _digest([run, revision, _trip(data['trip'])])
            row = db.execute('SELECT id FROM network_heads WHERE scope=?', (scope,)).fetchone()
            _check(row, 'No checkpoint for this trip.')
            return _summary(_load(db, request, row[0]))
        head = None if action == 'open' else _load(db, request, data['network_id'])
        if action in ('open', 'extend', 'resume'):
            result = _build(store, request, head, int(store.clock()))
        elif action == 'page':
            return _page(db, head, data)
        elif action == 'inspect':
            _check(data['section'] in ('paths', 'flights'))
            return dict(_summary(head), row=_item(db, head['network_id'], data['section'], data['id']))
        else:
            path = _item(db, head['network_id'], 'paths', data['path_id'])
            protection = data['protection']
            if action == 'pricing':
                return _pricing(db, head, path, protection, data['include_reserve'])
            _check(protection in _CLASSES and (path['connections'] or protection == 'protected'))
            _check(data['finding'] in ('viable', 'excluded', 'unresolved') and path['state'] != 'rejected')
            _check(data['finding'] != 'viable' or path['state'] == 'candidate')
            routes._code(data['evidence'])
            signatures = {ref: _digest(_item(db, head['network_id'], 'flights', ref)) for ref in path['segments']}
            db.execute('INSERT OR REPLACE INTO network_tests VALUES (?,?,?,?,?,?)',
                       (head['network_id'], path['id'], protection, data['finding'], data['evidence'], _json(signatures)))
            result = dict(data, pricing='not-requested', basis='supplied')
        db.execute('INSERT INTO storage_records VALUES (?,?,?,?)',
                   (key, run, 'network-request', _json(dict(request=_digest(request), result=result))))
        return result


def execute(request):
    with Storage() as store:
        return run(store, request)
