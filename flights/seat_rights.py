"""Resolve supplied seller seat rights and price proposals; never select or buy seats."""
from __future__ import annotations

from datetime import date
import json
import re


class RightsError(ValueError):
    """Malformed or over-budget sanitized evidence; supplied values are never echoed."""


def _require(condition, message='Invalid seat-rights input. Use the documented evidence contract.'):
    if not condition:
        raise RightsError(message)


def _fields(value, required, optional=()):
    _require(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
             'Missing or unsupported seat-rights fields.')


def _code(value):
    _require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value) is not None,
             'Use opaque references, not identifying values, URLs or page text.')
    return value


def _number(value):
    _require(type(value) is int and 0 <= value <= 2**53-1, 'Expected a nonnegative whole number.')
    return value


def _currency(value):
    _require(isinstance(value, str) and re.fullmatch(r'[A-Z]{3}', value) is not None,
             'Expected an uppercase three-letter currency.')
    return value


def _ids(value, maximum):
    _require(isinstance(value, list) and len(value) <= maximum, 'Expected a bounded reference list.')
    for item in value:
        _code(item)
    _require(len(value) == len(set(value)), 'References must be distinct.')
    return value


def _fingerprint(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def _record(value):
    _fields(value, {'status', 'fee_id', 'amount_minor'})
    status, fee, amount = value['status'], value['fee_id'], value['amount_minor']
    _require(status in ('included', 'paid', 'occupied', 'blocked', 'locked', 'unknown'))
    if fee is not None:
        _code(fee)
    if amount is not None:
        _number(amount)
    if status == 'included':
        _require(fee is None and amount == 0, 'Included seats require explicit zero additional cost.')
    elif status == 'paid':
        _require(fee is not None, 'Paid seats require a seller fee-line reference.')
    elif status == 'locked':
        _require(fee is not None or amount in (None, 0), 'A nonzero seat charge needs a seller line.')
    else:
        _require(fee is None and amount is None, 'Unavailable or unknown seats cannot establish a price.')
    return value


def _unknown():
    return dict(status='unknown', fee_id=None, amount_minor=None)


def _scope(raw):
    _fields(raw, {'ticket', 'segments', 'party', 'market', 'access', 'travel_date', 'seller', 'product',
                  'flight_revision', 'equipment_revision', 'configuration', 'map_revision'})
    _require(len(_ids(raw['segments'], 1)) == 1)
    _ids(raw['party'], 32)
    for name in ('ticket', 'market', 'seller', 'product'):
        if raw[name] is not None:
            _code(raw[name])
    for name in ('access', 'flight_revision', 'equipment_revision', 'configuration', 'map_revision'):
        _code(raw[name])
    try:
        _require(isinstance(raw['travel_date'], str) and date.fromisoformat(raw['travel_date']).isoformat()
                 == raw['travel_date'])
    except ValueError:
        raise RightsError('Expected a local date in YYYY-MM-DD form.') from None


def _observation(item, leg, context, now):
    _fields(item, {'id', 'kind', 'segment', 'value', 'unit', 'source_kind', 'locator', 'observed_at',
                   'scope', 'confidence'}, {'valid_until', 'reason'})
    for name in ('id', 'segment', 'source_kind', 'locator'):
        _code(item[name])
    if 'reason' in item:
        _code(item['reason'])
    _require(item['kind'] in ('seat_map', 'seat_rights'))
    _require(item['unit'] == {'seat_map': 'seat_availability', 'seat_rights': 'seat_entitlement'}[item['kind']])
    _require(item['confidence'] in ('confirmed', 'inferred', 'unknown', 'conflicting'))
    _number(item['observed_at'])
    _require(item['observed_at'] <= now, 'Evidence cannot be observed in the future.')
    if item.get('valid_until') is not None:
        _number(item['valid_until'])
        _require(item['valid_until'] >= item['observed_at'], 'Evidence expires before it was observed.')
    raw, value = item['scope'], item['value']
    _scope(raw)
    if value is None:
        _require(item['confidence'] in ('unknown', 'conflicting'))
    else:
        if item['kind'] == 'seat_map':
            _fields(value, {'selection', 'seats'})
            _require(value['selection'] in ('available', 'locked'))
        else:
            _fields(value, {'currency', 'seats'})
            _currency(value['currency'])
        _require(isinstance(value['seats'], dict) and len(value['seats']) <= 1000,
                 'Seat evidence exceeds the per-segment budget.')
        for seat, record in value['seats'].items():
            _code(seat)
            if item['kind'] == 'seat_map':
                _require(record in ('available', 'occupied', 'blocked', 'unknown'))
            else:
                _record(record)
        if item['kind'] == 'seat_rights':
            _fees(value['seats'])
    if item['segment'] != leg['segment'] or raw['segments'] != [leg['segment']] or raw['travel_date'] != leg['date']:
        return 'seat-scope-mismatch'
    if raw['flight_revision'] != leg['flight_revision']:
        return 'seat-flight-revised'
    if raw['equipment_revision'] != leg['equipment_revision'] or raw['configuration'] != leg['configuration']:
        return 'seat-equipment-revised'
    physical = (item['kind'] == 'seat_map' and item['source_kind'] == 'operator'
                and all(raw[name] is None for name in ('ticket', 'seller', 'product', 'market'))
                and not raw['party'] and raw['access'] == 'public')
    sale = (raw['ticket'] == context['ticket'] and raw['seller'] == leg['seller']
            and raw['product'] == leg['product'] and set(raw['party']) == set(leg['party'])
            and raw['market'] == context['market'] and raw['access'] == context['access'])
    if not physical and not sale:
        return 'seat-sale-scope-mismatch'
    if item['source_kind'] not in ('seller', 'operator') or (item['kind'] == 'seat_rights' and item['source_kind'] != 'seller'):
        return 'seat-non-authoritative-source'
    return None


def _fees(seats):
    """One seller line has one amount, including when repeated for a paid pair."""
    fees = {}
    for record in seats.values():
        fee, amount = record['fee_id'], record['amount_minor']
        if fee is not None:
            if fee not in fees or fees[fee] is None:
                fees[fee] = amount
            elif amount is not None:
                _require(fees[fee] == amount, 'Conflicting amounts for one seller fee line.')
    return fees


def _latest(items, now, gaps):
    groups = {}
    for item in items:
        scope = dict(item['scope'], party=sorted(item['scope']['party']))
        # A new map invalidates the previous map, even when the new read expired.
        del scope['map_revision']
        key = (item['kind'], item['source_kind'], _fingerprint(scope))
        groups.setdefault(key, []).append(item)
    current, heads = [], []
    for group in groups.values():
        newest = max(item['observed_at'] for item in group)
        for item in group:
            if item['observed_at'] != newest:
                continue
            heads.append(item)
            deadline = item['observed_at'] + 900
            if item.get('valid_until') is not None:
                deadline = min(deadline, item['valid_until'])
            if now >= deadline:
                gaps.add('seat-evidence-expired')
            else:
                current.append(item)
    return current, heads


def _resolved(items, kind, gaps):
    selected = [item for item in items if item['kind'] == kind]
    label = 'seat-map' if kind == 'seat_map' else 'seller-entitlement'
    if not selected:
        return None
    if any(item['confidence'] == 'conflicting' for item in selected):
        gaps.add(label + '-conflicting')
        return None
    known = [item for item in selected if item['value'] is not None]
    identities = {_fingerprint(dict(value=item['value'], map_revision=item['scope']['map_revision'])) for item in known}
    if len(identities) > 1:
        gaps.add(label + '-conflicting')
        return None
    confirmed = [item for item in known if item['confidence'] == 'confirmed']
    if not confirmed:
        gaps.add(label + '-unverified')
        return None
    return max(confirmed, key=lambda item: (item['observed_at'], item['id']))


def resolve(leg, context, evidence, now, currency):
    """Resolve exact-sale seller rights; an operating-airline map is not entitlement."""
    _number(now)
    _currency(currency)
    _require(isinstance(evidence, list) and len(evidence) <= 1200, 'Seat evidence exceeds the observation budget.')
    _require(isinstance(leg, dict) and isinstance(context, dict))
    _require(leg.get('layout_state') == 'verified' and isinstance(leg.get('seat_graph'), dict),
             'Seat rights require the verified dated layout leg.')
    for name in ('segment', 'date', 'flight_revision', 'equipment_revision', 'configuration', 'seller', 'product', 'party', 'sold'):
        _require(name in leg)
    for name in ('ticket', 'market', 'access'):
        _require(name in context)
    _require(isinstance(leg['sold'], dict) and 'cabin' in leg['sold'])
    nodes = leg['seat_graph'].get('nodes')
    _require(isinstance(nodes, list) and len(nodes) <= 1000, 'Seat graph exceeds the per-segment budget.')
    graph_ids = {node['id'] for node in nodes}
    seats = {node['id']: None for node in nodes if node['cabin'] == leg['sold']['cabin']}
    gaps, applicable, seen = set(), [], set()
    for item in evidence:
        reason = _observation(item, leg, context, now)
        _require(item['id'] not in seen, 'Observation references must be distinct.')
        seen.add(item['id'])
        if reason:
            gaps.add(reason)
        else:
            if item['value'] is not None:
                _require(set(item['value']['seats']) <= graph_ids, 'Seat evidence is outside the verified graph.')
            applicable.append(item)
    current, heads = _latest(applicable, now, gaps)
    seat_map = _resolved(current, 'seat_map', gaps)
    rights = _resolved(current, 'seat_rights', gaps)
    if rights is not None and rights['value']['currency'] != currency:
        gaps.add('seat-currency-mismatch')
        rights = None
    conflicts = {'seat-map-conflicting', 'seller-entitlement-conflicting'} & gaps
    if seat_map and rights and seat_map['scope']['map_revision'] != rights['scope']['map_revision']:
        gaps.add('seat-map-revised')
        rights = None
    if conflicts:
        # No current map identity is proved; never pick a convenient version.
        seat_map, rights = None, None
    current_ids = {item['id'] for item in current}
    failed_heads = [item for item in heads if item['id'] not in current_ids or item['confidence'] != 'confirmed']
    for source in (seat_map, rights):
        if source is not None and any(item['scope']['map_revision'] != source['scope']['map_revision']
                                      and item['observed_at'] >= source['observed_at'] for item in failed_heads):
            # An expired/failed read of a newer version cannot revive old rights.
            gaps.add('seat-map-revised')
            seat_map, rights = None, None
            break
    source = rights or seat_map
    if source is None:
        gaps.add('seat-map-unverified')
    if rights is None:
        gaps.add('seller-entitlement-unverified')
    raw_map = seat_map['value']['seats'] if seat_map else {}
    raw_rights = rights['value']['seats'] if rights else {}
    fee_amounts = _fees(raw_rights)
    for seat in seats:
        original = raw_rights.get(seat)
        record = dict(original) if original is not None else _unknown()
        physical = raw_map.get(seat, 'unknown')
        if physical in ('occupied', 'blocked'):
            if record['status'] in ('included', 'paid', 'locked'):
                gaps.add('seat-availability-conflicting')
            record = dict(status=physical, fee_id=None, amount_minor=None)
        elif seat_map and seat_map['value']['selection'] == 'locked' and record['status'] not in ('occupied', 'blocked'):
            record['status'] = 'locked'
        if record['fee_id'] is not None:
            record['amount_minor'] = fee_amounts[record['fee_id']]
        seats[seat] = record
    if any(record['status'] == 'locked' for record in seats.values()):
        gaps.add('seat-selection-locked')
    if any(record['status'] == 'unknown' for record in seats.values()):
        gaps.add('seat-availability-unverified')
    return dict(seats=seats, gaps=sorted(gaps), locator=source['locator'] if source else None,
                observed_at=source['observed_at'] if source else None,
                map_revision=source['scope']['map_revision'] if source else None)


def price(assignment, seats, currency):
    """Price only proposed seats, charging each exact seller line once, with no FX."""
    _currency(currency)
    _require(isinstance(assignment, dict) and 0 < len(assignment) <= 32, 'Provide a bounded whole-party assignment.')
    _require(isinstance(seats, dict) and len(seats) <= 1000, 'Seat pricing exceeds the per-segment budget.')
    for traveler, seat in assignment.items():
        _code(traveler)
        _code(seat)
    _require(len(set(assignment.values())) == len(assignment), 'A seat cannot be assigned twice.')
    for seat, record in seats.items():
        _code(seat)
        _record(record)
    fee_amounts = _fees(seats)
    lines, gaps, selectable = {}, set(), True
    for traveler, seat in sorted(assignment.items()):
        record = seats.get(seat)
        if record is None:
            record = _unknown()
        status, fee, amount = record['status'], record['fee_id'], record['amount_minor']
        if status not in ('included', 'paid'):
            selectable = False
            gaps.add('seat-selection-locked' if status == 'locked' else 'seat-' + status)
        if fee is not None:
            amount = fee_amounts[fee]
            line = lines.setdefault(fee, dict(fee_id=fee, amount_minor=amount, currency=currency, seats=[], travelers=[]))
            line['seats'].append(seat)
            line['travelers'].append(traveler)
        if amount is None:
            gaps.add('unpriced-required-seat')
    ordered = []
    for fee in sorted(lines):
        line = lines[fee]
        line['seats'].sort()
        line['travelers'].sort()
        ordered.append(line)
    total = None if 'unpriced-required-seat' in gaps else sum(line['amount_minor'] for line in ordered)
    _require(total is None or total <= 2**53-1, 'Seat total exceeds the integer amount budget.')
    return dict(total_minor=total, lines=ordered, gaps=sorted(gaps), selectable=selectable)
