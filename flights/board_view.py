"""Offline, read-only presentation of an immutable research snapshot.

Only explicitly projected comparison facts enter the document. In particular,
never serialize a snapshot, ticket, evidence record or passenger assignment.
"""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
import json
import re
import secrets


_ZERO_DECIMALS = frozenset('BIF CLP DJF GNF ISK JPY KMF KRW PYG RWF UGX UYI VND VUV XAF XOF XPF'.split())
_THREE_DECIMALS = frozenset('BHD IQD JOD KWD LYD OMR TND'.split())
_FOUR_DECIMALS = frozenset(('CLF', 'UYW'))
_STATES = {'eligible': 'Current', 'conditional': 'Conditional', 'rejected': 'Rejected',
           'expired': 'Expired', 'lead': 'Unpriced lead'}
_LABELS = {'comfort': 'Comfort pick', 'family_comfort': 'Family comfort pick',
           'lowest_total': 'Lowest total pick', 'fastest': 'Fastest pick',
           'class_lowest': 'Lowest in comparison class'}
_BOUNDARIES = {'protected': 'Protected', 'same_day_independent': 'Same-day independent',
               'overnight_protected': 'Protected overnight',
               'overnight_independent': 'Independent overnight',
               'legacy_overnight': 'Intentional overnight · protection not recorded'}
_ADDRESSES = re.compile(r"\b(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>\"']+", re.IGNORECASE)


def _e(value):
    if value is None:
        return 'Unknown'
    if type(value) not in (str, int, float, bool):
        return 'Unknown'
    return escape(_ADDRESSES.sub('[address omitted]', str(value)), quote=True)


def _exponent(currency):
    return 0 if currency in _ZERO_DECIMALS else 3 if currency in _THREE_DECIMALS else 4 if currency in _FOUR_DECIMALS else 2


def _money(amount, currency):
    if amount is None:
        return 'Not quoted'
    places = _exponent(currency)
    scale = 10 ** places
    whole, fraction = divmod(abs(amount), scale)
    number = ('-' if amount < 0 else '') + format(whole, ',')
    if places:
        number += '.' + str(fraction).zfill(places)
    return _e(currency) + ' ' + number


def _payment_basis(row):
    return row.get('payment_basis', 'cash' if row.get('total_minor') is not None else 'unknown')


def _cash_price(row):
    # An award co-payment is not the payable price of an all-cash itinerary.
    return row.get('total_minor') if _payment_basis(row) == 'cash' else None


def _boundaries(row):
    if 'boundaries' in row:
        return row['boundaries']
    directions = list(dict.fromkeys(leg.get('direction') for leg in row.get('segments', [])))
    return {direction or 'outbound': ['legacy_overnight' if night else 'protected'] * stops
            for direction, night, stops in zip(directions, row.get('overnight', []), row.get('stops', []))}


def _boundary_text(row):
    parts = []
    for direction, vector in _boundaries(row).items():
        independent = any(value in ('same_day_independent', 'overnight_independent') for value in vector)
        overnight = any(value in ('overnight_protected', 'overnight_independent') for value in vector)
        summary = 'Independent with an overnight · ' if independent and overnight else ''
        parts.append(str(direction).capitalize() + ': ' + summary +
                     (' → '.join(_BOUNDARIES.get(value, 'Unknown boundary') for value in vector)
                      if vector else 'Nonstop · no transfer boundary'))
    return ' / '.join(parts) or 'Boundary evidence not recorded'


def _comparison_key(row):
    # Never sort either vector: payment order and boundary order carry meaning.
    payments = [[item.get(key) for key in ('payment', 'currency', 'program')]
                for item in row.get('payments', [])]
    return json.dumps([sorted(_boundaries(row).items()), row.get('cabins', []), row.get('overnight', []),
                       row.get('ticket_shape'), _payment_basis(row), payments,
                       row.get('rest_currencies', []), row.get('currency', '')], separators=(',', ':'))


def _comparison_text(row):
    payments = ' → '.join(str(item.get('payment', 'unknown')) + ' ' +
                           str(item.get('currency') or '') + ' ' + str(item.get('program') or '')
                           for item in row.get('payments', []))
    return (_boundary_text(row) + ' · ' + ' / '.join(row.get('cabins', [])) +
            ' · ' + str(row.get('ticket_shape', 'unknown')) + ' · ' + _payment_basis(row).capitalize() +
            (' · ' + payments if payments else '') +
            (' · stay ' + ' / '.join(row['rest_currencies']) if row.get('rest_currencies') else ''))


def _native_prices(row):
    parts = []
    for kind, field in (('cash', 'cash_totals'), ('points', 'points_totals')):
        for item in row.get(field, []):
            def amount(value):
                return (_money(value, item['unit']) if kind == 'cash'
                        else format(value, ',') + ' ' + _e(item['unit']) + ' points')
            if item.get('complete') and item.get('total') is not None:
                parts.append(amount(item['total']))
            else:
                known = item.get('known_subtotal')
                parts.append(('Known subtotal ' + amount(known) + ' · ' if known is not None else '') +
                             'incomplete ' + kind + ' price')
    if parts:
        return '<br>'.join(parts)
    return _money(_cash_price(row), row.get('currency', ''))


def _currencies(row):
    return sorted({item['unit'] for item in row.get('cash_totals', []) if item.get('unit')} |
                  ({row['currency']} if row.get('currency') else set()))


def _timed(row):
    return bool(row.get('tickets') or row.get('payments') or row.get('cash_totals') or
                row.get('points_totals') or row.get('total_minor') is not None)


def _clock(value):
    if not value:
        return 'Not available'
    instant = datetime.fromtimestamp(value, timezone.utc).isoformat(timespec='seconds')
    return '<time datetime="' + instant + '">' + instant.replace('T', ' ').replace('+00:00', ' UTC') + '</time>'


def _duration(minutes):
    if minutes is None:
        return 'Unknown duration'
    hours, remainder = divmod(int(minutes), 60)
    return (str(hours) + 'h ' if hours else '') + str(remainder) + 'm'


def _list(values):
    return '<ul>' + ''.join('<li>' + _e(value) + '</li>' for value in values) + '</ul>' if values else '<p>None recorded.</p>'


def _facts(items):
    return '<dl class="facts">' + ''.join('<div><dt>' + _e(label) + '</dt><dd>' + value + '</dd></div>'
                                         for label, value in items) + '</dl>'


def _reasons(records):
    # Reason codes and their fact names are safe; evidence and locators are not.
    return _list([str(record.get('field', '')) + ': ' + str(record.get('code', ''))
                  for record in records])


def _seating(leg, currency):
    fit = leg.get('seating', {})
    proposals = fit.get('proposals', [])
    body = '<h5>Party seating · ' + _e(fit.get('state', leg.get('fit', 'conditional'))) + '</h5>'
    body += _list(fit.get('gaps', []) + fit.get('rejections', [])) if fit.get('gaps') or fit.get('rejections') else ''
    if not proposals:
        return body + '<p>No supported arrangement. Seat availability is not established.</p>'
    for index, proposal in enumerate(proposals):
        body += '<section class="arrangement"><h6>' + ('Proposed arrangement' if index == 0 else 'Alternative arrangement') + '</h6>'
        body += '<p>' + _e(proposal.get('pattern')) + ' · ' + _e(proposal.get('state')) + '</p>'
        # Assignment keys are passenger references. Only anonymous occupied seats
        # are projected; never emit those keys, proposal IDs, rights or fee lines.
        chosen = set(proposal.get('assignment', {}).values())
        rows = [row for row in leg.get('seat_rows', [])
                if any(chosen.intersection(block) for block in row.get('blocks', []))]
        if rows and chosen <= {seat for row in rows for block in row.get('blocks', []) for seat in block}:
            body += '<div class="seat-diagram" role="group" aria-label="Anonymous proposed seating arrangement">'
            for row in rows:
                body += '<div class="seat-row"><span class="row-label">Row ' + _e(row.get('number')) + '</span>'
                for block in row.get('blocks', []):
                    body += '<span class="seat-block">'
                    for seat in block:
                        occupied = seat in chosen
                        body += '<span class="seat' + (' occupied' if occupied else '') + '" aria-label="Seat ' + _e(seat)
                        body += (' · proposed occupant' if occupied else ' · not proposed') + '">' + _e(seat) + (' ●' if occupied else '') + '</span>'
                    body += '</span>'
                body += '</div>'
            body += '</div><p class="muted">● Proposed occupant · gaps between blocks are aisles. Not a reservation or live seat map.</p>'
        else:
            body += '<p>Diagram unavailable for this arrangement.</p>'
        pricing = proposal.get('pricing', {})
        body += '<p>Required seating supplement: ' + _money(pricing.get('total_minor'), currency) + '. '
        body += 'Selectable as observed.' if pricing.get('selectable') else 'Selectability not verified.'
        body += ' Included in the itinerary total only as reconciled by the quote.</p>'
        if proposal.get('drawbacks'):
            body += '<p>Arrangement cautions</p>' + _list(proposal['drawbacks'])
        body += '</section>'
    return body


def _leg(leg, currency):
    equipment = leg.get('equipment') or {}
    features = leg.get('features') or {}
    body = '<li class="leg"><h4>' + _e(leg.get('origin')) + ' → ' + _e(leg.get('destination')) + '</h4>'
    body += _facts([
        ('Segment ID', _e(leg.get('id'))), ('Direction', _e(leg.get('direction'))),
        ('Operating flight', _e(leg.get('operating'))),
        ('Marketed flights', ', '.join(_e(item) for item in leg.get('marketed', []))),
        ('Sold flight', _e(leg.get('flight'))), ('Flight date', _e(leg.get('date'))),
        ('Departure · local date and offset', _e(leg.get('departure'))),
        ('Arrival · local date and offset', _e(leg.get('arrival'))),
        ('Cabin / fare brand', _e(leg.get('cabin')) + ' / ' + _e(leg.get('brand'))),
        ('Aircraft', ' / '.join(_e(equipment.get(key)) for key in ('family', 'subtype'))),
        ('Configuration', _e(leg.get('configuration'))),
        ('Seat product', _e(features.get('seat_type'))),
        ('Direct aisle access', _e(features.get('direct_aisle_access'))),
        ('Privacy door', _e(features.get('privacy_door'))),
    ])
    if leg.get('seat_observed_at') is not None:
        body += _facts([('Seats observed', _clock(leg['seat_observed_at'])),
                        ('Seat comparison expires', _clock(leg.get('seats_compare_until')))])
    return body + _seating(leg, currency) + '</li>'


def _transfer(transfer):
    facts = transfer.get('resolved_facts', {})
    body = '<li class="transfer"><h4>Transfer at ' + _e(transfer.get('airport')) + ' · ' + _e(transfer.get('decision')) + '</h4>'
    entries = [('Connection time', _e(_duration(transfer.get('layover_minutes')))),
               ('Arrival UTC', _e(transfer.get('arrival_utc'))), ('Departure UTC', _e(transfer.get('departure_utc'))),
               ('Fallback status', _e(transfer.get('fallback')))]
    for key, label in (
        ('arrival_terminal', 'Arrival terminal'), ('departure_terminal', 'Departure terminal'),
        ('minimum_minutes', 'Minimum connection minutes'), ('protection', 'Protected connection'),
        ('through_check', 'Through-checked bags'), ('checked_bag_destination', 'Bag destination'),
        ('mandatory_reclaim', 'Mandatory reclaim'), ('airside', 'Airside'),
        ('border_control', 'Border control'), ('security_screening', 'Security screening'),
        ('ground_movement', 'Ground movement'), ('new_check_in', 'New check-in'), ('self_transfer', 'Self-transfer'),
        ('transit_eligible', 'Transit eligibility'),
    ):
        fact = facts.get(key, {})
        entries.append((label, _e(fact.get('value')) + ' · ' + _e(fact.get('confidence', 'unknown'))))
    body += _facts(entries)
    for key, label in (('reasons', 'Connection reasons'), ('gaps', 'Evidence gaps'), ('disclosures', 'Process disclosures')):
        if transfer.get(key):
            body += '<h5>' + label + '</h5>' + _reasons(transfer[key])
    return body + '</li>'


def _horizon(row, horizon, name):
    identity = row['id']
    body = '<section class="horizon"><h4>' + ('Current ranking' if name == 'current' else 'As-observed ranking') + '</h4>'
    for field, label in (('suppressed', 'Suppressed'), ('excluded', 'Excluded'), ('provisional_reasons', 'Provisional')):
        if identity in horizon.get(field, {}):
            body += '<p>' + label + ': ' + _e(horizon[field][identity]) + '</p>'
    if identity in horizon.get('no_anchor_baseline', []):
        body += '<p>No anchor baseline for date-shift savings.</p>'
    else:
        saving = horizon.get('savings', {}).get(identity)
        if saving is not None:
            body += '<p>Date-shift savings against the matching anchor: ' + _money(saving, row.get('currency', '')) + '</p>'
    return body + '</section>'


def _status(row, now):
    state = row['state']
    if state not in ('eligible', 'conditional') or not _timed(row):
        return state, _STATES[state]
    if not all(row.get(key) for key in ('observed_at', 'current_until', 'compare_until')):
        return 'conditional', 'Price clocks unavailable'
    if now < row['observed_at'] or now >= min(row['compare_until'], row['observed_at'] + 86400):
        return 'expired', 'Expired'
    if now >= min(row['current_until'], row['observed_at'] + 900):
        return 'observed', 'Conditional · as observed only' if state == 'conditional' else 'As observed only'
    return ('conditional', 'Conditional') if state == 'conditional' else ('current', 'Current')


def _offer(row, snapshot, labels, comparison_class):
    currency = row.get('currency', '')
    dates = row.get('dates', [])
    state, status = _status(row, snapshot['as_of'])
    attrs = {'offer-id': row['id'], 'date': dates[0] if dates else '',
             'return-date': dates[1] if len(dates) > 1 else '', 'currency': currency,
             'currencies': '|'.join(_currencies(row)), 'comparison-class': comparison_class,
             'payment': _payment_basis(row), 'timed': int(_timed(row)),
             'price': '' if _cash_price(row) is None else _cash_price(row),
             'exponent': _exponent(currency), 'state': row['state'], 'status': state,
             'observed': row['observed_at'], 'current-until': min(row['current_until'], row['observed_at'] + 900),
             'compare-until': min(row['compare_until'], row['observed_at'] + 86400)}
    body = '<article class="offer" ' + ' '.join('data-' + key + '="' + _e(value) + '"' for key, value in attrs.items()) + '>'
    routes = {}
    for leg in row.get('segments', []):
        airports = routes.setdefault(leg.get('direction'), [])
        if not airports or airports[-1] != leg.get('origin'):
            airports.append(leg.get('origin'))
        airports.append(leg.get('destination'))
    title = ' / '.join(' → '.join(_e(code) for code in stops) for stops in routes.values())
    body += '<header class="offer-header"><div><h2>' + title + '</h2>'
    body += '<p class="eyebrow">Original offer ID · revision ' + _e(row['revision']) + '</p>'
    body += '<h3 class="offer-id">' + _e(row['id']) + '</h3></div><div class="price"><strong class="offer-total">'
    body += _native_prices(row) + '</strong><span>'
    body += ('Whole-party itinerary total · native currency' if _payment_basis(row) == 'cash' and _cash_price(row) is not None
             else 'Whole-party native components · no combined cash-equivalent price')
    body += '</span></div></header>'
    if _payment_basis(row) in ('award', 'mixed'):
        body += '<p class="muted">Cash includes award taxes and co-payments, not a comparable full cash fare. Program points remain separate; no point valuation or cross-program sum. Research only; transfers and redemptions are traveler-operated.</p>'
    body += '<p class="badges"><span class="badge offer-status">' + status + '</span>'
    for horizon, picks in labels.items():
        for label in picks.get(row['id'], []):
            if label in _LABELS:
                body += '<span class="badge ' + ('current-pick' if horizon == 'current' else 'observed-pick') + '">'
                body += ('Current · ' if horizon == 'current' else 'As observed · ') + _LABELS[label] + '</span>'
    body += '</p>'
    body += _facts([('Travel dates', ' / '.join(_e(day) for day in dates)),
                    ('Journey duration', _e(_duration(row.get('elapsed_minutes')))),
                    ('Stops by direction', ' / '.join(_e(stop) for stop in row.get('stops', []))),
                    ('Destination nights', _e(row.get('nights'))),
                    ('Long-haul cabin by direction', ' / '.join(_e(cabin) for cabin in row.get('cabins', []))),
                    ('Ticket shape', _e(row.get('ticket_shape'))), ('Seat fit', _e(row.get('fit'))),
                    ('Ordered transfer boundaries', _e(_boundary_text(row))),
                    ('Payment basis', _e(_payment_basis(row)))])
    if row.get('design_id') or row.get('plan_id'):
        body += _facts([('Original design ID', _e(row.get('design_id'))),
                        ('Original plan ID', _e(row.get('plan_id')))])
    if any(key in row for key in ('family', 'adult_access', 'comfort_reasons', 'seat_summary')):
        moves = sum(row['stops']) if row.get('stops') and all(type(value) is int for value in row['stops']) else None
        body += '<section class="comfort-summary"><h4>' + ('Family comfort' if row.get('family') else 'Comfort tradeoffs') + '</h4>'
        body += _facts([('Adult access / supervision', _e(row.get('adult_access', 'unknown'))),
                        ('Family moves / connections', _e(moves)),
                        ('Bag-handling steps', _e(row.get('bag_steps'))),
                        ('Connection margin above known minimum', _e(_duration(row.get('buffer_minutes'))) +
                         '<br><span class="muted">Not a verified allowance after every required step.</span>'),
                        ('Useful rest', _e(_duration(row.get('rest_minutes')))),
                        ('Disruption recovery', _e(row.get('recovery', 'unknown')))])
        body += '<h5>Seat proximity and fit</h5>' + _list(row.get('seat_summary', []))
        body += '<h5>Why this choice remains</h5>' + _list(row.get('comfort_reasons', [])) + '</section>'
    body += '<details class="offer-details"><summary>Route, transfers, seating and reasons</summary>'
    body += '<h4>Evidence clocks</h4>' + _facts([
        ('Observed UTC', _clock(row['observed_at'])),
        ('Age at snapshot', _e(_duration((snapshot['as_of'] - row['observed_at']) // 60)) if row['observed_at'] else 'Unknown'),
        ('Current price expires', _clock(attrs['current-until'])),
        ('As-observed comparison expires', _clock(attrs['compare-until'])),
        ('Research state', _e(row['state'])),
    ])
    body += '<p class="muted">Neither clock holds a fare. Always reprice before handoff. Multiple tickets expire independently and have no atomic purchase guarantee.</p>'
    if row.get('payments'):
        body += '<h4>Ordered ticket payment basis</h4><ol class="ticket-payments">'
        for payment in row['payments']:
            body += '<li>' + _e(payment.get('payment', 'unknown'))
            if payment.get('currency'):
                body += ' · cash ' + _e(payment['currency'])
            if payment.get('program'):
                body += ' · program ' + _e(payment['program'])
            body += '</li>'
        body += '</ol>'
    if row.get('tickets'):
        body += '<h4>Ticket prices and clocks</h4>'
        for index, ticket in enumerate(row['tickets'], 1):
            body += '<h5>Ticket ' + str(index) + '</h5>' + _facts([
                ('Native ticket cash component' if _payment_basis(row) in ('award', 'mixed') else 'Native ticket total',
                 _money(ticket.get('total_minor'), ticket.get('currency', currency))),
                ('Program points', (format(ticket['points'], ',') + ' ' + _e(ticket.get('program')))
                 if ticket.get('points') is not None else 'Not recorded'),
                ('Observed UTC', _clock(ticket.get('observed_at'))),
                ('Current price expires', _clock(ticket.get('current_until'))),
                ('As-observed comparison expires', _clock(ticket.get('compare_until'))),
            ])
    body += '<h4>Research reasons</h4>' + _list(row.get('reasons', []))
    body += '<div class="horizons">' + ''.join(_horizon(row, horizon, name) for name, horizon in snapshot['ordering'].items()) + '</div>'
    body += '<h4>Flight and transfer timeline</h4><ol class="timeline">'
    transfers = row.get('transfers', [])
    emitted = set()
    for leg in row.get('segments', []):
        body += _leg(leg, currency)
        for index, transfer in enumerate(transfers):
            if transfer.get('segments', [None])[0] == leg.get('id'):
                body += _transfer(transfer)
                emitted.add(index)
    body += ''.join(_transfer(transfer) for index, transfer in enumerate(transfers) if index not in emitted)
    return body + '</ol></details></article>'


_STYLE = """
.offer[data-status=observed] .price{opacity:.72}.offer[data-status=expired] .price{opacity:.45}.comfort-summary{border-left:4px solid var(--accent);padding:12px 16px;background:#f1f7f5;margin-top:16px}.price{max-width:480px}
:root{color-scheme:light;--ink:#172a35;--muted:#465c67;--line:#c7d6db;--paper:#fff;--accent:#075e59}
*{box-sizing:border-box}body{margin:0;background:#edf3f4;color:var(--ink);font:16px/1.55 system-ui,-apple-system,sans-serif}
main{max-width:1180px;margin:auto;padding:32px 24px 64px}h1,h2,h3,h4,h5,h6,p{margin:0 0 12px}h1{font-size:clamp(30px,4vw,46px);line-height:1.15}h2{font-size:24px}h3{font-size:17px;overflow-wrap:anywhere}h4{font-size:17px}h5,h6{font-size:15px;margin-top:16px}.eyebrow{font-size:12px;letter-spacing:.09em;text-transform:uppercase;color:var(--muted);font-weight:700}.muted{color:var(--muted);font-size:14px}.intro{max-width:820px}.notice{border-left:4px solid var(--accent);padding:12px 16px;background:#e1eeec;margin:20px 0}.notice.expired{background:#fff0db;border-color:#8b5100}.toolbar,.offer,.coverage{background:var(--paper);border:1px solid var(--line);border-radius:14px;padding:22px;margin:20px 0}.controls{display:flex;align-items:end;gap:16px;flex-wrap:wrap}label{display:flex;flex-direction:column;gap:6px;font-size:14px;font-weight:650}input,select{font:inherit;color:var(--ink);background:white;border:1px solid #718992;border-radius:7px;padding:9px;max-width:240px;min-height:44px}button{font:inherit;padding:10px 16px;border:1px solid var(--accent);border-radius:7px;background:var(--accent);color:white;min-height:44px;cursor:pointer}:focus-visible{outline:3px solid #b85500;outline-offset:3px}.counts{margin:16px 0 0;font-weight:600}.offer-header{display:flex;justify-content:space-between;align-items:start;gap:24px}.price{text-align:right;min-width:220px}.price strong{display:block;font-size:26px;letter-spacing:-.02em}.price span{display:block;font-size:12px;color:var(--muted)}.badges{display:flex;gap:8px;flex-wrap:wrap}.badge{border:1px solid #aacac5;border-radius:30px;padding:4px 11px;background:#e8f4f1;font-size:12px;font-weight:650}.observed-pick{background:#eef2f9;border-color:#c5cede}.offer[data-status=expired] .offer-status,.stale-pick{background:#fff0db;border-color:#c9ab7c}.offer[data-status=rejected] .offer-status{background:#fae9e6;border-color:#d5aca4}.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:14px 22px;margin:18px 0}.facts div{min-width:0}dt{font-size:12px;color:var(--muted)}dd{margin:2px 0 0;overflow-wrap:anywhere}details{border-top:1px solid var(--line);padding-top:16px;margin-top:18px}summary{cursor:pointer;font-weight:650;color:var(--accent);min-height:32px}.timeline{padding-left:26px}.timeline>li{padding:18px 0 20px 12px;border-bottom:1px solid var(--line)}.transfer{background:#f4f7f9}.horizons{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:20px}.horizon{background:#f5f8f8;padding:14px}.arrangement{margin:12px 0;padding:14px;border:1px solid var(--line);border-radius:9px}.seat-diagram{overflow:auto;padding:12px 0}.seat-row{display:flex;align-items:center;gap:22px;margin:8px 0;width:max-content}.row-label{width:64px;color:var(--muted);font-size:13px}.seat-block{display:flex;gap:5px}.seat{display:inline-block;min-width:47px;padding:9px 6px;border:1px solid #9fb1b9;border-radius:6px;text-align:center;font-size:13px}.seat.occupied{background:#0c625d;color:white;border-color:#0c625d}ul{padding-left:22px}li{overflow-wrap:anywhere}.empty{padding:28px;text-align:center}noscript p{background:#fff0db;padding:16px}[hidden]{display:none!important}
@media(max-width:650px){main{padding:24px 14px}.offer,.toolbar,.coverage{padding:16px}.offer-header{display:block}.price{text-align:left;margin:14px 0}.controls>label{width:100%}input,select{max-width:none;width:100%}}
@media print{body{background:white}.toolbar,button{display:none}.offer{break-inside:avoid}main{max-width:none;padding:0}}
"""

_SCRIPT = r"""
'use strict';
(() => {
  const board = document.getElementById('board');
  const list = document.getElementById('offer-list');
  const offers = Array.from(list.querySelectorAll('.offer'));
  const positions = new Map(offers.map((row, index) => [row, index]));
  const date = document.getElementById('filter-date');
  const currency = document.getElementById('filter-currency');
  const price = document.getElementById('filter-price');
  const status = document.getElementById('filter-status');
  const comparisonClass = document.getElementById('filter-class');
  const payment = document.getElementById('filter-payment');
  const sort = document.getElementById('sort-by');
  const digits = value => /^(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value);
  function withinPrice(row) {
    const limit = price.value.trim();
    if (!limit) return true;
    if (!digits(limit) || !row.dataset.price) return false;
    const [whole, fraction = ''] = limit.split('.');
    const places = Number(row.dataset.exponent);
    const amount = BigInt(whole + (fraction + '0'.repeat(places)).slice(0, places));
    return BigInt(row.dataset.price) <= amount;
  }
  function compare(a, b) {
    const left = a.dataset, right = b.dataset;
    let result = 0;
    if (sort.value === 'date') result = left.date.localeCompare(right.date);
    if (sort.value === 'status') result = left.status.localeCompare(right.status);
    if (sort.value === 'price' || sort.value === 'price-desc') {
      if (!left.price || !right.price) result = !left.price ? (!right.price ? 0 : 1) : -1;
      else {
        result = left.currency.localeCompare(right.currency);
        if (!result) {
          const x = BigInt(left.price), y = BigInt(right.price);
          result = x < y ? -1 : x > y ? 1 : 0;
          if (sort.value === 'price-desc') result *= -1;
        }
      }
    }
    return result || positions.get(a) - positions.get(b);
  }
  let timer;
  function update() {
    clearTimeout(timer);
    const now = Math.floor(Date.now() / 1000);
    let nextRefresh = now + 60;
    for (const boundary of [Number(board.dataset.asOf), Number(board.dataset.expires)]) {
      if (boundary > now) nextRefresh = Math.min(nextRefresh, boundary);
    }
    const validSnapshot = now >= Number(board.dataset.asOf) && now < Number(board.dataset.expires);
    const snapshotStatus = document.getElementById('snapshot-status');
    snapshotStatus.classList.toggle('expired', !validSnapshot);
    snapshotStatus.textContent = validSnapshot ? 'Read-only comparison · snapshot current. Prices still require rechecking.' : 'Snapshot expired or clock changed · refresh through chat. Historical facts remain visible; no current recommendation.';
    let visible = 0;
    for (const row of offers) {
      const data = row.dataset;
      let current = data.state;
      const clockUnknown = !Number(data.observed) || !Number(data.currentUntil) || !Number(data.compareUntil);
      if ((current === 'eligible' || current === 'conditional') && data.timed === '1') {
        current = clockUnknown ? 'conditional' : now < Number(data.observed) || now >= Number(data.compareUntil) ? 'expired' : now >= Number(data.currentUntil) ? 'observed' : data.state === 'conditional' ? 'conditional' : 'current';
      }
      for (const boundary of [Number(data.observed), Number(data.currentUntil), Number(data.compareUntil)]) {
        if (boundary > now) nextRefresh = Math.min(nextRefresh, boundary);
      }
      data.status = current;
      const names = {current:'Current', observed:'As observed only', expired:'Expired', conditional:'Conditional', rejected:'Rejected', lead:'Unpriced lead', eligible:'Unpriced'};
      const display = clockUnknown && data.timed === '1' && current === 'conditional' ? 'Price clocks unavailable'
        : current === 'observed' && data.state === 'conditional' ? 'Conditional · as observed only' : names[current];
      row.querySelector('.offer-status').textContent = display + (!validSnapshot && current === 'current' ? ' at snapshot · refresh required' : '');
      for (const badge of row.querySelectorAll('.current-pick')) {
        const stale = !validSnapshot || current !== 'current';
        badge.classList.toggle('stale-pick', stale);
        if (!badge.dataset.originalLabel) badge.dataset.originalLabel = badge.textContent;
        badge.textContent = stale ? 'Historical · ' + badge.dataset.originalLabel.replace(/^Current · /, '') : badge.dataset.originalLabel;
      }
      for (const badge of row.querySelectorAll('.observed-pick')) {
        const stale = now < Number(data.observed) || now >= Number(data.compareUntil);
        badge.classList.toggle('stale-pick', stale);
        if (!badge.dataset.originalLabel) badge.dataset.originalLabel = badge.textContent;
        badge.textContent = stale ? 'Expired · ' + badge.dataset.originalLabel : badge.dataset.originalLabel;
      }
      const matches = (!date.value || data.date === date.value || data.returnDate === date.value)
        && (!currency.value || data.currencies.split('|').includes(currency.value))
        && (!comparisonClass.value || data.comparisonClass === comparisonClass.value)
        && (!payment.value || data.payment === payment.value)
        && (!status.value || data.status === status.value) && withinPrice(row);
      row.hidden = !matches;
      if (matches) visible++;
    }
    const ordered = sort.value === 'snapshot' ? offers : offers.slice().sort(compare);
    let next = list.firstElementChild;
    for (const row of ordered) {
      if (row === next) next = next.nextElementSibling;
      else list.insertBefore(row, next);
    }
    document.getElementById('visible-count').textContent = String(visible);
    document.getElementById('hidden-count').textContent = String(offers.length - visible);
    document.getElementById('no-results').hidden = visible !== 0;
    document.getElementById('price-help').textContent = 'Price sort and limit use complete all-cash party totals only, grouped by native currency; no global minimum or conversion. Award, mixed-payment, incomplete and multi-currency rows have no comparable scalar price and are hidden by a limit.';
    price.setCustomValidity(price.value && !digits(price.value.trim()) ? 'Enter a non-negative amount using a decimal point.' : '');
    timer = setTimeout(update, (nextRefresh - now) * 1000);
  }
  for (const control of [date, currency, price, status, comparisonClass, payment, sort]) control.addEventListener('input', update);
  document.getElementById('reset-filters').addEventListener('click', () => {
    for (const control of [date, currency, price, status, comparisonClass, payment]) control.value = '';
    sort.value = 'snapshot'; update();
  });
  document.addEventListener('visibilitychange', update);
  update();
})();
"""


def render(snapshot):
    """Return one self-contained document from a full loaded research snapshot.

    Stable UI IDs: board, offer-list, filter-date, filter-currency, filter-price,
    filter-status, filter-class, filter-payment, sort-by, visible-count,
    hidden-count and snapshot-status.
    Each .offer retains its visible original ID in data-offer-id when reordered.
    This function neither loads data nor grants selection or checkout authority.
    """
    nonce = secrets.token_urlsafe(24)
    policy = "default-src 'none'; script-src 'nonce-" + nonce + "'; style-src 'nonce-" + nonce + "'; connect-src 'none'; img-src 'none'; font-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"
    rows = snapshot['rows']
    classes = {}
    for row in rows:
        key = _comparison_key(row)
        if key not in classes:
            classes[key] = ('class-' + str(len(classes) + 1), _comparison_text(row))
    coverage = snapshot['coverage']
    labels = {name: {pick['id']: pick['labels'] for pick in horizon.get('picks', [])}
              for name, horizon in snapshot['ordering'].items()}
    body = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    body += '<meta http-equiv="Content-Security-Policy" content="' + _e(policy) + '"><meta name="referrer" content="no-referrer">'
    body += '<title>Flight comparison · read only</title><style nonce="' + nonce + '">' + _STYLE + '</style></head><body>'
    body += '<main id="board" data-as-of="' + _e(snapshot['as_of']) + '" data-expires="' + _e(snapshot['expires_at']) + '">'
    body += '<header class="intro"><p class="eyebrow">Flights / Private comparison</p><h1>Compare itineraries</h1>'
    body += '<p>Same research, original offer IDs and whole-party totals as chat. Filters change the view, never the offer. This page cannot select, reserve or purchase.</p></header>'
    body += '<p id="snapshot-status" class="notice" role="status">Read-only comparison · valid only within the snapshot clock. Refresh through chat when expired.</p>'
    body += '<noscript><p>Sorting, filters and automatic expiry labels require local JavaScript. This static view is historical only; use the explicit deadlines below and refresh through chat.</p></noscript>'
    body += '<details class="coverage"><summary id="coverage-heading">Snapshot & coverage · '
    body += _e(coverage.get('closed', 0)) + ' / ' + _e(coverage.get('total', 0)) + ' branches closed · '
    body += _e(coverage.get('statement', 'Partial within supplied scope')) + '</summary>'
    body += _facts([('Snapshot ID', _e(snapshot['id'])), ('Snapshot revision', _e(snapshot['revision'])),
                    ('As of UTC', _clock(snapshot['as_of'])), ('Snapshot expires UTC', _clock(snapshot['expires_at'])),
                    ('Coverage', _e(coverage.get('statement', 'Partial within supplied scope'))),
                    ('Closed / total search branches', _e(coverage.get('closed', 0)) + ' / ' + _e(coverage.get('total', 0))),
                    ('Missing branches', _e(coverage.get('missing', 0))),
                    ('Unresolved / conditional', _e(coverage.get('unresolved', 0)) + ' / ' + _e(coverage.get('conditional', 0)))])
    body += '<p>Ranking suppression is not a filter: all original offers remain below.</p>'
    for name, horizon in snapshot['ordering'].items():
        body += '<p>' + ('Current' if name == 'current' else 'As observed') + ' suppressed: ' + _e(horizon.get('suppressed_count', 0))
        for currency, totals in sorted(horizon.get('suppressed_best_totals', {}).items()):
            body += ' · best suppressed total: ' + ' / '.join(_money(total['total_minor'], currency) for total in totals)
        body += '</p>'
        if horizon.get('lowest_total_scope'):
            body += '<p>Lowest-total scope: ' + _e(horizon['lowest_total_scope']) + '</p>'
    if coverage.get('known_holes'):
        body += '<h3>Known coverage gaps</h3>' + _list(coverage['known_holes'])
    body += '</details><section class="toolbar" aria-labelledby="filters-heading"><h2 id="filters-heading">Filter and sort</h2><div class="controls">'
    body += '<label for="filter-date">Travel date<select id="filter-date"><option value="">All travel dates</option>'
    body += ''.join('<option value="' + _e(day) + '">' + _e(day) + '</option>' for day in sorted({day for row in rows for day in row.get('dates', [])})) + '</select></label>'
    body += '<label for="filter-currency">Native currency<select id="filter-currency"><option value="">All currencies</option>'
    body += ''.join('<option value="' + _e(currency) + '">' + _e(currency) + '</option>' for currency in sorted({unit for row in rows for unit in _currencies(row)})) + '</select></label>'
    body += '<label for="filter-class">Comparison class<select id="filter-class"><option value="">All comparison classes</option>'
    body += ''.join('<option value="' + identity + '">' + _e(text) + '</option>' for identity, text in classes.values()) + '</select></label>'
    body += '<label for="filter-payment">Payment type<select id="filter-payment"><option value="">All payment types</option>'
    body += ''.join('<option value="' + basis + '">' + basis.capitalize() + '</option>' for basis in ('cash', 'award', 'mixed', 'unknown')) + '</select></label>'
    body += '<label for="filter-price">Maximum party total<input id="filter-price" type="text" inputmode="decimal" autocomplete="off" aria-describedby="price-help" placeholder="No limit"></label>'
    body += '<label for="filter-status">Status<select id="filter-status"><option value="">All statuses</option>'
    body += ''.join('<option value="' + key + '">' + value + '</option>' for key, value in (('current', 'Current'), ('observed', 'As observed only'), ('conditional', 'Conditional'), ('rejected', 'Rejected'), ('expired', 'Expired'), ('lead', 'Unpriced lead'))) + '</select></label>'
    body += '<label for="sort-by">Sort offers<select id="sort-by">' + ''.join('<option value="' + key + '">' + value + '</option>' for key, value in (('snapshot', 'Snapshot order'), ('date', 'Travel date'), ('price', 'Price · low to high, by currency'), ('price-desc', 'Price · high to low, by currency'), ('status', 'Status'))) + '</select></label>'
    body += '<button id="reset-filters" type="button">Reset view</button></div><p id="price-help" class="muted">Native whole-party amount. Unpriced rows are hidden when a limit is set.</p>'
    body += '<p class="counts" role="status" aria-live="polite"><span id="visible-count">' + str(len(rows)) + '</span> shown · <span id="hidden-count">0</span> hidden by filters · ' + str(len(rows)) + ' total offers</p></section>'
    body += '<section id="offer-list" aria-label="Flight comparison offers">' + ''.join(_offer(row, snapshot, labels, classes[_comparison_key(row)][0]) for row in rows) + '</section>'
    body += '<p id="no-results" class="empty"' + (' hidden' if rows else '') + '>No offers match this view. Reset filters to reveal all available research.</p>'
    return body + '<footer class="muted">Private read-only comparison. No live connections, checkout links or traveler identities are included. Continue in chat using the original offer ID and revision.</footer></main><script nonce="' + nonce + '">' + _SCRIPT + '</script></body></html>'
