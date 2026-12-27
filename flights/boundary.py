"""Evaluate supplied same-day independent-ticket evidence without live reads or protection."""
from __future__ import annotations

import datetime as dt

from flights import transfers
from flights.intent import IntentError, resolve
from flights.quotes import Fact, QuoteError, Scope


class BoundaryError(ValueError):
    """Malformed sanitized boundary input; messages never echo supplied values."""


# Continuous-ticket policy stays in transfers; only its evidence/event primitives
# are shared here. Independent purchases never acquire that operation's protection.
COMMON = {
    'arrival_terminal', 'departure_terminal', 'arrival_operator', 'departure_operator',
    'arrival_type', 'terminal_equivalence', 'operator_equivalence', 'minimum_minutes',
    'mandatory_reclaim', 'through_check', 'airside', 'transit_eligible',
    'border_control', 'security_screening', 'ground_movement', 'new_check_in', 'carrier_valid',
}
STEPS = ('deplane', 'border', 'reclaim', 'movement', 'check_in', 'recheck', 'security', 'gate')
MINUTES = {step + '_minutes' for step in STEPS} | {
    'check_in_cutoff_minutes', 'bag_drop_cutoff_minutes', 'boarding_cutoff_minutes',
}
SOURCES = {field: transfers.SOURCES[field] for field in COMMON}
SOURCES.update({field: {'airport', 'operator', 'carrier'} for field in MINUTES})
SOURCES.update({field: {'operator', 'carrier'} for field in MINUTES if 'cutoff' in field})
SOURCES.update(entry_eligible={'border'}, bag_disposition={'seller', 'operator', 'carrier'})
UNITS = {field: transfers.UNITS[field] for field in COMMON}
UNITS.update({field: 'minutes' for field in MINUTES})
UNITS.update(entry_eligible='boolean', bag_disposition='bag_disposition')


def _require(condition, message):
    if not condition:
        raise BoundaryError(message)


def _fact(field, raw, boundary, trip, now):
    transfers._fields(raw, {'value', 'unit', 'source_kind', 'locator', 'observed_at', 'scope', 'confidence'},
                      {'valid_until', 'reason'})
    scope = raw['scope']
    transfers._fields(scope, {'boundary', 'direction', 'tickets', 'segments', 'party', 'market',
                              'access', 'travel_date', 'flight_revisions'})
    for name in ('boundary', 'market', 'access'):
        transfers._code(scope[name])
    _require(scope['direction'] in ('outbound', 'return'), 'Use a scoped boundary direction.')
    for name in ('tickets', 'segments', 'party'):
        values = scope[name]
        _require(isinstance(values, list) and 1 <= len(values) <= 32
                 and all(isinstance(value, str) for value in values)
                 and len(values) == len(set(values)), 'Supply distinct bounded scope references.')
        for value in values:
            transfers._code(value)
    transfers._date(scope['travel_date'])
    revisions = scope['flight_revisions']
    _require(isinstance(revisions, dict) and set(revisions) == set(scope['segments']),
             'Flight revisions must cover exactly the fact segments.')
    for revision in revisions.values():
        transfers._code(revision)
    _require(raw['unit'] == UNITS[field], 'Boundary fact has the wrong unit.')
    if 'reason' in raw:
        transfers._code(raw['reason'])
    try:
        fact = Fact(raw['value'], raw['unit'], raw['source_kind'], raw['locator'], raw['observed_at'],
                    Scope(scope['boundary'], tuple(sorted(scope['segments'])), tuple(sorted(scope['party'])),
                          scope['market'], scope['access'], scope['travel_date']),
                    raw['confidence'], raw.get('valid_until'), raw.get('reason'))
    except QuoteError:
        raise BoundaryError('Invalid typed boundary fact.') from None
    _require(fact.observed_at <= now, 'A fact observation cannot follow the evaluation clock.')
    _require(fact.valid_until is None or fact.valid_until >= fact.observed_at,
             'Fact validity cannot precede observation.')
    if not (fact.value is None and fact.confidence in {'unknown', 'conflicting'}):
        if field in COMMON:
            transfers._value(field, fact.value, fact.confidence)
        elif field in MINUTES:
            _require(type(fact.value) is int and 0 <= fact.value <= 1440, 'Supply whole conservative minutes.')
        elif field == 'entry_eligible':
            _require(type(fact.value) is bool, 'Expected a boolean entry fact.')
        else:
            _require(isinstance(fact.value, str) and fact.value in {
                'through_checked', 'reclaim_recheck', 'no_checked_bags'}, 'Unsupported bag disposition.')
    side = field.split('_', 1)[0] if field in {
        'arrival_terminal', 'departure_terminal', 'arrival_operator', 'departure_operator'} else None
    sides = [side] if side else ['arrival', 'departure']
    events = [boundary[name] for name in sides]
    expected = {event['segment']: event['flight_revision'] for event in events}
    expected_tickets = {boundary[name + '_ticket'] for name in sides}
    changed = any(revisions.get(segment) != revision for segment, revision in expected.items())
    issue = None
    if changed:
        issue = 'flight_revision_changed'
    elif (scope['boundary'] != boundary['id'] or scope['direction'] != boundary['direction']
          or set(scope['tickets']) != expected_tickets or set(scope['segments']) != set(expected)
          or set(scope['party']) != {member['traveler_ref'] for member in trip.get('party', [])}
          or scope['market'] != trip.get('point_of_sale') or scope['access'] not in {'public', 'sanitized'}
          or scope['travel_date'] != events[0]['travel_date']):
        issue = 'scope_mismatch'
    elif fact.valid_until is not None and now >= fact.valid_until:
        issue = 'expired'
    elif fact.source_kind not in SOURCES[field]:
        issue = 'source_not_authoritative'
    elif field in {'arrival_terminal', 'departure_terminal'} and fact.confidence == 'confirmed' and fact.reason not in {
            'dated_flight_detail', 'single_terminal_map'}:
        issue = 'terminal_confirmation_missing'
    elif field == 'through_check' and fact.value is True and fact.reason != 'applicable_through_check_rule':
        issue = 'through_check_rule_unverified'
    elif field == 'mandatory_reclaim' and fact.value is False and fact.reason not in {
            'official_direction_rule', 'preclearance_exemption'}:
        issue = 'reclaim_exemption_unverified'
    elif field in {step + '_minutes' for step in STEPS} and fact.reason != 'conservative_step_time':
        issue = 'conservative_step_time_unverified'
    return fact, issue


def _evaluate(payload):
    transfers._fields(payload, {'intent', 'boundary', 'evidence', 'evaluated_at'})
    intent = resolve(payload['intent'])
    boundary = payload['boundary']
    transfers._fields(boundary, {'id', 'direction', 'arrival_ticket', 'departure_ticket', 'arrival', 'departure',
                                 'date_pair', 'comparison_class'})
    for field in ('id', 'arrival_ticket', 'departure_ticket', 'comparison_class'):
        transfers._code(boundary[field])
    _require(boundary['arrival_ticket'] != boundary['departure_ticket'], 'Use two distinct independent ticket references.')
    direction = boundary['direction']
    _require(isinstance(direction, str) and direction in ('outbound', 'return')
             and direction in intent['effective_policy'], 'The boundary direction must exist in the request.')
    dates = boundary['date_pair']
    _require(isinstance(dates, list) and len(dates) == (2 if intent['request'].get('trip_type') == 'round_trip' else 1),
             'Supply the scoped comparison date pair.')
    for day in dates:
        transfers._date(day)
    _require(dates == sorted(dates), 'Comparison dates must be chronological.')
    arrival = transfers._event(boundary['arrival'])
    departure = transfers._event(boundary['departure'])
    _require(boundary['arrival']['segment'] != boundary['departure']['segment'], 'A boundary needs two distinct flights.')
    now = transfers._instant(payload['evaluated_at']).timestamp()
    evidence = payload['evidence']
    _require(isinstance(evidence, dict) and evidence.keys() <= SOURCES.keys(), 'Unsupported boundary evidence field.')
    airport = boundary['arrival']['airport']
    policy = intent['effective_policy']['airports'].get(airport, {}).get(direction, intent['effective_policy'][direction])
    provenance = [row for row in intent['provenance'] if row['direction'] == direction and row['airport'] == (
        airport if airport in intent['effective_policy']['airports'] else None)]
    # The inherited 240-minute default belongs only to protected transfers. An
    # explicitly supplied hard upper bound remains a traveler/airport constraint.
    max_owner = next(row for row in provenance if row['field'] == 'connection_max_minutes')
    rules = intent['policy']['rules'] + intent['request'].get('constraints', [])
    hard_max = any(rule['id'] == max_owner['id'] and rule['strength'] == 'hard' for rule in rules)
    failures, gaps, risks, references = [], [], [], []
    consumed, values, confirmed, field_gaps = set(), {}, {}, {}

    def add(rows, code, field):
        item = {'code': code, 'field': field}
        if item not in rows:
            rows.append(item)

    for field in sorted(evidence):
        history = evidence[field] if isinstance(evidence[field], list) else [evidence[field]]
        _require(1 <= len(history) <= 32, 'Supply at most 32 nonempty observations per field.')
        parsed = [_fact(field, raw, boundary, intent['request'], now) for raw in history]
        keys = [(fact.source_kind, fact.locator, fact.confidence, fact.scope, raw['scope']['direction'],
                 tuple(sorted(raw['scope']['tickets'])),
                 tuple(sorted(raw['scope']['flight_revisions'].items())))
                for raw, (fact, issue) in zip(history, parsed)]
        latest = {}
        for key, (fact, issue) in zip(keys, parsed):
            latest[key] = max(latest.get(key, fact.observed_at), fact.observed_at)
        active = []
        field_gaps[field] = []
        for raw, key, (fact, issue) in zip(history, keys, parsed):
            superseded = fact.observed_at < latest[key]
            references.append(dict(raw, field=field, issue=issue, superseded=superseded))
            if superseded:
                continue
            if issue:
                add(field_gaps[field], issue, field)
            else:
                active.append(fact)
        known = [fact.value for fact in active if fact.confidence == 'confirmed']
        confirmed[field] = known
        uncertain = any(fact.confidence != 'confirmed' for fact in active)
        # Minima, cutoffs and conservative estimates compose by maximum, not
        # averaging. Other contradictory facts remain conditional, retaining vetoes.
        numeric = field in MINUTES or field == 'minimum_minutes'
        if not numeric and len({repr(value) for value in known}) > 1:
            add(field_gaps[field], 'conflicting_evidence', field)
        elif known:
            values[field] = max(known) if numeric else known[0]
        if uncertain:
            add(field_gaps[field], 'unverified', field)
        if not known and active:
            add(field_gaps[field], 'unverified', field)

    def need(field):
        consumed.add(field)
        if field not in values:
            add(gaps, 'missing_or_unverified', field)
        return values.get(field)

    def has(field, value):
        return value in confirmed.get(field, [])

    def required(field):
        need(field)
        return has(field, True)

    def optional(field):
        if field in evidence:
            consumed.add(field)
        return values.get(field)

    elapsed = (departure - arrival).total_seconds()
    floor = max(120, policy['connection_min_minutes'])
    published = need('minimum_minutes')
    minimum = max(floor, published or 0)
    if elapsed < floor * 60:
        add(failures, 'below_independent_minimum', 'time')
    if published is not None and elapsed < published * 60:
        add(failures, 'below_published_minimum', 'minimum_minutes')
    if hard_max and elapsed > policy['connection_max_minutes'] * 60:
        add(failures, 'above_explicit_maximum', 'time')
    if boundary['arrival']['airport'] != boundary['departure']['airport']:
        add(failures, 'airport_change', 'airport')
    if policy['max_connections'] == 0:
        add(failures, 'connections_excluded', 'policy')
    if policy['fallback_tier'] == 'excluded':
        add(failures, 'airport_excluded', 'policy')
    for issue in intent['issues']:
        if issue['field'] == 'connection_minutes' and not hard_max:
            continue
        if issue['field'] == 'connection_max_minutes' and issue['code'] == 'airport_override_conflict':
            continue
        add(gaps, issue['code'], 'intent.' + issue['field'])
    if optional('carrier_valid') is False or has('carrier_valid', False):
        add(failures, 'carrier_invalidated', 'carrier_valid')

    arrival_type = need('arrival_type')
    terminals = [need('arrival_terminal'), need('departure_terminal')]
    equivalence = optional('terminal_equivalence') or []
    if all(terminal is not None for terminal in terminals):
        same = transfers._equivalent(*terminals, equivalence)
        if arrival_type in ('shared_border', 'international') and not policy['international_terminal_change'] and not same:
            add(failures, 'international_terminal_change', 'terminals')
        if policy['allowed_terminal_pairs'] and not any(
                transfers._equivalent(terminals[0], left, equivalence)
                and transfers._equivalent(terminals[1], right, equivalence)
                for left, right in policy['allowed_terminal_pairs']):
            add(failures, 'terminal_pair_not_allowed', 'terminals')
    operators = [need('arrival_operator'), need('departure_operator')]
    operator_equivalence = optional('operator_equivalence') or []
    if policy['same_operator'] and all(operator is not None for operator in operators) and not transfers._equivalent(
            *operators, operator_equivalence):
        add(failures, 'operating_carrier_mismatch', 'operators')

    bags = intent['request'].get('required_bags', {}).get('checked_per_traveler')
    reclaim = False
    if bags is None:
        add(gaps, 'checked_bag_requirement_missing', 'baggage')
    elif bags:
        disposition = need('bag_disposition')
        required('mandatory_reclaim')
        reclaim = has('bag_disposition', 'reclaim_recheck') or has('mandatory_reclaim', True)
        if has('bag_disposition', 'no_checked_bags'):
            add(failures, 'checked_bag_requirement_not_met', 'bag_disposition')
        if disposition == 'through_checked':
            need('through_check')
            reclaim |= has('through_check', False)
            if reclaim:
                add(gaps, 'bag_disposition_conflict', 'bag_disposition')
        if reclaim:
            add(risks, 'reclaim_and_recheck_required', 'baggage')
    else:
        add(risks, 'carry_on_only_bag_steps_removed', 'baggage')

    check_in = required('new_check_in')
    border = required('border_control')
    security = required('security_screening')
    movement = need('ground_movement')
    airside = need('airside')
    landside = check_in or reclaim or has('airside', False) or has('ground_movement', 'landside')
    if landside:
        need('entry_eligible')
        add(risks, 'entry_required_no_legal_assurance', 'entry_eligible')
        if has('entry_eligible', False):
            add(failures, 'entry_not_eligible', 'entry_eligible')
    if airside is True or not landside:
        need('transit_eligible')
        if has('transit_eligible', False):
            add(failures, 'transit_not_eligible', 'transit_eligible')
    active_steps = {'deplane': True, 'border': border, 'reclaim': reclaim,
                    'movement': movement not in (None, 'none'), 'check_in': check_in,
                    'recheck': reclaim, 'security': security, 'gate': True}
    # Unknown process requirements cannot make the displayed timeline complete.
    process_known = all(field in values and not field_gaps.get(field) for field in (
        'new_check_in', 'border_control', 'security_screening', 'ground_movement', 'airside'))
    if bags:
        process_known &= all(field in values and not field_gaps.get(field) for field in (
            'bag_disposition', 'mandatory_reclaim')) and not any(row['field'] == 'bag_disposition' for row in gaps)
        if values.get('bag_disposition') == 'through_checked':
            process_known &= values.get('through_check') is True and not field_gaps.get('through_check')
    timeline, cutoffs = [], []
    known_seconds, complete = 0, True
    for step in STEPS:
        if not active_steps[step]:
            continue
        field = step + '_minutes'
        minutes = need(field)
        complete &= minutes is not None and not field_gaps.get(field)
        known_seconds += (minutes or 0) * 60
        ready = arrival + dt.timedelta(seconds=known_seconds)
        timeline.append({'step': step, 'minutes': minutes,
                         'completed_at_utc': ready.isoformat() if complete and process_known else None,
                         'known_required_seconds': known_seconds})
        add(risks, 'required_process', step)
        cutoff_field = {'check_in': 'check_in_cutoff_minutes', 'recheck': 'bag_drop_cutoff_minutes',
                        'gate': 'boarding_cutoff_minutes'}.get(step)
        if cutoff_field:
            cutoff = need(cutoff_field)
            deadline = departure - dt.timedelta(minutes=cutoff) if cutoff is not None else None
            margin = (deadline - ready).total_seconds() if deadline is not None else None
            cutoffs.append({'field': cutoff_field, 'minutes_before_departure': cutoff,
                            'deadline_utc': deadline.isoformat() if deadline is not None else None,
                            'margin_seconds': margin if complete and process_known else None,
                            'known_steps_margin_seconds': margin})
            if margin is not None and margin < 0:
                add(failures, 'missed_cutoff', cutoff_field)
    if known_seconds > elapsed:
        add(failures, 'insufficient_step_time', 'time')
    for field in consumed:
        for issue in field_gaps.get(field, []):
            add(gaps, issue['code'], field)
    add(risks, 'independent_tickets_no_missed_connection_protection', 'protection')
    add(risks, 'onward_ticket_and_recovery_cost_exposure', 'tickets')
    add(risks, 'minimum_is_not_a_safe_connection_guarantee', 'time')
    if elapsed > 240 * 60:
        add(risks, 'long_gap_comfort_penalty', 'time')
    decision = 'rejected' if failures else 'conditional' if gaps else 'confirmed'
    timeline_complete = complete and process_known
    margins = [cutoff['margin_seconds'] for cutoff in cutoffs]
    usable = min(margins) if timeline_complete and margins and all(m is not None for m in margins) else None
    stale = any(row['code'] in {'flight_revision_changed', 'expired', 'conflicting_evidence'} for row in gaps)
    ordered = lambda rows: sorted(rows, key=lambda row: (row['field'], row['code']))
    observed = [row['observed_at'] for row in references]
    return {'status': 'needs_input' if any(row['field'].startswith('intent.') for row in gaps) else 'ok',
            'boundary_id': boundary['id'], 'boundary_type': 'same_day_independent', 'protected': False,
            'decision': decision, 'scope': {'direction': direction, 'date_pair': dates,
                                          'comparison_class': boundary['comparison_class'],
                                          'tickets': [boundary['arrival_ticket'], boundary['departure_ticket']]},
            'airport': airport, 'layover_seconds': elapsed, 'layover_minutes': elapsed / 60,
            'minimum_minutes': minimum, 'explicit_maximum_minutes': policy['connection_max_minutes'] if hard_max else None,
            'arrival_utc': arrival.isoformat(), 'departure_utc': departure.isoformat(),
            'effective_policy': policy, 'policy_revision': intent['policy']['revision'], 'policy_provenance': provenance,
            'timeline': timeline, 'timeline_complete': timeline_complete, 'cutoffs': cutoffs,
            'required_step_seconds': known_seconds if timeline_complete else None,
            'known_required_step_seconds': known_seconds, 'usable_delay_margin_seconds': usable,
            'reasons': ordered(failures), 'gaps': ordered(gaps), 'risks': ordered(risks), 'disclosures': ordered(risks),
            'summary': {'boundaries': 1, 'confirmed': int(decision == 'confirmed'),
                        'conditional': int(decision == 'conditional'), 'rejected': int(decision == 'rejected'),
                        'unresolved': len(gaps), 'suppressed': 0, 'supplied_observations': len(references),
                        'oldest_age_seconds': now - min(observed) if observed else None,
                        'newest_age_seconds': now - max(observed) if observed else None},
            'resolved_facts': {field: {'value': value, 'unit': UNITS[field], 'confidence': 'confirmed'}
                               for field, value in sorted(values.items())},
            'evidence': sorted(references, key=lambda row: (row['observed_at'], row['locator'], repr(row))),
            'selection_invalidated': bool(failures) or stale, 'recheck_required': True,
            'traveler_choice_required': True, 'one_at_a_time_handoffs_required': True,
            'eligible_for_protected_handoff': False, 'preparation_authorized': False,
            'next': 'resolve_reasons' if failures else 'confirm_evidence' if gaps else 'traveler_choice_and_revalidation',
            'authority': 'supplied_evidence_only'}


def evaluate(payload):
    """Return confirmed/conditional/rejected feasibility, never protected status or approval."""
    try:
        return _evaluate(payload)
    except (transfers.TransferError, IntentError) as exc:
        raise BoundaryError(str(exc)) from None
