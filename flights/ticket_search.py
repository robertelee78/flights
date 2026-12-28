"""Attended public price inquiries for a specific retained ticket, never a sale."""
from __future__ import annotations

from dataclasses import replace
import json
import re
import time

from flights import capabilities, condor_ticket, manager, network, partitions, private, public_search
from flights.public_web import Stop, MAX_ACTIONS, MAX_SECONDS
from flights.routes import RouteError
from flights.storage import Storage


def _check(value, reason='invalid-ticket-search'):
    if not value:
        raise Stop(reason)


def scope(site, kind, party='solo'):
    _check(site == 'condor' and kind in ('one_way', 'return'), 'unsupported-ticket-shape')
    _check(party in ('solo','group','family'), 'unsupported-party')
    return replace(public_search.scope(site), page=f'ticket-price-v2.{kind}.{party}',
                   adapter=public_search.digest(condor_ticket, 'condor.py', 'ticket_search.py'))


def _query(store, request):
    data = request['payload']
    _check(data.keys() == {'plan_id','design_id','ticket_id','site','brand','origin_city','destination_city'})
    try:
        directions, party, design = partitions.resolve(store, request, data['plan_id'], data['design_id'])
    except RouteError:
        raise Stop('ticket-design-ineligible-or-stale') from None
    ticket = next((t for t in design['tickets'] if t['id'] == data['ticket_id']), None)
    _check(ticket, 'unknown-ticket')
    _check(data['site'] == 'condor', 'unsupported-ticket-seller')
    _check(data['brand'] in ('Classic', 'Choice', 'Flex'))
    for name in ('origin_city', 'destination_city'):
        _check(isinstance(data[name],str) and re.fullmatch('[a-z]{2,24}(-[a-z]{1,20})?', data[name]))
    _check(ticket['shape'] in ('one_way','return') and all(len(s) == 1 for s in ticket['slices']),
           'unsupported-ticket-shape')
    index = {leg['id']:leg for path in directions.values() for leg in path}
    legs = []
    for ref in ticket['segments']:
        item = index[ref]
        flight = item['operating']
        _check(not flight or flight.startswith('DE'), 'unsupported-operating-carrier')
        _check(flight and re.fullmatch(r'DE\d{1,4}', flight) and item['stops'] == 0 and not item['conflicts']
               and item['departure'] and item['arrival'], 'exact-nonstop-required')
        legs.append(dict(flight=flight, **{k:item[k] for k in ('origin','destination','date','departure','arrival')}))
    children = [m['ages'][legs[0]['date']] for m in party if m['kind']=='child']
    _check(len(party) <= 9 and all(2 <= age <= 11 for age in children), 'unsupported-party')
    return dict(site='condor', market='US', locale='en-US', kind='ticket', shape=ticket['shape'], legs=legs,
                origin=legs[0]['origin'], destination=legs[0]['destination'], outbound=legs[0]['date'],
                return_date=legs[1]['date'] if len(legs)==2 else None, adults=len(party)-len(children),
                children=children, cabin='business', brand=data['brand'], origin_city=data['origin_city'],
                destination_city=data['destination_city'])


def _details(query, trial):
    lines = ['Attended trial' if trial else 'Attended public price',
             'Condor · US · English · USD · '+query['shape'],
             'Business '+query['brand']+' · '+str(query['adults'])+' adults · child ages '+str(query['children']),
             query['origin_city']+' / '+query['destination_city']]
    for leg in query['legs']:
        lines.append('{flight} · {origin} → {destination} · {date}'.format(**leg))
    lines.extend([f'{MAX_ACTIONS} actions / {MAX_SECONDS} seconds. Site permissions unverified.',
                  'Select these public fares to see the trip summary. No passenger entry, hold or purchase.',
                  'Seat selection and extra costs may remain. Close the tab to stop.'])
    return '\n'.join(lines)


def run(store, request, current):
    data = request['payload']
    key = 'fare:' + network._digest([request['run_id'],request['revision'],request['request_id']])
    prior = store.connection.execute("SELECT payload FROM storage_records WHERE id=? AND run_id=? AND kind='ticket-read'",
                                     (key,request['run_id'])).fetchone()
    if prior:
        saved = json.loads(prior[0])
        _check(saved['request'] == network._digest(request),'request-id-conflict')
        return dict(saved['result'], historical=True)
    query = _query(store, request)
    party = 'family' if query['children'] else 'solo' if query['adults'] == 1 else 'group'
    context = scope(query['site'],query['shape'],party)
    paths = public_search._enrolled()
    matrix = capabilities.Matrix(paths['data'])
    report = matrix.report(context)
    _check(report['enabled'],'site-disabled')
    trial = request['operation'] == 'qualify-ticket'
    _check(trial or report['actions']['read']['supported'],'qualification-required')
    _check(private.dialog('Check an exact airline ticket?', _details(query,trial)) is not None, 'cancelled')
    generation = report['generation']
    _check(current() and matrix.switch(context.site)==(True,generation),'revoked')
    try:
        result = public_search._launch(query,paths,generation)
    except Stop as exc:
        result = dict(state='blocked',reason=exc.reason,results=[])
    _check(current() and matrix.switch(context.site)==(True,generation),'revoked')
    now = int(time.time())
    success = result['state']=='observed' and result['reason']=='ticket-price-before-extras'
    if result['reason'] not in ('cancelled','cookie-choice-declined','time-budget','action-budget','browser-failed'):
        matrix.observe(context,'read','observed' if success else 'blocked',
                       'postcondition_verified' if success else 'postcondition_failed',generation=generation)
    reply = dict(result, source=context.site, adapter=context.adapter, observed_at=now,
                 current_until=now+900 if success else None, compare_until=now+86400 if success else None,
                 query=query, selection=data, locator=key.replace(':','-'), qualification=trial,
                 review_verified=False, purchase_authority=False)
    store.put_record(key, request['run_id'], 'ticket-read',dict(request=network._digest(request),result=reply))
    return reply


def execute(request, current):
    with manager.mutation_lock():
        _check(current(), 'qualified-session-required')
        with Storage() as store:
            return run(store,request,current)
