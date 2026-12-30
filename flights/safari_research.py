"""Attended, scoped account-only research over an enrolled Safari session.

The inquiry is a typed traveler request on stdin; page text and approval flags
are never inputs. The signed app holds the one-use grant and returns validated,
sanitized evidence; this module validates the echoed scope, keeps it in private
storage separate from public evidence and prints only that sanitized record.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys

from flights import manager, safari_setup
from flights.storage import Storage, StorageError

SITES = {'delta': 'https://www.delta.com', 'virgin': 'https://www.virginatlantic.com'}
LIMIT = 16384
CABINS = ('economy', 'premium', 'business', 'first')
KINDS = ('awards', 'terms')
REFUSALS = {'not-enrolled', 'permission-missing', 'busy', 'unbound', 'mismatch', 'auth-required',
            'ambiguous', 'off-origin', 'unavailable-control', 'denied', 'unsupported',
            'invalid-inquiry', 'team-build-required'}
KEY = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
MARKET = re.compile(r'^[A-Z]{2}$')
PROGRAM = re.compile(r'^[a-z0-9-]{1,40}$')
CODE = re.compile(r'^[A-Z]{3}$')
DAY = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
LOWER = re.compile(r'^[a-z0-9-]{1,40}$')
CURRENCY = re.compile(r'^[A-Z]{3}$')
DESIGNATOR = re.compile(r'^[A-Z0-9]{2}[0-9]{1,4}[A-Z]?$')
CLOCK = re.compile(r'^([01][0-9]|2[0-3]):[0-5][0-9]$')
INQUIRY_KEYS = {'run', 'revision', 'market', 'kind', 'program', 'origin', 'destination',
                'outbound', 'returnDate', 'cabin', 'adults', 'children'}
OFFER_KEYS = {'id', 'points', 'displayed_points', 'currency', 'taxes_minor', 'legs', 'gaps'}
LEG_KEYS = {'date', 'operating', 'marketed', 'cabin', 'brand', 'departure', 'arrival',
            'arrival_date', 'stops'}
RECORD_KEYS = {'site', 'kind', 'program', 'run', 'revision', 'market', 'origin', 'destination',
               'outbound', 'return_date', 'cabin', 'adults', 'children', 'observed_at', 'offers', 'gaps'}


def _day(value):
    if not isinstance(value, str) or not DAY.match(value):
        return False
    return 1 <= int(value[5:7]) <= 12 and 1 <= int(value[8:10]) <= 31 and 2020 <= int(value[:4]) <= 2100


def _int(value, low, high):
    return type(value) is int and low <= value <= high


def _tokens(value, limit):
    return isinstance(value, list) and len(value) <= limit and all(
        isinstance(item, str) and LOWER.match(item) for item in value)


def validate(data):
    """Return the exact inquiry object or raise ValueError; never repairs input."""
    if not isinstance(data, dict) or set(data) != INQUIRY_KEYS:
        raise ValueError('inquiry')
    if not (isinstance(data['run'], str) and KEY.match(data['run'])
            and _int(data['revision'], 0, 1_000_000)
            and isinstance(data['market'], str) and MARKET.match(data['market'])
            and data['kind'] in KINDS
            and isinstance(data['program'], str) and PROGRAM.match(data['program'])
            and _int(data['adults'], 1, 9)
            and isinstance(data['children'], list) and len(data['children']) <= 8 - data['adults'] + 1
            and all(_int(age, 2, 17) for age in data['children'])):
        raise ValueError('inquiry')
    for key in ('origin', 'destination', 'outbound', 'returnDate', 'cabin'):
        if not isinstance(data[key], str):
            raise ValueError('inquiry')
    if data['kind'] == 'awards':
        if (data['cabin'] not in CABINS or not CODE.match(data['origin']) or not CODE.match(data['destination'])
                or data['origin'] == data['destination'] or not _day(data['outbound'])
                or (data['returnDate'] != '' and not (_day(data['returnDate']) and data['returnDate'] > data['outbound']))):
            raise ValueError('inquiry')
    elif (data['origin'] or data['destination'] or data['outbound'] or data['returnDate']
          or data['cabin'] or data['children']):
        raise ValueError('inquiry')
    return data


def _leg(value):
    if not isinstance(value, dict) or set(value) != LEG_KEYS:
        return False
    return (_day(value['date']) and _day(value['arrival_date']) and value['arrival_date'] >= value['date']
            and isinstance(value['operating'], str) and len(value['operating']) <= 8
            and DESIGNATOR.match(value['operating']) and re.search(r'[A-Z]', value['operating'][:2])
            and value['marketed'] == '' and value['cabin'] in CABINS
            and isinstance(value['brand'], str) and LOWER.match(value['brand'])
            and isinstance(value['departure'], str) and CLOCK.match(value['departure'])
            and isinstance(value['arrival'], str) and CLOCK.match(value['arrival'])
            and _int(value['stops'], 0, 3))


def _offer(value):
    if not isinstance(value, dict) or set(value) != OFFER_KEYS:
        return False
    return (isinstance(value['id'], str) and LOWER.match(value['id'])
            and _int(value['points'], 0, 1_000_000_000) and _int(value['displayed_points'], 0, 1_000_000_000)
            and isinstance(value['currency'], str) and CURRENCY.match(value['currency'])
            and _int(value['taxes_minor'], 0, 1_000_000_000)
            and isinstance(value['legs'], list) and 1 <= len(value['legs']) <= 6
            and all(_leg(leg) for leg in value['legs']) and _tokens(value['gaps'], 8))


def record(site, inquiry, evidence):
    """Bind the observed evidence to the exact inquiry; any drift is unconfirmed."""
    if not isinstance(evidence, dict) or set(evidence) != RECORD_KEYS:
        raise ValueError('evidence')
    echo = {'site': SITES[site], 'kind': inquiry['kind'], 'program': inquiry['program'],
            'run': inquiry['run'], 'revision': inquiry['revision'], 'market': inquiry['market'],
            'origin': inquiry['origin'], 'destination': inquiry['destination'],
            'outbound': inquiry['outbound'], 'return_date': inquiry['returnDate'],
            'cabin': inquiry['cabin'], 'adults': inquiry['adults'], 'children': inquiry['children']}
    if any(evidence[key] != value for key, value in echo.items()):
        raise ValueError('evidence')
    if (not _int(evidence['observed_at'], 1_500_000_000, 4_000_000_000)
            or not isinstance(evidence['offers'], list) or len(evidence['offers']) > 30
            or not all(_offer(offer) for offer in evidence['offers'])
            or len({offer['id'] for offer in evidence['offers']}) != len(evidence['offers'])
            or not _tokens(evidence['gaps'], 12)):
        raise ValueError('evidence')
    return evidence


def persist(evidence):
    """Keep scoped evidence only in the private store, tied to its research run."""
    encoded = json.dumps(evidence, sort_keys=True, separators=(',', ':')).encode()
    ref = 'research:' + hashlib.sha256(encoded).hexdigest()[:32]
    with Storage() as store:
        if not store.connection.execute('SELECT 1 FROM storage_runs WHERE id=?',
                                        (evidence['run'],)).fetchone():
            store.create_run(evidence['run'])
        prior = store.connection.execute(
            "SELECT 1 FROM storage_records WHERE id=? AND run_id=? AND kind='research-evidence'",
            (ref, evidence['run'])).fetchone()
        if not prior:
            store.put_record(ref, evidence['run'], 'research-evidence',
                             {'adapter': 'safari-research-v1', 'account_only': True, 'evidence': evidence})
    return ref


def main(site, *, source=None, output=None):
    output = output or sys.stdout
    if site not in SITES:
        print('Use flights safari research {delta,virgin}.', file=sys.stderr)
        return 2
    raw = (source or sys.stdin).read(LIMIT + 1)
    try:
        if len(raw) > LIMIT:
            raise ValueError('inquiry')
        inquiry = validate(json.loads(raw))
    except (ValueError, UnicodeError):
        print(json.dumps({'site': site, 'status': 'invalid-inquiry'}, sort_keys=True), file=output)
        return 2
    return _execute(site, inquiry, output=output)


def _execute(site, inquiry, *, output=None, command=None):
    output = output or sys.stdout
    with manager.mutation_lock():
        from flights.update import pending_update
        if pending_update():
            raise manager.Refusal('finish the interrupted update before using Safari support')
        info = manager.load_receipt()
        receipt = info['integrations'].get('safari')
        if receipt is None:
            raise manager.Refusal('run flights setup safari to enroll the optional signed app')
        app = safari_setup.app_path(manager.ROOT, receipt)
        runner = command or safari_setup._command
        result = runner([app / 'Contents/MacOS/Flights', '--research', site],
                        timeout=170, input=json.dumps(inquiry))
    lines = result.stdout.splitlines()
    if result.returncode == 0 and len(lines) == 2 and lines[0] == 'researched':
        try:
            evidence = record(site, inquiry, json.loads(lines[1]))
        except ValueError:
            print(json.dumps({'site': site, 'status': 'unconfirmed'}, sort_keys=True), file=output)
            return 1
        try:
            ref = persist(evidence)
        except (StorageError, OSError):
            print(json.dumps({'site': site, 'status': 'private-storage-unavailable'}, sort_keys=True), file=output)
            return 1
        print(json.dumps({'adapter': 'safari-research-v1', 'account_only': True, 'evidence': evidence,
                          'record': ref, 'site': site, 'status': 'researched'}, sort_keys=True), file=output)
        return 0
    status = lines[0].strip() if len(lines) == 1 else ''
    if result.returncode == 2 and status in REFUSALS:
        print(json.dumps({'site': site, 'status': status}, sort_keys=True), file=output)
        return 2
    print(json.dumps({'site': site, 'status': 'failed'}, sort_keys=True), file=output)
    return 1
