"""Local, non-authoritative research interface. No browsing or payment authority."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import unquote, urlsplit

from flights import manager
from flights.storage import Storage, StorageError
from scripts.validate_pack import LINK, anchors

SCHEMA = 'flights/v1'
PACK = manager.ROOT / 'skills/flights'
MAX_INPUT = 256 * 1024
IDENTIFIER = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,95}')
GUIDE = re.compile(r'(?:SKILL|(?:[a-z0-9-]+/){1,2}GUIDE)\.md')


class Invalid(ValueError):
    pass


def _read(path):
    if not isinstance(path, str) or not GUIDE.fullmatch(path):
        raise Invalid('Unknown guide path; start at SKILL.md.')
    file = PACK / path
    if file.resolve() != file or not file.is_file() or file.stat().st_size > 48 * 1024:
        raise Invalid('Guide missing, too large or outside the installed pack. Run flights doctor.')
    return file.read_text(encoding='utf-8')


def guide(payload):
    if payload.keys() - {'path', 'from'} or not isinstance(payload.get('path'), str):
        raise Invalid('Supply a guide path and the referring guide.')
    path, _, anchor = payload['path'].partition('#')
    parent = payload.get('from')
    if path != 'SKILL.md':
        if not isinstance(parent, str):
            raise Invalid('Start with SKILL.md; give the referring guide as from.')
        origin = parent.partition('#')[0]
        for reference in LINK.findall(_read(origin)):
            link = urlsplit(reference)
            if link.scheme or link.netloc or link.path.startswith('/'):
                continue
            target = (PACK / origin).parent / unquote(link.path) if link.path else PACK / origin
            if target.resolve() == PACK / path:
                break
        else:
            raise Invalid('The current guide does not link to the requested operation.')
    text = _read(path)
    if anchor and anchor not in anchors(text):
        raise Invalid('Missing section; stop and check the installed revision.')
    return {'path': path, 'text': text}


def _validate_request(request):
    required = {'schema', 'request_id', 'operation', 'run_id', 'revision', 'payload'}
    if not isinstance(request, dict) or request.keys() != required or request['schema'] != SCHEMA:
        raise Invalid('Expected a flights/v1 request with exactly six fields.')
    for field in ('operation','run_id','request_id'):
        if not isinstance(request[field], str) or not IDENTIFIER.fullmatch(request[field]):
            raise Invalid(f'Invalid {field}.')
    if type(request['revision']) is not int or not 1 <= request['revision'] < 2**63:
        raise Invalid('Revision must be a positive integer.')
    if not isinstance(request['payload'], dict):
        raise Invalid('The payload must be an object.')


def _unique(entries):
    obj = dict(entries)
    if len(obj) != len(entries):
        raise Invalid('Duplicate request fields.')
    return obj


def _invalid_number(value):
    raise Invalid('Non-finite quantities are not supported.')


def _public_text(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value, re.ASCII):
        raise Invalid('Use a short, non-identifying research label or code.')


def _manual_fields(payload):
    """Accept research labels, never arbitrary airline page text, IDs or source URLs."""
    for tasks in ('tasks', 'children'):
        batch = payload.get(tasks, [])
        if not isinstance(batch, list):
            raise Invalid('Expected a list of research tasks.')
        for task in batch:
            if not isinstance(task, dict):
                raise Invalid('Expected an object for each research task.')
            for key in ('source','market','journey_shape','cabin','query_variant'):
                _public_text(task.get(key), r'[a-zA-Z0-9_.-]{1,64}')
            if not isinstance(task.get('party'), list):
                raise Invalid('Expected a list of party references.')
            for member in task['party']:
                _public_text(member, r'[a-zA-Z0-9_-]{1,48}')
    obs = payload.get('observation', {})
    if not isinstance(obs, dict) or not isinstance(obs.get('offers', []), list):
        raise Invalid('Expected structured evidence.')
    if 'reason' in obs:
        _public_text(obs['reason'], r'[a-zA-Z0-9 _.-]{1,80}')
    for offer in obs.get('offers', []):
        if not isinstance(offer, dict):
            raise Invalid('Expected a structured offer.')
        _public_text(offer.get('seller'), r'[a-zA-Z0-9 .-]{1,64}')
        _public_text(offer.get('offer_key'), r'[a-zA-Z0-9_.-]{1,64}')


def research(request):
    from flights.ledger import Ledger, LedgerError

    op, payload = request['operation'], request['payload']
    if op not in {'plan', 'next', 'observe', 'compare', 'select', 'cancel'}:
        raise Invalid('Unsupported operation. Only local planning is available; no purchase or account access.')
    _manual_fields(payload)
    if op == 'plan':
        brief = payload.get('request')
        if 'resolved_intent' in payload:
            from flights.intent import resolve
            snapshot = payload['resolved_intent']
            if not isinstance(snapshot, dict):
                raise Invalid('Expected a resolved trip snapshot.')
            effective = resolve({'request': snapshot.get('request'), 'policy': snapshot.get('policy')})
            if effective != snapshot or effective['status'] != 'ok':
                raise Invalid('Resolve this request again; the snapshot changed or has open issues.')
            trip = effective['request']
            if (brief != {k:trip[k] for k in ('origin','destination')}
                    or payload.get('policy_revision') != effective['policy']['revision']):
                raise Invalid('The route or policy revision differs from the trip snapshot.')
            members = sorted(m['traveler_ref'] for m in trip['party'])
            for task in payload.get('tasks', []):
                cabins = ('schedule',) if task['journey_shape'] == 'schedule' else ('first', 'business', 'first_business')
                if (sorted(task['party']) != members or task.get('market') != trip['point_of_sale']
                        or task.get('cabin') not in cabins):
                    raise Invalid('Task party, point of sale or cabin does not match this trip.')
            payload = {k:v for k,v in payload.items() if k != 'resolved_intent'}
            payload['request'] = effective
        else:
            if not isinstance(brief, dict) or set(brief) != {'origin','destination'}:
                raise Invalid('Supply only origin and destination airport codes in request.')
        for code in brief.values():
            _public_text(code, r'[A-Z]{3}')
        if brief['origin'] == brief['destination']:
            raise Invalid('Select distinct airports.')
        _public_text(payload.get('policy_revision'), r'[a-zA-Z0-9_.:-]{1,64}')
    try:
        with Storage() as store:
            ledger = Ledger(store)
            if op == 'plan' and payload['policy_revision'].startswith('preferences-'):
                from flights.intent import Preferences
                # Existing plans are immutable, including after revocation.
                # The ledger still verifies every byte of a replay.
                prior = store.connection.execute(
                    'SELECT 1 FROM ledger_plans WHERE run_id=? AND revision=?',
                    (request['run_id'], request['revision'])).fetchone()
                if not prior:
                    proposed = payload['request'].get('policy')
                    if not proposed or proposed != Preferences(store).snapshot():
                        raise Invalid('No matching active preference revision. Resolve the trip again.')
            return ledger.execute(op, request['request_id'], request['run_id'],
                                  request['revision'], payload)
    except LedgerError as exc:
        raise Invalid(str(exc)) from None


def execute(request):
    op, payload = request['operation'], request['payload']
    if op == 'guide':
        return guide(payload)
    if op == 'intent':
        from flights.intent import IntentError, resolve
        try:
            return resolve(payload)
        except IntentError as exc:
            raise Invalid(str(exc)) from None
    if op == 'dates':
        from flights.dates import DateError, expand
        try:
            return expand(payload)
        except DateError as exc:
            raise Invalid(str(exc)) from None
    if op == 'overnight':
        from flights.overnight import OvernightError, evaluate
        try:
            result = evaluate(payload)
        except OvernightError as exc:
            raise Invalid(str(exc)) from None
        if len(json.dumps(result)) > 240000:
            raise Invalid('Overnight comparison exceeds the host budget. Split by hotel design or sale.')
        return result
    if op == 'classes':
        from flights import classes, ranking
        try:
            return classes.execute(request)
        except ranking.RankingError as exc:
            raise Invalid(str(exc)) from None
    if op in ('rank', 'results', 'choose'):
        from flights.ranking import RankingError, execute as ranking
        try:
            return ranking(request)
        except RankingError as exc:
            raise Invalid(str(exc)) from None
    if op == 'seats':
        from flights.seats import SeatError, evaluate
        try:
            return evaluate(payload)
        except SeatError as exc:
            raise Invalid(str(exc)) from None
    if op == 'inventory':
        from flights.inventory import InventoryError, evaluate
        try:
            result = evaluate(payload)
        except InventoryError as exc:
            raise Invalid(str(exc)) from None
        if len(json.dumps(result)) > 240000:
            raise Invalid('Inventory exceeds the host budget. Split the frozen scope by seller or date pair.')
        return result
    if op == 'layout':
        from flights.layout import LayoutError, evaluate
        try:
            return evaluate(payload)
        except LayoutError as exc:
            raise Invalid(str(exc)) from None
    if op == 'boundary':
        from flights.boundary import BoundaryError, evaluate
        try:
            return evaluate(payload)
        except BoundaryError as exc:
            raise Invalid(str(exc)) from None
    if op == 'connections':
        from flights.connections import ConnectionError, evaluate
        try:
            return evaluate(payload)
        except ConnectionError as exc:
            raise Invalid(str(exc)) from None
    if op == 'rest':
        from flights.rest import RestError, evaluate
        try:
            return evaluate(payload)
        except RestError as exc:
            raise Invalid(str(exc)) from None
    if op in ('partitions', 'ticket-prices', 'awards'):
        from flights import partitions
        from flights.routes import RouteError
        from flights.quotes import QuoteError
        try:
            if op == 'partitions':
                return partitions.execute(request)
            if not {'plan_id', 'design_id'} <= payload.keys():
                raise Invalid('Select a current ticket design before pricing.')
            with Storage() as store:
                selected = partitions.resolve(store, request, payload['plan_id'], payload['design_id'])
                evidence = {k:v for k,v in payload.items() if k not in ('plan_id','design_id')}
                if op == 'awards':
                    from flights.awards import evaluate as evaluate_price
                else:
                    from flights.ticket_prices import evaluate as evaluate_price
                result = evaluate_price(*selected, evidence, int(store.clock()))
            if len(json.dumps(result)) > 240000:
                raise Invalid('Ticket evidence exceeds the host limit. Reduce optional detail, not party or ticket scope.')
            return result
        except (RouteError, QuoteError) as exc:
            raise Invalid(str(exc)) from None
    if op == 'network':
        from flights import network
        from flights.dates import DateError
        from flights.routes import RouteError
        try:
            return network.execute(request)
        except (RouteError, DateError) as exc:
            raise Invalid(str(exc)) from None
    if op == 'routes':
        from flights.routes import RouteError, enumerate_routes
        try:
            return enumerate_routes(payload)
        except RouteError as exc:
            raise Invalid(str(exc)) from None
    if op == 'transfer':
        from flights.transfers import TransferError, evaluate
        try:
            return evaluate(payload)
        except TransferError as exc:
            raise Invalid(str(exc)) from None
    if op == 'quote':
        from flights.quotes import QuoteError, evaluate
        try:
            return evaluate(payload)
        except QuoteError as exc:
            raise Invalid(str(exc)) from None
    return research(request)


def local():
    response = {'schema': SCHEMA}
    code = 0
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise Invalid('Request exceeds 256 KiB.')
        request = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_number)
        _validate_request(request)
        response.update({k: request[k] for k in ('request_id', 'operation', 'run_id', 'revision')})
        result = execute(request)
        status = 'needs_input' if result.get('status') == 'needs_input' else 'ok'
        response.update(status=status, result=result, authority='local-only')
        if status == 'needs_input':
            response['next'] = 'clarify the listed issues before planning'
    except (Invalid, StorageError) as exc:
        response.update(status='blocked', reason=str(exc))
        code = 75 if isinstance(exc, StorageError) and 'locked by another' in str(exc) else 2
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        response.update(status='blocked', reason='Invalid JSON or unsupported value; check the operation guide.')
        code = 2
    except (sqlite3.Error, OSError):
        response.update(status='failed', reason='Local state unavailable. Check storage and run flights doctor.')
        code = 1
    print(json.dumps(response, allow_nan=False, sort_keys=True))
    return code
