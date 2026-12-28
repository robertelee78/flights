"""Private enrollment and bounded, model-free public timetable checks."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import re
import sqlite3
import time
import uuid

from flights import capabilities, manager, private, public_search, ranking, rosters, scheduler, snapshots
from flights.public_web import Stop
from flights.storage import Storage, StorageError
from flights.watch_ledger import WatchLedger, WatchLedgerError


_EVENTS = ('schedule', 'equipment', 'savings', 'seats', 'transfer', 'cancellation')
_CHOICE = {'snapshot_id','offer_id','offer_revision'}


def _require(ok, reason='invalid-watch-request'):
    if not ok:
        raise Stop(reason)


def _context():
    return replace(rosters.scope('flyteam','schedule'), page='watch-schedule-v1', flow='background')


def _qualified(matrix, context, now):
    report = matrix.report(context)
    read = report['actions']['read']
    if report['background'] != 'enabled' or read['state'] != 'observed':
        return False
    observed = datetime.fromisoformat(read['observed_at']).timestamp()
    return 0 <= now-observed < 86400*30


def _sources(paths, events, legs, now):
    matrix = capabilities.Matrix(paths['data']) if paths else None
    context = _context()
    active = bool(matrix and _qualified(matrix,context,now))
    generation = matrix.switch(context.site)[1] if matrix else 0
    result = []
    for leg in legs:
        if {'schedule','equipment'} & set(events):
            result.append(dict(site=context.site,action='schedule',leg=leg['id'],generation=generation,
                               access='public' if active else 'attended',adapter=context.adapter))
        for kind in sorted(set(events) - {'schedule','equipment'}):
            result.append(dict(site='airline',action=kind,leg=leg['id'],generation=0,access='attended',adapter='manual'))
    return result


def _read(paths, spec, source):
    def blocked(reason):
        return dict(state='blocked',reason=reason,observation={})
    if not paths or source['access'] != 'public' or source['action'] != 'schedule' or source['site'] != 'flyteam':
        return blocked('background-unavailable')
    matrix = capabilities.Matrix(paths['data'])
    context = _context()
    def permitted():
        return (context.adapter == source['adapter'] and matrix.switch(context.site) == (True,source['generation'])
                and _qualified(matrix,context,time.time()) and not scheduler.is_locked())
    if not permitted():
        return blocked('background-not-authorized')
    leg = next(leg for leg in spec['legs'] if leg['id'] == source['leg'])
    query = rosters.validate(dict(site='flyteam',kind='schedule',origin=leg['origin'],
                                 destination=leg['destination'],date=leg['date']))
    try:
        result = public_search._launch(query,dict(paths,deadline=time.monotonic()+45,remaining_actions=20),source['generation'])
    except Stop as exc:
        return blocked(exc.reason)
    if not permitted():
        return blocked('background-revoked')
    if result['state'] == 'blocked':
        matrix.observe(context,'read','blocked','postcondition_failed',generation=source['generation'])
        return blocked(result['reason'])
    matches = [row for row in result['results'] if row['origin']==leg['origin'] and row['destination']==leg['destination']
               and leg['flight'] in [row['flight'],*row['aliases']]]
    if len(matches) != 1:
        return blocked('missing-or-ambiguous-service')
    row, = matches
    return dict(state='observed',reason='published-timetable',observation=dict(
        flight=row['flight'],departure=row['departure']['local'],arrival=row['arrival']['local'],
        equipment=row['equipment'],confidence='inferred'))


def _baseline(store, request, now):
    data = request['payload']
    _require(data.keys() == _CHOICE | {'action','events','delivery','scope','expires_at'})
    _require(data['scope'] in ('unbooked','purchased') and data['delivery'] in ('local','notification'))
    events = data['events']
    _require(isinstance(events,list) and 1 <= len(events) <= len(_EVENTS) and all(e in _EVENTS for e in events)
             and len(events)==len(set(events)))
    _require(type(data['expires_at']) is int and data['expires_at']>now)
    snapshot = snapshots.load(store,request['run_id'],request['revision'],data['snapshot_id'],now)
    ranking._choose(snapshot, {k:data[k] for k in _CHOICE}, now)
    row = next(item for item in snapshot['rows'] if item['id']==data['offer_id'])
    _require(row['state']=='eligible' and row.get('payment_basis','cash')=='cash' and row['total_minor'] is not None
             and len(row['tickets'])==1 and not any(row['overnight']) and row['fit']=='fit-verified'
             and not any('independent' in label for vec in row.get('boundaries',{}).values() for label in vec),
             'unsupported-watch-shape')
    legs = []
    for leg in row['segments']:
        _require(leg.get('departure') and leg.get('arrival') and leg.get('operating'),'verified-flight-required')
        legs.append(dict(id=leg['id'],origin=leg['origin'],destination=leg['destination'],date=leg['date'],
                         flight=leg['operating'],departure=int(datetime.fromisoformat(leg['departure']).timestamp()),
                         arrival=int(datetime.fromisoformat(leg['arrival']).timestamp()),
                         departure_local=leg['departure'][:16],arrival_local=leg['arrival'][:16],
                         equipment=leg.get('equipment'),configuration=leg.get('configuration'),cabin=leg.get('cabin')))
    _require(legs and min(x['departure'] for x in legs)>now,'journey-already-departed')
    return row,legs,snapshot['coverage'].get('policy_revision') or str(request['revision'])


def _spec(store,request,installation,paths):
    now = int(store.clock())
    data = request['payload']
    row, legs, policy = _baseline(store,request,now)
    baseline = {k:row.get(k) for k in ('id','revision','total_minor','currency','restrictions','ticket_shape',
                                       'cabins','fit','nights','dates','boundaries','payment_basis')}
    baseline.update(installation=installation, party_size=len(row['party']),
                    extras=[line['id'] for ticket in row['tickets'] for line in ticket['lines']])
    return dict(watch_id=uuid.uuid4().hex,revision=1,scope=data['scope'],policy_revision=str(policy),
                expires_at=min(data['expires_at'],max(leg['arrival'] for leg in legs)),baseline=baseline,
                events=data['events'],delivery=data['delivery'],legs=legs,sources=_sources(paths,data['events'],legs,now))


def _consent(spec):
    baseline = spec['baseline']
    trip = '\n'.join('{flight} · {origin} → {destination} · {date}'.format(**leg) for leg in spec['legs'])
    labels = sorted({f"{s['site']} {s['action']}: {s['access']}" for s in spec['sources']})
    scope = ('I confirm I purchased this exact itinerary at this total with these terms.'
             if spec['scope']=='purchased' else 'Unbooked comparison. No purchase inferred.')
    end = datetime.fromtimestamp(spec['expires_at'],timezone.utc).isoformat()
    return (f"{scope}\n{trip}\n{baseline['party_size']} travelers · {baseline['currency']} "
            f"{baseline['total_minor']} minor units · {', '.join(baseline['cabins'])}\n"
            f"Policy {spec['policy_revision']} · restrictions {baseline['restrictions']}\n"
            f"Events: {', '.join(spec['events'])} · {spec['delivery']} · until {end}\n" + '\n'.join(labels) +
            '\nPublic only: daily, up to every six hours in the last 72 hours. Attended sources are NOT monitored.'
            '\nNo accounts, booking, purchase, exchange or transfer.')


def _view(status):
    if status['state']=='deleted':
        return status
    delivery = {event['event_id']:event['state'] for event in status['outbox']}
    recent = [dict(kind=event['kind'], state=event['state'], created_at=event['created_at'],
                   detail=event['detail'], delivery=delivery.get(event['event_id'],'local'))
              for event in status['events'][-20:]]
    return dict(watch_id=status['watch_id'],revision=status['revision'],state=status['state'],
                expires_at=status['spec']['expires_at'],events=status['spec']['events'],
                access=[dict(site=item['source']['site'],action=item['source']['action'],access=item['source']['access'],
                             next_at=item['next_at'] if item['source']['access']=='public' else None,
                             reason=item['reason'],last_success=item['last_success'],gap_since=item['gap_since'],
                             last_gap=item['last_gap'])
                        for item in status['sources']],event_count=status['event_count'],recent_events=recent,
                delivery_failures=sum(item['state']=='failed' for item in status['outbox']))


def _tick(ledger,paths,installation,watch_id=None,force=False):
    with ledger.store.transaction() as db:
        handles = db.execute("""SELECT watch_id FROM watch_watches WHERE state='active'
                                AND json_extract(spec,'$.baseline.installation')=?
                                AND (? IS NULL OR watch_id=?) ORDER BY watch_id""",
                             (installation,watch_id,watch_id)).fetchall()
    reads = delivered = 0
    locked = scheduler.is_locked()
    for (handle,) in handles:
        result = ledger.tick(lambda spec,source:_read(paths,spec,source),scheduler.notify,locked,
                             watch_id=handle,force=force)
        reads += result['reads']
        delivered += result['delivered']
    return dict(reads=reads,delivered=delivered,locked=locked)


def run(store, request, current, installation, paths=None):
    data = request['payload']
    ledger = WatchLedger(store)
    action = data.get('action')
    if request['operation']=='watch' and action=='background':
        _require(data.keys()=={'action','site','kind','enabled'} and data['site']=='flyteam'
                 and data['kind']=='schedule' and type(data['enabled']) is bool)
        _require(paths and current(),'browser-or-session-unavailable')
        matrix = capabilities.Matrix(paths['data'])
        active = matrix.background(_context(),data['enabled'])
        return dict(site=data['site'],kind=data['kind'],background='enabled' if active else 'disabled')
    if request['operation']=='stop':
        _require(data.keys()=={'target_kind','target_id'} and data['target_kind']=='watch')
        action, watch_id = 'pause', data['target_id']
    elif action=='enroll':
        spec = _spec(store,request,installation,paths)
        _require(private.dialog('Enroll this local watch?',_consent(spec)) is not None,'cancelled')
        _require(current(),'qualified-session-required')
        _baseline(store,request,int(store.clock()))
        return _view(ledger.enroll(spec))
    else:
        _require(data.keys()=={'action','watch_id'} and action in ('pause','resume','delete','recheck','status'))
        watch_id = data['watch_id']
    _require(isinstance(watch_id,str) and re.fullmatch('[0-9a-f]{32}',watch_id))
    status = ledger.status(watch_id)
    if action == 'status':
        result = _view(status)
        if status['spec']['baseline'].get('installation') != installation:
            result.update(state='reenrollment-required')
        return result
    if action in ('resume','recheck'):
        _require(status['spec']['baseline'].get('installation')==installation,'reenrollment-required')
    _require(private.dialog(action.capitalize()+' watch?',watch_id+'\n'+_consent(status['spec'])) is not None,'cancelled')
    _require(current(),'qualified-session-required')
    if action=='recheck':
        _require(status['manual_recheck'],'watch-not-active')
        tick = _tick(ledger,paths,installation,watch_id,True)
        return dict(_view(ledger.status(watch_id)), **tick)
    return _view({'pause':ledger.pause,'resume':ledger.resume,'delete':ledger.delete}[action](watch_id))


def _enrolled():
    info = manager.load_receipt()
    receipt = info['integrations'].get('scheduler')
    _require(receipt and all(c['ok'] for c in scheduler.check(manager.ROOT,receipt)), 'scheduler-not-enrolled')
    _require(all(info.get(k)==v for k,v in manager.identity(manager.ROOT).items()),'installation-drift')
    paths = public_search._enrolled() if info['integrations'].get('browser') else None
    return receipt['enrollment_id'],paths


def execute(request,current):
    try:
        with manager.mutation_lock():
            _require(current(),'qualified-session-required')
            installation,paths = _enrolled()
            with Storage() as store:
                result = run(store,request,current,installation,paths)
                return dict(state='observed',reason='watch-status',watch=result)
    except (WatchLedgerError,ranking.RankingError,snapshots.SnapshotError,KeyError,TypeError,OverflowError):
        raise Stop('watch-or-selection-unavailable') from None


def tick():
    try:
        with manager.mutation_lock():
            installation,paths = _enrolled()
            with Storage() as store:
                report = _tick(WatchLedger(store),paths,installation)
                print(json.dumps(dict(status='ok',**report)))
                return 0
    except (Stop,WatchLedgerError,StorageError,sqlite3.Error) as exc:
        raise manager.Refusal(exc.reason if isinstance(exc,Stop) else 'Watch state unavailable.') from None
