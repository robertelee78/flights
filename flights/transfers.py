"""Evaluate one continuous transfer from supplied, scoped evidence; never collect or rank."""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flights.intent import IntentError, resolve
from flights.quotes import Fact, QuoteError, Scope


class TransferError(ValueError):
    """Malformed sanitized transfer input; messages never echo supplied values."""


UTC = dt.timezone.utc
SOURCES = {
    'arrival_terminal': {'airport', 'operator', 'carrier'},
    'departure_terminal': {'airport', 'operator', 'carrier'},
    'terminal_equivalence': {'airport'},
    'operator_equivalence': {'operator', 'carrier'},
    'arrival_operator': {'operator', 'carrier', 'seller'},
    'departure_operator': {'operator', 'carrier', 'seller'},
    'protection': {'seller', 'operator', 'carrier'},
    'through_check': {'seller', 'operator', 'carrier'},
    'checked_bag_destination': {'seller', 'operator', 'carrier'},
    'mandatory_reclaim': {'airport', 'border'},
    'transit_eligible': {'border'},
    'carrier_valid': {'seller', 'operator', 'carrier'},
    'minimum_minutes': {'airport', 'operator', 'carrier'},
    'arrival_type': {'airport', 'border', 'operator', 'carrier'},
    'airside': {'airport', 'border'},
    'border_control': {'airport', 'border'},
    'security_screening': {'airport', 'border'},
    'ground_movement': {'airport'},
    'new_check_in': {'airport', 'operator', 'carrier', 'seller'},
    'self_transfer': {'seller', 'operator', 'carrier'},
}
BOOL_FIELDS = {'protection', 'through_check', 'mandatory_reclaim', 'transit_eligible',
               'carrier_valid', 'airside', 'border_control', 'security_screening',
               'new_check_in', 'self_transfer'}
UNITS = {k: 'boolean' for k in BOOL_FIELDS} | {
    'arrival_terminal': 'terminal', 'departure_terminal': 'terminal',
    'arrival_operator': 'carrier', 'departure_operator': 'carrier',
    'minimum_minutes': 'minutes', 'arrival_type': 'arrival_type',
    'checked_bag_destination': 'airport',
    'ground_movement': 'movement', 'terminal_equivalence': 'terminal_pairs',
    'operator_equivalence': 'carrier_pairs',
}


def _require(condition, message):
    if not condition:
        raise TransferError(message)


def _fields(value, required, optional=()):
    _require(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
             'Missing or unsupported transfer fields.')
    return value


def _code(value, pattern=r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}'):
    _require(isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII) is not None,
             'Use a short non-identifying code in the documented format.')
    return value


def _date(value):
    try:
        _require(isinstance(value, str) and dt.date.fromisoformat(value).isoformat() == value,
                 'Expected an ISO local flight date.')
    except (ValueError, TypeError):
        raise TransferError('Expected an ISO local flight date.') from None
    return value


def _instant(value, zone=None):
    try:
        _require(isinstance(value, str), 'Expected a dated offset and IANA zone.')
        at = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        _require(at.utcoffset() is not None, 'Expected a dated offset and IANA zone.')
        if zone is not None:
            _require(isinstance(zone, str), 'Expected a dated offset and IANA zone.')
            local = at.astimezone(ZoneInfo(zone))
            _require(local.replace(tzinfo=None) == at.replace(tzinfo=None)
                     and local.utcoffset() == at.utcoffset(),
                     'The dated offset does not match the airport IANA zone.')
        else:
            _require(at.utcoffset() == dt.timedelta(0), 'The evaluation clock must be explicit UTC.')
        return at.astimezone(UTC)
    except (ValueError, TypeError, ZoneInfoNotFoundError, OverflowError):
        raise TransferError('Expected a valid dated offset matching the IANA zone.') from None


def _event(value):
    _fields(value, {'segment', 'flight_revision', 'travel_date', 'airport', 'at', 'zone'}, {'marketing_carrier'})
    for field in ('segment', 'flight_revision'):
        _code(value[field])
    _code(value['airport'], r'[A-Z]{3}')
    _date(value['travel_date'])
    if 'marketing_carrier' in value:
        _code(value['marketing_carrier'], r'[A-Z0-9]{2,8}')
    at = _instant(value['at'], value['zone'])
    _date(value['at'][:10])
    return at


def _value(field, value, confidence):
    if value is None and confidence in {'unknown', 'conflicting'}:
        return
    if field in BOOL_FIELDS:
        _require(type(value) is bool, 'Expected a boolean transfer fact.')
    elif field == 'minimum_minutes':
        _require(type(value) is int and 0 <= value <= 1440, 'Expected whole connection minutes.')
    elif field in {'arrival_terminal', 'departure_terminal'}:
        _code(value, r'[A-Z0-9]{1,8}')
    elif field == 'checked_bag_destination':
        _code(value, r'[A-Z]{3}')
    elif field in {'arrival_operator', 'departure_operator'}:
        _code(value, r'[A-Z0-9]{2,8}')
    elif field == 'arrival_type':
        _require(value in ('domestic', 'shared_border', 'international'), 'Unsupported arrival classification.')
    elif field == 'ground_movement':
        _require(value in ('none', 'walk', 'airside_bus', 'landside'), 'Unsupported ground movement.')
    else:
        _require(isinstance(value, list) and len(value) <= 32, 'Expected bounded official equivalence pairs.')
        for pair in value:
            _require(isinstance(pair, list) and len(pair) == 2, 'Expected an equivalence pair.')
            for code in pair:
                _code(code, r'[A-Z0-9]{1,8}' if field == 'terminal_equivalence' else r'[A-Z0-9]{2,8}')


def _fact(field, value, transfer, trip, now):
    _fields(value, {'value', 'unit', 'source_kind', 'locator', 'observed_at', 'scope', 'confidence'},
            {'valid_until', 'reason'})
    raw = value['scope']
    _fields(raw, {'ticket', 'segments', 'party', 'market', 'access', 'travel_date', 'flight_revisions'})
    for name in ('segments', 'party'):
        _require(isinstance(raw[name], list) and raw[name]
                 and all(isinstance(v, str) for v in raw[name])
                 and len(raw[name]) == len(set(raw[name])), 'Expected distinct scoped references.')
        for ref in raw[name]:
            _code(ref)
    for name in ('ticket', 'market', 'access'):
        _code(raw[name])
    _date(raw['travel_date'])
    revisions = raw['flight_revisions']
    _require(isinstance(revisions, dict) and set(revisions) == set(raw['segments']),
             'Flight revisions must cover the fact segments exactly.')
    for revision in revisions.values():
        _code(revision)
    _require(value['unit'] == UNITS[field], 'Transfer fact has the wrong unit.')
    _code(value['source_kind'])
    _code(value['locator'], r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}')
    if 'reason' in value:
        _code(value['reason'])
    try:
        fact = Fact(value['value'], value['unit'], value['source_kind'], value['locator'],
                    value['observed_at'], Scope(raw['ticket'], tuple(sorted(raw['segments'])), tuple(sorted(raw['party'])),
                                                raw['market'], raw['access'], raw['travel_date']),
                    value['confidence'], value.get('valid_until'), value.get('reason'))
    except QuoteError:
        raise TransferError('Invalid typed transfer fact.') from None
    _require(fact.observed_at <= now, 'A fact observation cannot follow the evaluation clock.')
    _require(fact.valid_until is None or fact.valid_until >= fact.observed_at,
             'Fact validity cannot end before its observation.')
    _value(field, fact.value, fact.confidence)
    side = 'arrival' if field.startswith('arrival_') and field != 'arrival_type' else (
        'departure' if field.startswith('departure_') else None)
    events = [transfer[side]] if side else [transfer['arrival'], transfer['departure']]
    expected = {event['segment']: event['flight_revision'] for event in events}
    stale_revision = any(revisions.get(segment) != revision for segment, revision in expected.items())
    scoped = (set(raw['segments']) == set(expected) and not stale_revision
              and raw['ticket'] == transfer['ticket']
              and set(raw['party']) == {p['traveler_ref'] for p in trip.get('party', [])}
              and raw['market'] == trip.get('point_of_sale') and raw['access'] in {'public', 'sanitized'}
              and raw['travel_date'] == events[0]['travel_date'])
    gap = None
    if not scoped:
        gap = 'flight_revision_changed' if stale_revision else 'scope_mismatch'
    elif fact.valid_until is not None and now >= fact.valid_until:
        gap = 'expired'
    elif fact.source_kind not in SOURCES[field]:
        gap = 'source_not_authoritative'
    elif field in {'arrival_terminal', 'departure_terminal'} and fact.confidence == 'confirmed' and fact.reason not in {
            'dated_flight_detail', 'single_terminal_map'}:
        gap = 'terminal_confirmation_missing'
    elif field == 'protection' and fact.value is True and fact.reason != 'published_connection_one_ticket':
        gap = 'ticket_protection_unverified'
    elif field == 'through_check' and fact.value is True and fact.reason != 'applicable_through_check_rule':
        gap = 'through_check_rule_unverified'
    elif field == 'mandatory_reclaim' and fact.value is False and fact.reason not in {
            'official_direction_rule', 'preclearance_exemption'}:
        gap = 'reclaim_exemption_unverified'
    return fact, gap


def _equivalent(left, right, pairs):
    """Official equivalence is symmetric and transitive; terminal policy pairs are ordered."""
    if left == right:
        return True
    seen, pending = {left}, [left]
    while pending:
        current = pending.pop()
        for a, b in pairs:
            other = b if a == current else a if b == current else None
            if other == right:
                return True
            if other is not None and other not in seen:
                seen.add(other)
                pending.append(other)
    return False


def evaluate(payload):
    """Return one deterministic decision at an explicit UTC clock, without I/O or approval."""
    _fields(payload, {'intent', 'transfer', 'evidence', 'evaluated_at'}, {'context'})
    try:
        intent = resolve(payload['intent'])
    except IntentError as exc:
        raise TransferError(str(exc)) from None
    transfer = payload['transfer']
    _fields(transfer, {'id', 'direction', 'ticket', 'arrival', 'departure', 'date_pair', 'comparison_class'})
    for field in ('id', 'ticket', 'comparison_class'):
        _code(transfer[field])
    direction = transfer['direction']
    _require(direction in ('outbound', 'return') and direction in intent['effective_policy'],
             'The transfer direction must exist in the trip request.')
    dates = transfer['date_pair']
    _require(isinstance(dates, list) and len(dates) == (2 if intent['request'].get('trip_type') == 'round_trip' else 1),
             'Supply the scoped comparison date pair.')
    for date in dates:
        _date(date)
    _require(dates == sorted(dates), 'The comparison date pair must be chronological.')
    arrival = _event(transfer['arrival'])
    departure = _event(transfer['departure'])
    _require(transfer['arrival']['segment'] != transfer['departure']['segment'], 'A transfer needs two distinct flights.')
    now = _instant(payload['evaluated_at']).timestamp()
    evidence = payload['evidence']
    _require(isinstance(evidence, dict) and evidence.keys() <= SOURCES.keys(), 'Unsupported transfer evidence field.')
    scope = {'direction': direction, 'date_pair': dates, 'comparison_class': transfer['comparison_class']}
    context = payload.get('context')
    if context is not None:
        _fields(context, {'scope', 'primary_state', 'primary_coverage_complete'})
        _require(context['scope'] == scope, 'Fallback context must match direction, dates and comparison class.')
        _require(context['primary_state'] in ('confirmed', 'conditional', 'none')
                 and type(context['primary_coverage_complete']) is bool, 'Invalid primary coverage context.')
    airport = transfer['arrival']['airport']
    policy = intent['effective_policy']['airports'].get(airport, {}).get(direction, intent['effective_policy'][direction])
    failures, gaps, disclosures, references = [], [], [], []
    selection_invalidated = False
    values, negative, confirmed_fields = {}, {}, set()

    def add(rows, code, field):
        item = {'code': code, 'field': field}
        if item not in rows:
            rows.append(item)

    for field in sorted(evidence):
        facts = evidence[field] if isinstance(evidence[field], list) else [evidence[field]]
        _require(1 <= len(facts) <= 32, 'Supply a bounded nonempty fact history.')
        parsed = [_fact(field, raw, transfer, intent['request'], now) for raw in facts]
        # Newer equally authoritative observations supersede earlier ones. Other
        # sources/confidences retain their disagreements instead of being averaged.
        keys = [(fact.source_kind, fact.confidence, fact.scope,
                 tuple(sorted(raw['scope']['flight_revisions'].items())))
                for raw, (fact, problem) in zip(facts, parsed)]
        latest = {}
        for key, (fact, problem) in zip(keys, parsed):
            latest[key] = max(latest.get(key, fact.observed_at), fact.observed_at)
        active = []
        for raw, key, (fact, problem) in zip(facts, keys, parsed):
            superseded = fact.observed_at < latest[key]
            references.append({'field': field, 'value': fact.value, 'unit': fact.unit,
                               'locator': fact.locator, 'observed_at': fact.observed_at,
                               'valid_until': fact.valid_until, 'scope': raw['scope'],
                               'source_kind': fact.source_kind, 'confidence': fact.confidence,
                               'reason': fact.reason, 'issue': problem, 'superseded': superseded})
            if superseded:
                continue
            if problem:
                add(gaps, problem, field)
                selection_invalidated |= problem == 'flight_revision_changed'
            else:
                active.append(fact)
        confirmed = [f for f in active if f.confidence == 'confirmed']
        unique = {repr(f.value) for f in active if f.confidence in {'confirmed', 'inferred'}}
        conflict = len(unique) > 1 or any(f.confidence == 'conflicting' for f in active)
        # A confirmed veto cannot be washed away by an additional missing/conflicting fact.
        negative[field] = [f.value for f in confirmed]
        if conflict:
            add(gaps, 'conflicting_evidence', field)
        elif confirmed and not any(f.confidence == 'unknown' for f in active):
            values[field] = confirmed[0].value
            confirmed_fields.add(field)
        elif active:
            inferred_terminal = field in {'arrival_terminal', 'departure_terminal'} and all(
                f.confidence == 'inferred' and f.reason == 'unique_route_assignment' for f in active)
            if inferred_terminal:
                values[field] = active[0].value
                add(disclosures, 'terminal_inferred_pending_confirmation', field)
            add(gaps, 'inferred' if inferred_terminal else 'unverified', field)

    def need(field):
        if field not in values:
            add(gaps, 'missing_or_unverified', field)
        return values.get(field)

    def veto(field, bad, code):
        if any(v == bad for v in negative.get(field, [])):
            add(failures, code, field)
        need(field)

    seconds = (departure - arrival).total_seconds()
    if seconds <= 0:
        add(failures, 'nonpositive_layover', 'time')
    if seconds < policy['connection_min_minutes'] * 60 or seconds > policy['connection_max_minutes'] * 60:
        add(failures, 'outside_connection_window', 'time')
    minimums = negative.get('minimum_minutes', [])
    if minimums and seconds < max(minimums) * 60:
        add(failures, 'below_published_minimum', 'minimum_minutes')
    if transfer['arrival']['airport'] != transfer['departure']['airport']:
        add(failures, 'airport_change', 'airport')
    if policy['max_connections'] == 0:
        add(failures, 'connections_excluded', 'policy')
    for issue in intent['issues']:
        add(gaps, issue['code'], 'intent.' + issue['field'])
    for field, bad, code in (
            ('protection', False, 'unprotected_ticket'), ('self_transfer', True, 'self_transfer'),
            ('new_check_in', True, 'new_landside_check_in'), ('airside', False, 'airside_unavailable'),
            ('transit_eligible', False, 'transit_not_eligible')):
        veto(field, bad, code)
    if False in negative.get('carrier_valid', []):
        add(failures, 'carrier_invalidated', 'carrier_valid')
    for field in ('border_control', 'security_screening', 'ground_movement'):
        if need(field) not in (None, False, 'none'):
            add(disclosures, 'required_process', field)
    if 'landside' in negative.get('ground_movement', []):
        add(failures, 'landside_movement', 'ground_movement')
    bags = intent['request'].get('required_bags', {}).get('checked_per_traveler')
    if bags is None:
        add(gaps, 'checked_bag_requirement_missing', 'baggage')
    elif bags:
        veto('through_check', False, 'bags_not_through_checked')
        veto('mandatory_reclaim', True, 'mandatory_reclaim')
        final_airport = intent['request'].get('destination' if direction == 'outbound' else 'origin')
        need('checked_bag_destination')
        if final_airport and any(v != final_airport for v in negative.get('checked_bag_destination', [])):
            add(failures, 'bags_not_through_to_destination', 'checked_bag_destination')
    else:
        add(disclosures, 'carry_on_only_bag_test_removed', 'baggage')
        # Unused bag evidence cannot make an explicit carry-on-only trip conditional.
        gaps[:] = [g for g in gaps if g['field'] not in {'through_check', 'mandatory_reclaim', 'checked_bag_destination'}]
    arrival_type = need('arrival_type')
    terminals = [need('arrival_terminal'), need('departure_terminal')]
    equivalence = values.get('terminal_equivalence', [])
    if {'arrival_terminal', 'departure_terminal'} <= confirmed_fields:
        same = _equivalent(*terminals, equivalence)
        if ('arrival_type' in confirmed_fields and arrival_type in ('shared_border', 'international')
                and not policy['international_terminal_change'] and not same):
            add(failures, 'international_terminal_change', 'terminals')
        pairs = policy['allowed_terminal_pairs']
        if pairs and not any(_equivalent(terminals[0], a, equivalence) and _equivalent(terminals[1], b, equivalence)
                             for a, b in pairs):
            add(failures, 'terminal_pair_not_allowed', 'terminals')
    operators = [need('arrival_operator'), need('departure_operator')]
    if policy['same_operator']:
        if all(v is not None for v in operators) and not _equivalent(*operators, values.get('operator_equivalence', [])):
            add(failures, 'operating_carrier_mismatch', 'operators')
    tier = policy['fallback_tier']
    fallback = 'not_applicable'
    if tier == 'excluded':
        add(failures, 'airport_excluded', 'fallback_tier')
    elif tier == 'last_resort':
        fallback = ('held' if context and context['primary_state'] == 'confirmed' else
                    'released' if context and context['primary_state'] == 'none' and context['primary_coverage_complete'] else
                    'provisional')
        add(disclosures, 'fallback_' + fallback, 'fallback_tier')
    decision = 'rejected' if failures else 'conditional' if gaps else 'compliant'
    selection_invalidated |= bool(failures) or any(g['code'] in {'expired', 'conflicting_evidence'} for g in gaps)
    if selection_invalidated:
        add(disclosures, 'selection_requires_revalidation', 'flight_revision')
    return {'status': 'needs_input' if intent['issues'] else 'ok',
            'transfer_id': transfer['id'], 'decision': decision,
            'scope': scope, 'airport': airport, 'layover_seconds': seconds,
            'layover_minutes': seconds / 60, 'arrival_utc': arrival.isoformat(),
            'departure_utc': departure.isoformat(), 'effective_policy': policy,
            'policy_revision': intent['policy']['revision'],
            'policy_provenance': [p for p in intent['provenance'] if p['direction'] == direction and p['airport'] == (
                airport if airport in intent['effective_policy']['airports'] else None)],
            'reasons': sorted(failures, key=lambda r: (r['field'], r['code'])),
            'gaps': sorted(gaps, key=lambda r: (r['field'], r['code'])),
            'disclosures': sorted(disclosures, key=lambda r: (r['field'], r['code'])),
            'resolved_facts': {field: {'value': value, 'unit': UNITS[field],
                                      'confidence': 'confirmed' if field in confirmed_fields else 'inferred'}
                               for field, value in sorted(values.items())},
            'evidence': sorted(references, key=lambda r: (r['field'], r['observed_at'], r['source_kind'],
                                                         r['locator'], r['confidence'], r['issue'] or '',
                                                         repr(r['value']), repr(sorted(r['scope'].items())))),
            'fallback': fallback,
            'eligible_for_compliant_handoff': decision == 'compliant' and fallback not in {'held', 'provisional'},
            'selection_invalidated': selection_invalidated, 'recheck_required': True,
            'next': 'resolve_reasons' if failures else 'confirm_evidence' if gaps else
                    'close_primary_coverage' if fallback in {'held', 'provisional'} else 'recheck_on_selection',
            'authority': 'supplied_evidence_only'}
