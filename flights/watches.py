"""Private enrollment and bounded, model-free public timetable checks."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import re
import sqlite3
import time
import uuid

from flights import capabilities, disruption, manager, private, public_search, quotes, ranking, rosters, savings, scheduler, snapshots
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


def _legs(row):
    result = []
    for leg, extra in zip(row['segments'],disruption.project(row),strict=True):
        _require(leg.get('departure') and leg.get('arrival') and leg.get('operating'),'verified-flight-required')
        result.append(dict(id=leg['id'],origin=leg['origin'],destination=leg['destination'],date=leg['date'],
                           flight=leg['operating'],departure=int(datetime.fromisoformat(leg['departure']).timestamp()),
                           arrival=int(datetime.fromisoformat(leg['arrival']).timestamp()),
                           departure_local=leg['departure'][:16],arrival_local=leg['arrival'][:16],
                           equipment=leg.get('equipment'),configuration=leg.get('configuration'),cabin=leg.get('cabin')))
        result[-1].update(extra)
    return result


def _price(row):
    _require('watch_scope' in row,'refresh-comparison-required')
    extras = sorted(ranking._digest([line['kind'],line['id'],line['quantity'],line['included'],sorted(line['applies_to'])])
                    for ticket in row['tickets'] for line in ticket.get('lines',[]))
    paths = [[leg for leg in row['segments'] if leg['direction']==direction] for direction in ('outbound','return')]
    endpoints = [[path[0]['origin'],path[-1]['destination']] for path in paths if path]
    comparison = dict(row['watch_scope'],restrictions=row['restrictions'],cabins=row['cabins'],extras=extras,
                      protection='protected',ticket_shape=row['ticket_shape'],fit=row['fit'],nights=row['nights'],endpoints=endpoints,
                      dates=row['dates'],route=[[leg['origin'],leg['destination'],leg['operating']] for leg in row['segments']])
    return dict(id=row['id'],total_minor=row['total_minor'],currency=row['currency'],observed_at=row['observed_at'],
                current_until=row['current_until'],state=row['state'],payment_basis=row.get('payment_basis','cash'),
                comparison=comparison)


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
    legs = _legs(row)
    _require(legs and min(x['departure'] for x in legs)>now,'journey-already-departed')
    return row,legs,snapshot['coverage'].get('policy_revision') or str(request['revision'])


def _confirmed_seats(row,legs):
    assignments = []
    for item in row['segments']:
        options = item.get('seating',{}).get('proposals',[])
        if not options or item.get('fit') != 'fit-verified':
            return
        assignments.append(options[0]['assignment'])
    details = ['These are proposals, not assignments. Confirm ONLY if the airline shows every seat as assigned. '
               'Cancel skips assignment tracking.']
    for leg,assignment in zip(legs,assignments,strict=True):
        details.append(leg['flight']+' · '+leg['date']+': '+', '.join(
            f'{person}: {seat}' for person, seat in sorted(assignment.items())))
    if private.dialog('Are these the actual assigned seats?', '\n'.join(details)) is not None:
        for leg,assignment in zip(legs,assignments,strict=True):
            leg['assigned_seats'] = assignment


def _spec(store,request,installation,paths):
    now = int(store.clock())
    data = request['payload']
    row, legs, policy = _baseline(store,request,now)
    baseline = _price(row)
    baseline.update(installation=installation, party_size=len(row['party']),
                    restrictions=row['restrictions'],cabins=row['cabins'])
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


def _confirmed_review(ledger,request,current,installation):
    """Read only a fresh, locally reviewed offer. A watch never selects it."""
    store, data = ledger.store, request['payload']
    _require(_CHOICE | {'action','watch_id'} <= data.keys() <= _CHOICE | {'action','watch_id','refund'})
    ref = data['watch_id']
    _require(isinstance(ref,str) and re.fullmatch('[a-f0-9]{32}',ref))
    status = ledger.status(ref)
    spec = status['spec']
    baseline = spec['baseline']
    _require(status['state']=='active' and baseline.get('installation')==installation,'inactive-watch')
    _require('comparison' in baseline, 'reenrollment-required')
    now = int(store.clock())
    snap = snapshots.load(store,request['run_id'],request['revision'],data['snapshot_id'],now)
    row = next((item for item in snap['rows'] if item['id']==data['offer_id']),None)
    _require(row and type(data['offer_revision']) is int and row['revision']==data['offer_revision']
             and row['observed_at'] > baseline['observed_at'] and now < row['current_until']
             and row['observed_at'] <= now and len(row['tickets'])==1 and row.get('payment_basis','cash')=='cash'
             and not any(row['overnight']) and not any('independent' in v for values in row.get('boundaries',{}).values()
                                                        for v in values), 'fresh-continuous-quote-required')
    new = _price(row)
    expected, actual = baseline['comparison'],new['comparison']
    _require(expected['party_key']==actual['party_key'] and expected['market']==actual['market'],'party-or-market-changed')
    refund = data.get('refund')
    if refund is not None:
        _require(spec['scope']=='purchased' and 'savings' in spec['events'])
        savings.validate_refund(refund)
    legs = _legs(row)
    route = ', '.join('{flight} {origin}-{destination} {date}'.format(**leg) for leg in legs)
    _require(not scheduler.is_locked() and current(),'review-unavailable')
    detail = (_consent(spec) + '\nNew observation: ' + route +
              f"\n{new['currency']} {new['total_minor']} minor units. I checked this exact airline observation.")
    if refund is not None:
        detail += ('\nI verified the following applicable fare rules, fees, incremental lost extras and any net '
                   'credit value for this exact replacement (minor units):\n'+json.dumps(refund,sort_keys=True))
    _require(private.dialog('Compare with the pinned watch? No exchange.',detail) is not None,'cancelled')
    if (spec['scope']=='purchased' and 'seats' in spec['events'] and expected['route']==actual['route']
            and expected['dates']==actual['dates']):
        _confirmed_seats(row,legs)
    now = int(store.clock())
    _require(current() and not scheduler.is_locked() and now < min(snap['expires_at'],row['current_until']),
             'review-expired')
    changes = []
    reason = 'not-requested'
    if 'savings' in spec['events'] and min(leg['departure'] for leg in spec['legs']) > now:
        computed = savings.evaluate(spec,new,now,refund)
        reason = computed['reason']
        changes.extend((spec['legs'][0]['id'],event) for event in computed['events'])
    if (expected['route']==actual['route'] and expected['dates']==actual['dates']
            and all(old['date']==new_leg['date'] for old,new_leg in zip(spec['legs'],legs,strict=True))):
        # Network IDs include the departure instant. Once the operating
        # services and local days match, align by position so a changed clock
        # (and both sides of its transfer) can actually trigger an alert.
        refs = {item['id']:old['id'] for old,item in zip(spec['legs'],legs,strict=True)}
        for leg, update in zip(spec['legs'],legs,strict=True):
            update['id'] = leg['id']
            for transfer in update['transfers']:
                transfer['segments'] = [refs[key] for key in transfer['segments']]
            if leg['departure'] <= now:
                continue
            source = next(s for s in spec['sources'] if s['leg']==leg['id'])
            observation = dict(refreshed=update,observed_at=new['observed_at'],
                               current_until=new['current_until'],confidence='confirmed')
            changes.extend((leg['id'],event) for event in disruption.detect(spec,source,observation,now))
    alternative = (actual['route'],actual['dates']) != (expected['route'],expected['dates'])
    savings_key = ranking._digest([actual['route'],actual['dates']]) if alternative else None
    reviewed = ledger.record_attended(ref,status['revision'],row['observed_at'],changes,
                                      'alternative:'+savings_key if alternative else 'comparison',savings_key=savings_key)
    return dict(_view(reviewed),savings_check=reason,action='review-only',exchange_authority=False)


def _service(ledger,data,current,installation):
    _require(data.keys()=={'action','watch_id','leg_index','source_kind','cancelled','observed_at','valid_until'})
    _require(data['source_kind'] in ('airline','airport') and type(data['cancelled']) is bool
             and all(type(data[k]) is int for k in ('leg_index','observed_at','valid_until')))
    status = ledger.status(data['watch_id'])
    spec = status['spec']
    _require(status['state']=='active' and 'cancellation' in spec['events']
             and spec['baseline'].get('installation')==installation and 0<=data['leg_index']<len(spec['legs']))
    leg = spec['legs'][data['leg_index']]
    observed = data['observed_at']
    deadline = min(observed+900,data['valid_until'],leg['departure'])
    _require('observed_at' in spec['baseline'],'reenrollment-required')
    _require(spec['baseline']['observed_at']<observed<=ledger.store.clock()<deadline,'stale-service-observation')
    detail = ('I personally verified this dated flight status with the ' + data['source_kind'] + ':\n' +
              '{flight} · {origin} → {destination} · {date}'.format(**leg) +
              ('\nCancelled' if data['cancelled'] else '\nOperating') +
              '\nA missing search result does not count. No change to a booking.')
    _require(current() and not scheduler.is_locked(),'review-unavailable')
    _require(private.dialog('Confirm published flight status?',detail) is not None,'cancelled')
    now = int(ledger.store.clock())
    _require(current() and not scheduler.is_locked() and now<deadline,'review-expired')
    fact = dict(value=data['cancelled'],source_kind=data['source_kind'],confidence='confirmed',
                observed_at=observed,valid_until=deadline)
    source = next(s for s in spec['sources'] if s['leg']==leg['id'] and s['action']=='cancellation')
    update = dict(refreshed=dict(leg,cancellation=fact), observed_at=observed,
                  current_until=deadline,confidence='confirmed')
    events = disruption.detect(dict(spec,events=['cancellation']),source,update,now)
    _require(events,'service-status-unverified')
    return _view(ledger.record_attended(status['watch_id'],status['revision'],observed,
                                       [(leg['id'],event) for event in events],'service:'+leg['id']))


def run(store, request, current, installation, paths=None):
    data = request['payload']
    ledger = WatchLedger(store,disruption.detect)
    action = data.get('action')
    if request['operation']=='watch' and action=='service':
        return _service(ledger,data,current,installation)
    if request['operation']=='watch' and action=='compare':
        return _confirmed_review(ledger,request,current,installation)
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
        row, _, _ = _baseline(store,request,int(store.clock()))
        if spec['scope']=='purchased' and 'seats' in spec['events']:
            _confirmed_seats(row,spec['legs'])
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
    except (WatchLedgerError,ranking.RankingError,snapshots.SnapshotError,quotes.QuoteError,KeyError,TypeError,OverflowError):
        raise Stop('watch-or-selection-unavailable') from None


def tick():
    try:
        with manager.mutation_lock():
            installation,paths = _enrolled()
            with Storage() as store:
                report = _tick(WatchLedger(store,disruption.detect),paths,installation)
                print(json.dumps(dict(status='ok',**report)))
                return 0
    except (Stop,WatchLedgerError,StorageError,sqlite3.Error) as exc:
        raise manager.Refusal(exc.reason if isinstance(exc,Stop) else 'Watch state unavailable.') from None
