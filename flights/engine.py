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
    if op == 'plan':
        brief = payload.get('request')
        if not isinstance(brief, dict) or set(brief) != {'origin','destination'}:
            raise Invalid('Supply only origin and destination airport codes in request.')
        for code in brief.values():
            _public_text(code, r'[A-Z]{3}')
        if brief['origin'] == brief['destination']:
            raise Invalid('Select distinct airports.')
        _public_text(payload.get('policy_revision'), r'[a-zA-Z0-9_.-]{1,64}')
    _manual_fields(payload)
    try:
        with Storage() as store:
            return Ledger(store).execute(op, request['request_id'], request['run_id'],
                                         request['revision'], payload)
    except LedgerError as exc:
        raise Invalid(str(exc)) from None


def execute(request):
    op, payload = request['operation'], request['payload']
    if op == 'guide':
        return guide(payload)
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
        response.update(status='ok', result=result, authority='local-only')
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
