"""Qualified public timetable channel. No seller endpoints or model-supplied URLs."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import re
import time

from flights import capabilities, manager, private, public_search
from flights.public_web import Stop
from flights.storage import Storage


SITES = {'flightconnections': ('departures','arrivals','carriers'),
         'flightsfrom': ('departures','carriers'), 'flyteam': ('schedule',)}


def _require(ok, reason='invalid-roster-request'):
    if not ok:
        raise Stop(reason)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _airport(code):
    _require(isinstance(code, str) and re.fullmatch('[A-Z]{3}', code))
    return code


def validate(entry):
    _require(isinstance(entry, dict) and isinstance(entry.get('site'), str))
    site, kind = entry['site'], entry.get('kind')
    _require(site in SITES and kind in SITES[site], 'unsupported-roster-kind')
    fields = {'site','kind'}
    if kind in ('departures', 'arrivals'):
        fields.add('airport')
        _airport(entry.get('airport'))
        if site == 'flightconnections':
            fields.add('city')
            _require(isinstance(entry.get('city'), str) and len(entry['city']) <= 48
                     and re.fullmatch('[a-z]+(?:-[a-z]+)*', entry['city']))
    else:
        fields.update(('origin','destination'))
        _require(_airport(entry.get('origin')) != _airport(entry.get('destination')))
        if kind == 'schedule':
            fields.add('date')
            public_search._day(entry.get('date'))
    _require(entry.keys() == fields)
    return dict(entry, market='US', locale='en-US')


def scope(site, kind):
    _require(site in SITES and kind in SITES[site])
    return replace(public_search.scope(site), page='schedule-batch-v1.'+kind)


def _batch(request):
    data = request['payload']
    _require(data.keys() == {'reads','max_reads','max_actions','max_seconds'})
    for field, high in [('max_reads',12), ('max_actions',80), ('max_seconds',180)]:
        _require(type(data[field]) is int and 1 <= data[field] <= high)
    _require(isinstance(data['reads'], list) and 1 <= len(data['reads']) <= 12)
    queries = [validate(entry) for entry in data['reads']]
    _require(len({_digest(query) for query in queries}) == len(queries), 'duplicate-roster-read')
    return queries


def _description(queries, data, trial):
    lines = ['Supervised qualification' if trial else 'Attended schedules only',
             'Public US English · site permissions unverified',
             '{max_reads} reads / {max_actions} actions / {max_seconds} seconds'.format(**data)]
    for query in queries:
        target = ('{airport} '.format(**query) + query.get('city','') if 'airport' in query
                  else '{origin} → {destination} '.format(**query) + query.get('date',''))
        lines.append(f"{query['site']} · {query['kind']} · {target}".rstrip())
    lines.append('Close a tab to stop. No fares, sign-in or purchases.')
    return '\n'.join(lines)


def _key(run, revision, identifier):
    return 'schedule:' + _digest([run, revision, identifier])


def _read_record(store, run, key, kind):
    row = store.connection.execute('SELECT payload FROM storage_records WHERE id=? AND run_id=? AND kind=?',
                                   (key, run, kind)).fetchone()
    return json.loads(row[0]) if row else None


def observation(store, run, revision, key):
    _require(isinstance(key, str) and re.fullmatch('edge-[0-9a-f]{64}', key), 'invalid-roster-handle')
    value = _read_record(store, run, key, 'directed-schedule')
    _require(value and value['revision'] == revision, 'invalid-roster-handle')
    return value


def _response(store, run, revision, plan, replay):
    entries = []
    for query, ref in zip(plan['queries'], plan['refs']):
        row = _read_record(store, run, ref, 'directed-schedule')
        if row is None:
            entries.append(dict(query=query, state='pending', reason='not-read'))
            continue
        result = row['result']
        count = (sum(len(e['carriers']) for e in result['results']) if query['kind']=='carriers'
                 else len(result['results']))
        entries.append(dict(query=query, observation_id=ref, state=result['state'], reason=result['reason'],
                            observed_at=row['observed_at'], count=count, adapter=row['adapter'],
                            advertised=result.get('advertised'), exhausted=result.get('exhausted',False),
                            missing_carriers=sum(not e.get('carriers_complete') for e in result['results']
                                                 if e['kind']=='edge')))
    pending = [i for i,e in enumerate(entries) if e['state']=='pending']
    gaps = [i for i,e in enumerate(entries) if e['state']!='observed' or e.get('missing_carriers')]
    return dict(state='partial' if gaps else 'observed', reason='roster-gaps' if gaps else 'roster-read',
                entries=entries, pending=pending, gaps=gaps, historical=replay, revision=revision,
                pricing='not-requested', authority='schedule-only')


def _page(store, request):
    data = request['payload']
    _require(data.keys() in ({'observation_id'}, {'observation_id','offset'}))
    row = observation(store, request['run_id'], request['revision'], data['observation_id'])
    offset = data.get('offset', 0)
    values = row['result']['results']
    _require(type(offset) is int and 0 <= offset < max(1,len(values)), 'invalid-roster-offset')
    end = offset+40
    return dict(state=row['result']['state'], reason=row['result']['reason'], observation_id=data['observation_id'],
                results=values[offset:end], next_offset=end if end<len(values) else None,
                query=row['query'], observed_at=row['observed_at'], historical=True, pricing='not-requested')


def run(store, request, paths, current):
    queries = _batch(request)
    run, revision = request['run_id'], request['revision']
    data = request['payload']
    key = _key(run,revision,request['request_id'])
    fingerprint = _digest(request)
    plan = _read_record(store, run, key, 'schedule-batch')
    if plan:
        _require(plan['request'] == fingerprint,'request-id-conflict')
        return _response(store,run,revision,plan,True)
    trial = request['operation']=='qualify-rosters'
    matrix = capabilities.Matrix(paths['data'])
    checks = []
    for query in queries:
        context = scope(query['site'],query['kind'])
        report = matrix.report(context)
        _require(report['enabled'],'site-disabled')
        _require(trial or report['actions']['read']['supported'],'qualification-required')
        checks.append((context, report['generation']))
    if private.dialog('Read these public schedules?', _description(queries,data,trial)) is None:
        raise Stop('cancelled')
    deadline = time.monotonic()+data['max_seconds']
    remaining = data['max_actions']
    plan = dict(request=fingerprint,queries=queries,refs=['edge-'+_digest([key,q]) for q in queries])
    with store.transaction() as db:
        db.execute('INSERT OR IGNORE INTO storage_runs(id,created_at) VALUES (?,?)',(run,int(time.time())))
        db.execute('INSERT INTO storage_records VALUES (?,?,?,?)',(key,run,'schedule-batch',json.dumps(plan)))
    for i, (context,generation) in enumerate(checks[:data['max_reads']]):
        if (remaining<=0 or not current() or time.monotonic()>=deadline
                or matrix.switch(context.site)!=(True,generation)):
            break
        query = queries[i]
        try:
            result = public_search._launch(query,dict(paths, remaining_actions=remaining,deadline=deadline),generation,trial=trial)
        except Stop as exc:
            result = dict(state='blocked',reason=exc.reason,results=[])
        if matrix.switch(context.site)!=(True,generation) or not current():
            break
        observed_at = int(time.time())
        if result['reason'] not in ('cancelled','browser-failed','time-budget','action-budget'):
            passed = result['state'] != 'blocked' and ((query['kind'] in ('departures', 'arrivals') and result.get('exhausted')
                       and result.get('advertised') == len(result['results']))
                      or (query['kind'] == 'carriers' and result['state'] == 'observed')
                      or (query['kind']=='schedule' and
                          (result['results'] or result['reason']=='no-scheduled-flights')))
            matrix.observe(context, 'read', 'observed' if passed else 'blocked',
                           'postcondition_verified' if passed else 'postcondition_failed', generation=generation)
        store.put_record(plan['refs'][i],run,'directed-schedule',dict(query=query,revision=revision,
                         adapter=context.adapter,observed_at=observed_at,generation=generation,result=result))
        if result['state']=='blocked':
            break
        remaining -= result['actions']
    return _response(store,run,revision,plan,False)


def execute(request, current):
    with manager.mutation_lock():
        _require(current(),'qualified-session-required')
        if request['operation']=='roster-page':
            with Storage() as store:
                return _page(store,request)
        paths = public_search._enrolled()
        with Storage() as store:
            return run(store,request,paths,current)
