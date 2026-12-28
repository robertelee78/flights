"""Scoped program directories after route discovery, never an award search grant."""
from dataclasses import replace
import json
import time

from flights import capabilities, manager, network, private, program_sources, public_search
from flights.public_web import Stop
from flights.routes import RouteError
from flights.storage import Storage


def scope(site, kind='partners'):
    if not isinstance(site, str) or site not in program_sources.SITES or kind != 'partners':
        raise Stop('unsupported-program-source')
    return replace(public_search.scope(site), page='partner-directory-v1',
                   adapter=public_search.digest(program_sources, 'partner_reads.py'))


def run(store, request, current):
    data = request['payload']
    if data.keys() != {'site','network_id'}:
        raise Stop('invalid-partner-request')
    site = data['site']
    context = scope(site)
    run_id = request['run_id']
    ref = 'partners:' + network._digest([run_id, request['revision'], request['request_id']])
    prior = store.connection.execute("SELECT payload FROM storage_records WHERE id=? AND run_id=? AND kind='partner-read'",
                                     (ref,run_id)).fetchone()
    if prior:
        saved = json.loads(prior[0])
        if saved['request'] != network._digest(request):
            raise Stop('request-id-conflict')
        return dict(saved['result'], historical=True)
    db = store.connection
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='network_heads'").fetchone():
        raise Stop('route-inventory-required')
    try:
        head = network._load(db,request,data['network_id'])
    except RouteError:
        raise Stop('route-ineligible-or-stale') from None
    if not head['counts']['paths']:
        raise Stop('route-inventory-required')
    paths = public_search._enrolled()
    matrix = capabilities.Matrix(paths['data'])
    report = matrix.report(context)
    if not report['enabled']:
        raise Stop('site-disabled')
    trial = request['operation'] == 'qualify-partners'
    if not trial and not report['actions']['read']['supported']:
        raise Stop('qualification-required')
    query = dict(site=site, kind='partners', market='US', locale='en-US')
    purpose = 'Attended trial' if trial else 'Attended public read'
    restriction = ('Delta restricts automation without written permission.' if site == 'delta'
                   else 'Site permissions unverified.')
    if private.dialog('Read an airline program directory?',
                      f'{purpose}: {site} · US English\n{restriction}\nOne signed-out public page. '
                      'No trip data, login, account link, transfer, redemption or purchase. Close the tab to cancel.') is None:
        raise Stop('cancelled')
    generation = report['generation']
    if not current() or matrix.switch(site) != (True,generation):
        raise Stop('revoked')
    try:
        result = public_search._launch(query,paths,generation)
    except Stop as exc:
        result = dict(state='blocked',reason=exc.reason,results=[])
    if not current() or matrix.switch(site) != (True,generation):
        raise Stop('revoked')
    members = any(row.get('listed_members') for row in result['results'])
    if result['reason'] not in ('cancelled','time-budget','action-budget'):
        matrix.observe(context,'read','observed' if members else 'blocked',
                       'postcondition_verified' if members else 'postcondition_failed',generation=generation)
    reply = dict(result, observed_at=int(time.time()), source=site, reference=program_sources.PAGES[site],
                 adapter=context.adapter, qualification=trial, inventory='unverified', transfer_authority=False)
    store.put_record(ref,run_id,'partner-read',dict(request=network._digest(request),result=reply))
    return reply


def execute(request,current):
    with manager.mutation_lock():
        if not current():
            raise Stop('qualified-session-required')
        with Storage() as store:
            return run(store,request,current)
