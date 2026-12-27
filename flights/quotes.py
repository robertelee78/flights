"""Reconcile complete seller offers, never independently advertised leg minima."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import re
import time


class QuoteError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise QuoteError(message)


def _fields(obj, required, optional=()):
    _require(isinstance(obj, dict) and set(required) <= obj.keys() <= set(required) | set(optional),
             'Missing or unexpected quote fields.')


def _token(value):
    _require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value),
             'Use an opaque label, not a URL or personal information.')
    return value


def _count(n, minimum=0):
    _require(type(n) is int and minimum <= n <= 2**53 - 1, 'Expected a safe whole number in the declared unit.')
    return n


def _list(items):
    _require(isinstance(items, list), 'Expected a list.')
    return items


def _ids(items):
    ids = tuple(map(_token, _list(items)))
    _require(ids and len(ids) == len(set(ids)), 'Expected distinct nonempty references.')
    return ids


def _currency(value):
    _require(re.fullmatch('[A-Z]{3}', _token(value)), 'Use an uppercase currency code.')
    return value


@dataclass(frozen=True)
class Scope:
    ticket: str
    segments: tuple[str, ...]
    party: tuple[str, ...]
    market: str
    access: str
    travel_date: str


@dataclass(frozen=True)
class Fact:
    value: object
    unit: str
    source_kind: str
    locator: str
    observed_at: int
    scope: Scope
    confidence: str
    valid_until: int | None = None
    reason: str | None = None

    def __post_init__(self):
        for token in (self.unit, self.source_kind, self.locator):
            _token(token)
        _count(self.observed_at)
        if self.valid_until is not None:
            _count(self.valid_until)
        _require(self.confidence in ('confirmed', 'inferred', 'unknown', 'conflicting'), 'Invalid evidence confidence.')

    def deadlines(self):
        end = self.valid_until if self.valid_until is not None else self.observed_at + 86400
        return min(end, self.observed_at + 900), min(end, self.observed_at + 86400)


def _direction_map(directions):
    _require(isinstance(directions, dict) and set(directions) in ({'outbound'}, {'outbound', 'return'}),
             'Provide outbound and optional return directions.')
    segments = {}
    for direction, values in directions.items():
        for part in _list(values):
            _fields(part, ('id','date','flight','cabin','brand'))
            key = _token(part['id'])
            _require(key not in segments, 'A segment occurs twice.')
            for field in ('flight','cabin','brand'):
                _token(part[field])
            try:
                _require(date.fromisoformat(part['date']).isoformat() == part['date'], 'Invalid local flight date.')
            except (ValueError, TypeError):
                raise QuoteError('Expected an ISO local flight date.') from None
            segments[key] = direction, part
        _require(values, 'An empty direction cannot be priced.')
    return segments


def _ticket(data, party, market, segments, now):
    _fields(data, ('id','segments','seller','kind','locator','observed_at','currency','party',
                   'available','base_minor','taxes_included','fees','required','path','terms'),
            ('valid_until','confidence','requires_login','invalidated','displayed_minor'))
    ids = _ids(data['segments'])
    _require(set(ids) <= segments.keys(), 'Ticket contains an unknown flight.')
    seller = _token(data['seller'])
    quoted_party = tuple(sorted(_ids(data['party'])))
    scope = Scope(_token(data['id']), ids, quoted_party, market, 'public', segments[ids[0]][1]['date'])
    currency = _currency(data['currency'])
    fact = Fact(data['base_minor'], currency, data['kind'], data['locator'], data['observed_at'],
                scope, data.get('confidence','unknown'), data.get('valid_until'))
    terms = data['terms']
    _fields(terms, ('change','refund','bags','boarding','seats','restrictions'))
    for value in terms.values():
        _token(value)
    reasons = []
    if any(v.lower() in ('unknown', 'conflicting') for v in terms.values()):
        reasons.append('incomplete_terms')
    current_end, comparison_end = fact.deadlines()
    for flag in ('taxes_included', 'requires_login','invalidated'):
        _require(type(data.get(flag, False)) is bool, 'Invalid ticket flag.')
    if data.get('invalidated') or now >= comparison_end:
        reasons.append('stale')
    if now < fact.observed_at:
        reasons.append('future_observation')
    if fact.source_kind != 'airline' or fact.confidence != 'confirmed':
        reasons.append('not_confirmed_airline_evidence')
    if data.get('requires_login'):
        reasons.append('requires_login')
    if not data['taxes_included']:
        reasons.append('tax_or_mandatory_charge_missing')
    if quoted_party != party or _count(data['available']) < len(party):
        reasons.append('insufficient_party_inventory')
    if any(segments[i][1]['cabin'] not in ('business','first') or segments[i][1]['brand']=='unknown' for i in ids):
        reasons.append('cabin_or_brand_gap')
    if data['path'] is None:
        reasons.append('no_exact_booking_path')
    else:
        _token(data['path'])  # Opaque reference to the seller's specific offer, never a session URL.
    total = None if fact.value is None else _count(fact.value)
    if total is None:
        reasons.append('missing_party_total')
    # Each charge has a seller line identity scoped to this ticket. The same ID
    # on outbound and return tickets is not a duplicate across those tickets.
    required = {_token(k) for k in _list(data['required'])}
    seen, lines = {}, []
    for fee in _list(data['fees']):
        _fields(fee, ('id','kind','currency','amount_minor','quantity','included','applies_to','locator'))
        key = _token(fee['id'])
        _require(fee['kind'] in ('bag','seat','suite','other'), 'Unknown supplement type.')
        _require(type(fee['included']) is bool, 'Unknown inclusion must be resolved before pricing.')
        _require(set(_ids(fee['applies_to'])) <= set(ids) | set(quoted_party) | {scope.ticket}, 'Charge outside ticket scope.')
        _token(fee['locator'])
        quantity = _count(fee['quantity'], 1)
        price = fee['amount_minor']
        if price is not None:
            _count(price)
        unit = _currency(fee['currency'])
        if key in seen:
            if seen[key] != fee:
                reasons.append('conflicting_charge')
            continue
        seen[key] = fee
        if key not in required:
            continue
        if unit != currency:
            reasons.append('currency_mismatch')
        subtotal = 0 if fee['included'] else None if price is None else _count(price * quantity)
        lines.append(dict(fee, subtotal_minor=subtotal))
        if subtotal is None:
            reasons.append('unknown_supplement')
        elif total is not None:
            total = _count(total + subtotal)
    if required - seen.keys():
        reasons.append('missing_supplement')
    if 'displayed_minor' in data and _count(data['displayed_minor']) != total:
        reasons.append('seller_total_changed')
    return dict(ticket=scope.ticket, seller=seller, segments=ids, currency=currency,
                observed_at=fact.observed_at, age_seconds=now-fact.observed_at,
                current_until=current_end, compare_until=comparison_end, locator=fact.locator,
                source_kind=fact.source_kind, confidence=fact.confidence, terms=terms,
                base_minor=fact.value, booking_path=data['path'], lines=lines,
                total_minor=None if reasons else total, reasons=sorted(set(reasons)))


def evaluate(payload, *, now=None):
    """Price one explicitly paired journey. Timestamps are UTC epoch seconds."""
    now = int(time.time()) if now is None else _count(now)
    _fields(payload, ('party','market','directions','tickets'))
    party = tuple(sorted(_ids(payload['party'])))
    market = _token(payload['market'])
    segments = _direction_map(payload['directions'])
    tickets = [_ticket(t, party, market, segments, now) for t in _list(payload['tickets'])]
    _require(tickets and len({t['ticket'] for t in tickets}) == len(tickets), 'Expected distinct ticket partitions.')
    legs = [k for t in tickets for k in t['segments']]
    _require(len(legs) == len(segments) and set(legs) == segments.keys(), 'Tickets must cover each requested flight exactly once.')
    for direction in payload['directions']:
        if sum(any(segments[key][0] == direction for key in t['segments']) for t in tickets) != 1:
            raise QuoteError('Do not sum independent legs of a continuous direction.')
    for t in tickets:
        ordered = [s['id'] for d in ('outbound','return') for s in payload['directions'].get(d,[]) if s['id'] in t['segments']]
        _require(ordered == list(t['segments']), 'Ticket flight order differs from itinerary.')
    reasons = {r for t in tickets for r in t['reasons']}
    currencies = {t['currency'] for t in tickets}
    if len(currencies) != 1:
        reasons.add('mixed_currencies')
    state = 'current' if all(now < t['current_until'] for t in tickets) else 'as_observed'
    if reasons:
        state = 'stale' if 'stale' in reasons else 'lead'
    return dict(state=state, reasons=sorted(reasons), party_size=len(party), market=market,
                directions=payload['directions'], tickets=tickets,
                currency=next(iter(currencies)) if len(currencies)==1 else None,
                total_minor=None if reasons else _count(sum(t['total_minor'] for t in tickets)),
                review_verified=False, action='reprice' if reasons or state!='current' else 'compare')
