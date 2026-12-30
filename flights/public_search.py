"""Typed attended searches. No URL, credentials, page data or approval on input."""
from __future__ import annotations

from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time

from flights import browser_setup, capabilities, engine, manager, private, references
from flights.public_web import MAX_ACTIONS, MAX_SECONDS, Stop, visit
from flights.storage import Storage, StorageError


TERMS = {
    'delta': ('www.delta.com/us/en/legal/terms-of-use', 'express-permission-restriction'),
    'virgin-atlantic': ('www.virginatlantic.com/policies/website-usage-policy', 'unverified'),
}
BASE = {'site', 'locale', 'market'}
FLIGHT = {'origin', 'destination', 'outbound', 'return_date', 'cabin', 'adults', 'children'}
BOARD = {'flight', 'direction', 'date', 'terminal'}


def adapters():
    from flights import air_seller, condor, flightconnections, flightsfrom, metasearch, program_sources, timetable
    modules = (program_sources, metasearch, air_seller, condor, references, timetable, flightconnections, flightsfrom)
    return {site: module for module in modules for site in module.SITES}


def digest(adapter, *dependencies):
    value = hashlib.sha256()
    for name in ('public_search.py', 'public_web.py', Path(adapter.__file__).name, *dependencies):
        value.update(Path(__file__).with_name(name).read_bytes())
    return value.hexdigest()


def scope(site):
    adapter = adapters()[site]
    terms, restriction = TERMS.get(site, (adapter.SITES[site][0], 'unverified'))
    return capabilities.Context(site, digest(adapter), 'public-v1', market='US', locale='en-US',
                                terms=terms.replace('/', '.'), restrictions=restriction)


def _day(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except (TypeError, ValueError):
        pass
    raise Stop('invalid-date')


def validate(query):
    site = query.get('site')
    if not isinstance(site, str) or site not in adapters():
        raise Stop('unsupported-site')
    if query.get('market') != 'US' or query.get('locale') != 'en-US':
        raise Stop('unsupported-market')
    if site == 'amex':
        raise Stop('use-partner-read')
    if site in ('flightconnections', 'flightsfrom'):
        raise Stop('use-schedule-batch')
    if site == 'heathrow':
        if (query.keys() != BASE | BOARD or query['direction'] not in ('arrivals', 'departures')
                or query['terminal'] not in ('2', '3', '4', '5') or not isinstance(query['flight'], str)
                or not re.fullmatch(r'[A-Z0-9]{2}\d{1,4}', query['flight'])):
            raise Stop('invalid-flight')
        _day(query['date'])
    elif site == 'flyteam':
        if (query.keys() != BASE | {'origin', 'destination', 'date'}
                or not all(isinstance(query[key], str) and re.fullmatch('[A-Z]{3}', query[key])
                           for key in ('origin', 'destination')) or query['origin'] == query['destination']):
            raise Stop('invalid-segment')
        _day(query['date'])
    elif site in references.SITES:
        if query.keys() != BASE:
            raise Stop('reference-only')
    else:
        fields = BASE | FLIGHT
        if site == 'condor':
            cities = {'origin_city', 'destination_city'}
            if not all(isinstance(query.get(k), str) and re.fullmatch('[a-z]{2,24}(-[a-z]{1,20})?', query[k])
                       for k in cities):
                raise Stop('invalid-city')
            fields |= cities
        if (query.keys() != fields or query['cabin'] not in ('first', 'business')
                or not all(isinstance(query[key], str) and re.fullmatch('[A-Z]{3}', query[key])
                           for key in ('origin', 'destination')) or query['origin'] == query['destination']
                or _day(query['outbound']) >= _day(query['return_date'])):
            raise Stop('invalid-round-trip')
        children = query['children']
        if (not isinstance(children, list) or type(query['adults']) is not int
                or not 1 <= query['adults'] <= 9 - len(children)
                or any(type(age) is not int or not 2 <= age <= 17 for age in children)):
            raise Stop('unsupported-party')
    if site in ('google-flights', 'kayak', 'sas') and (query['adults'] != 1 or query['children']):
        raise Stop('unsupported-party')
    if site in ('google-flights', 'kayak', 'condor') and query['cabin'] != 'business':
        raise Stop('unsupported-scope')
    return site


def _details(query, trial):
    site = query['site']
    lines = [site + ' · US · en-US · signed out', 'Qualification only' if trial else 'Attended read only']
    if site == 'heathrow':
        lines.append('{flight} · {direction} · T{terminal} · {date}'.format(**query))
    elif site == 'flyteam':
        lines.append('{origin} – {destination} · {date} · schedule only'.format(**query))
    elif site in references.SITES:
        lines.append('Published reference only. No trip details sent.')
    else:
        lines += ['{origin} – {destination} · {outbound} / {return_date}'.format(**query),
                  '{cabin} · adults: {adults} · child ages: {children}'.format(**query)]
    if site == 'condor':
        lines.extend([query['origin_city'], query['destination_city']])
    lines.append(f'Limit: {MAX_ACTIONS} browser actions / {MAX_SECONDS} seconds.')
    if site == 'delta':
        lines.append('Delta restricts automation without written permission.')
    else:
        lines.append('Site permissions unverified. No background access.')
    lines.append('No login, hold or purchase. Close the tab to stop.')
    return '\n'.join(lines)


def _read(query, paths, generation):
    site = query['site']
    if query.get('kind') == 'ticket':
        from flights import condor_ticket as adapter
    elif query.get('kind') == 'partners':
        from flights import program_sources as adapter
    else:
        adapter = adapters()[site]
    matrix = capabilities.Matrix(paths['data'])
    active = lambda: matrix.switch(site) == (True, generation)
    if not active():
        raise Stop('revoked')
    with visit(paths['chromium'], paths['work'], adapter.SITES[site], active) as web:
        web.action_limit = paths.get('remaining_actions', MAX_ACTIONS)
        web.end = min(web.end, paths.get('deadline', web.end))
        result = adapter.search(web, query)
        web.check()
        if (result.get('state') not in ('observed', 'partial') or not isinstance(result.get('results'), list)
                or not re.fullmatch('[a-z][a-z0-9-]{0,79}', result.get('reason', ''))
                or (result['state'] == 'observed' and not result['results'])
                or len(json.dumps(result, allow_nan=False)) > 190000):
            raise Stop('unverified-result')
        return dict(result, actions=web.actions)


def worker():
    # The broker launches this worker over a private subprocess pipe, never via
    # a model-selectable CLI verb. Browser errors can include sensitive URLs.
    query, paths, generation, parent_fd = json.load(sys.stdin)
    if paths.get('auto_confirm'):
        # A supervised qualification trial carries the operator's consent
        # decision for these cookie prompts; ordinary reads keep the dialog.
        private.dialog = lambda *args, **kwargs: {}
    def parent_lifetime():
        if not os.read(parent_fd, 1):
            os.killpg(os.getpgrp(), signal.SIGTERM)
    threading.Thread(target=parent_lifetime, daemon=True).start()
    try:
        result = _read(query, paths, generation)
    except Stop as exc:
        result = {'state': 'blocked', 'reason': exc.reason, 'results': []}
    print(json.dumps(result, allow_nan=False))


def _launch(query, paths, generation, *, trial=False):
    work = Path(paths['data']) / 'public-session'
    # The global operation lock excludes a second browser and update/uninstall.
    # The entire tree is dedicated to this anonymous broker, never checkout.
    if work.is_symlink() or (work.exists() and not (work / '.owned').is_file()):
        raise Stop('unowned-browser-state')
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(mode=0o700)
    (work / '.owned').touch(mode=0o600)
    (work / 'tmp').mkdir(mode=0o700)
    command = [paths['python'], '-IB', '-c',
               'import sys;sys.path.insert(0,sys.argv[1]);from flights.public_search import worker;worker()',
               str(manager.ROOT)]
    reader, writer = os.pipe()
    payload = json.dumps([query, {**paths, 'work': str(work), 'auto_confirm': bool(trial)}, generation, reader])
    try:
        with subprocess.Popen(command, env=browser_setup.launch_environment({'home': work}), cwd=work,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              pass_fds=(reader,), start_new_session=True, text=True) as child:
            try:
                timeout = min(MAX_SECONDS, paths['deadline'] - time.monotonic()) if 'deadline' in paths else MAX_SECONDS
                output, _ = child.communicate(payload, timeout=max(0, timeout))
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
            if child.returncode:
                raise Stop('browser-failed')
            return json.loads(output)
    except subprocess.TimeoutExpired:
        raise Stop('time-budget') from None
    finally:
        os.close(writer)
        os.close(reader)
        shutil.rmtree(work)


def run(request, paths):
    if request['operation'] not in ('public', 'qualify-public'):
        raise Stop('unsupported-operation')
    query = request['payload']
    site = validate(query)
    context = scope(site)
    trial = request['operation'] == 'qualify-public'
    matrix = capabilities.Matrix(paths['data'])
    report = matrix.report(context)
    if not report['enabled']:
        raise Stop('site-disabled')
    if not trial and not report['actions']['read']['supported']:
        raise Stop('qualification-required')
    if private.dialog('Open a public source?', _details(query, trial)) is None:
        raise Stop('cancelled')
    generation = report['generation']
    if matrix.switch(site) != (True, generation):
        raise Stop('revoked')
    try:
        result = _launch(query, paths, generation, trial=trial)
    except Stop as exc:
        result = {'state': 'blocked', 'reason': exc.reason, 'results': []}
    observed = int(time.time())
    verified = result['state'] == 'observed' or (result['state'] == 'partial' and bool(result['results']))
    if result['reason'] not in {'cancelled', 'cookie-choice-declined', 'unsupported-scope',
                                'unsupported-party', 'browser-failed', 'time-budget', 'action-budget'}:
        matrix.observe(context, 'read', 'observed' if verified else 'blocked',
                       'postcondition_verified' if verified else 'postcondition_failed', generation=generation)
    terms, restriction = TERMS.get(site, (adapters()[site].SITES[site][0], 'unverified'))
    return dict(result, source=site, query=query, adapter=context.adapter, observed_at=observed,
                reference=terms, restriction=restriction, qualification=trial, background=False,
                coverage='partial', purchase_authority=False)


def _enrolled():
    info = manager.load_receipt()
    receipt = info['integrations'].get('browser')
    if not receipt:
        raise Stop('enroll-browser')
    if (not browser_setup.check(manager.ROOT, receipt)[0]['ok']
            or any(info.get(k) != v for k, v in manager.identity(manager.ROOT).items())):
        raise Stop('installation-drift')
    return browser_setup.paths(manager.ROOT, receipt)


def _execute(request, current):
    if request['operation'] not in ('public', 'qualify-public'):
        raise Stop('unsupported-operation')
    query = request['payload']
    priced = query.get('site') in ('condor', 'sas', 'kayak', 'google-flights')
    if priced:
        if 'selection' not in query:
            raise Stop('route-inventory-required')
        query = {k: v for k, v in query.items() if k != 'selection'}
    validate(query)
    with manager.mutation_lock():
        if not current():
            raise Stop('qualified-session-required')
        paths = _enrolled()
        # Opening the protected store also performs retention and volume checks.
        with Storage() as store:
            run_id = 'public:' + request['run_id']
            key = json.dumps([run_id, request['revision'], request['request_id']])
            previous = store.connection.execute('SELECT payload FROM storage_records WHERE id=?', (key,)).fetchone()
            if previous:
                saved = json.loads(previous[0])
                if json.dumps(saved['request'], sort_keys=True) != json.dumps(request, sort_keys=True):
                    raise Stop('request-id-conflict')
                return dict(saved['result'], replay=True, historical=True)
            if priced:
                from flights.network import seller_check
                from flights.routes import RouteError
                try:
                    seller_check(store, request, request['payload']['selection'])
                except RouteError:
                    raise Stop('route-ineligible-or-stale') from None
            result = run(dict(request, payload=query), paths)
            with store.transaction() as db:
                db.execute('INSERT OR IGNORE INTO storage_runs(id, created_at) VALUES (?, ?)', (run_id, int(time.time())))
                db.execute('INSERT INTO storage_records VALUES (?,?,?,?)',
                           (key, run_id, 'public', json.dumps({'request': request, 'result': result})))
            return result


def respond(raw, current, board):
    response = {'schema': engine.SCHEMA, 'authority': 'signed-out-only'}
    try:
        if len(raw) > engine.MAX_INPUT:
            raise Stop('input-limit')
        request = json.loads(raw, object_pairs_hook=engine._unique, parse_constant=engine._invalid_number)
        engine._validate_request(request)
        response.update({k: request[k] for k in ('request_id', 'operation', 'run_id', 'revision')})
        if request['operation'] in ('watch','stop'):
            from flights.watches import execute
            response['authority'] = 'local-only'
            result = execute(request,current)
        elif request['operation'] == 'travelers':
            from flights.travelers import execute
            response['authority'] = 'local-only'
            result = execute(request, current)
        elif request['operation'] in ('partners','qualify-partners'):
            from flights.partner_reads import execute
            result = execute(request, current)
        elif request['operation'] in ('ticket-search','qualify-ticket'):
            from flights.ticket_search import execute
            result = execute(request, current)
        elif request['operation'] in ('rosters', 'qualify-rosters', 'roster-page'):
            from flights.rosters import execute
            result = execute(request, current)
        elif request['operation'] == 'board':
            response['authority'] = 'read-only'
            result = board.open(request, current)
        else:
            result = _execute(request, current)
        response.update(result=result, status='ok' if result['state'] == 'observed' else result['state'])
    except (Stop, ValueError, RecursionError, manager.Refusal, OSError, sqlite3.Error, StorageError, private.ConsentError) as exc:
        reason = exc.reason if isinstance(exc, Stop) else 'check-request-and-installation'
        response.update(status='blocked', reason=reason)
    if response['status'] != 'ok':
        response['next'] = ('Restart with a qualified flights session.' if response.get('reason') == 'qualified-session-required'
                            else 'Stop this source. Inspect the gap or continue manually; do not infer no service.')
        if response['authority'] == 'local-only':
            response['next'] = ('Leave ages unresolved until the traveler completes private review.'
                                if request['operation']=='travelers' else 'Inspect watch status and local enrollment.')
        if response['authority'] == 'read-only':
            response['next'] = 'Refresh the comparison if stale. Use the qualified session; no choice was made.'
    return response
