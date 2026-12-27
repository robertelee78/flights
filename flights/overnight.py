"""Compare supplied stopover designs and complete seller tickets without I/O."""
from __future__ import annotations

from datetime import datetime, timezone
from itertools import product

from flights import connections, intent, layout, quotes, ranking, rest, routes, seats, transfers


class OvernightError(ValueError):
    pass


DIRECTIONS = ('outbound', 'return')
SHAPES = ('protected', 'directional', 'open_jaw', 'nested')


def _require(ok):
    if not ok:
        raise OvernightError('Check the overnight journey, ticket boundaries and evidence scopes.')


def _partition(groups):
    return tuple(sorted(tuple(group) for group in groups))


def _shapes(paths, breaks):
    """Enumerate ticket boundaries, never synthesize a price for a missing shape."""
    ids = {d: tuple(s['id'] for s in path) for d, path in paths.items()}
    all_ids = tuple(ref for d in DIRECTIONS for ref in ids.get(d, ()))
    result = [('protected', _partition([all_ids]))]
    choices = [[(refs,), ((refs[0],), (refs[1],))] if d in breaks else [(refs,)]
               for d, refs in ids.items()]
    for combination in product(*choices):
        groups = _partition(group for direction in combination for group in direction)
        if groups != result[0][1]:
            result.append(('directional', groups))
    if 'return' in ids:
        out, back = ids['outbound'], ids['return']
        if set(breaks) == {'outbound'}:
            result.extend(('open_jaw', _partition(groups)) for groups in
                          ([(out[0],), out[1:] + back], [out[:1] + back, out[1:]]))
        elif set(breaks) == {'return'}:
            result.extend(('open_jaw', _partition(groups)) for groups in
                          ([out + back[:1], back[1:]], [out + back[1:], back[:1]]))
        else:
            result.extend(('open_jaw', _partition(groups)) for groups in
                          ([(out[0],), out[1:] + back[:1], back[1:]],
                           [out[:1] + back[1:], out[1:], back[:1]]))
            if paths['outbound'][0]['destination'] == paths['return'][0]['destination']:
                result.append(('nested', _partition([(out[0], back[1]), (out[1], back[0])])))
    return result


def _event(segment, side, flights):
    return connections._event(segment, side, flights)


def _journey(candidate, resolved):
    quotes._fields(candidate, ('id', 'directions', 'flights', 'breaks', 'sales'))
    quotes._token(candidate['id'])
    paths, breaks, flights = candidate['directions'], candidate['breaks'], candidate['flights']
    request = resolved['request']
    expected = {'outbound', 'return'} if request['trip_type'] == 'round_trip' else {'outbound'}
    _require(isinstance(paths, dict) and paths.keys() == expected)
    _require(isinstance(breaks, dict) and breaks and breaks.keys() <= paths.keys())
    _require(isinstance(flights, dict))
    index, failures, gaps = {}, set(), set()
    for direction in DIRECTIONS:
        if direction not in paths:
            continue
        path = quotes._list(paths[direction])
        _require(1 <= len(path) <= 4)
        hub = path[0]['destination']
        policy = resolved['effective_policy']['airports'].get(hub, resolved['effective_policy'])[direction]
        if len(path)-1 > policy['max_connections']:
            failures.add('extra_connection')
        for segment in path:
            routes._segment(segment)
            ref = segment['id']
            _require(ref not in index and ref in flights)
            index[ref] = segment
            quotes._fields(flights[ref], ('revision', 'departure_zone', 'arrival_zone'))
            quotes._token(flights[ref]['revision'])
            for side in ('arrival', 'departure'):
                transfers._event(_event(segment, side, flights))
            if segment['operating'] is None or segment['stops'] is None:
                gaps.add('flight_identity_unresolved')
            if segment['stops']:
                failures.add('technical_stop')
        start, end = (request['origin'], request['destination']) if direction == 'outbound' else (
            request['destination'], request['origin'])
        if path[0]['origin'] != start or path[-1]['destination'] != end:
            failures.add('wrong_endpoints')
        for first, onward in zip(path, path[1:]):
            if first['destination'] != onward['origin']:
                failures.add('airport_change')
            if ranking._time(onward['departure']) <= ranking._time(first['arrival']):
                failures.add('onward_not_after_arrival')
        if direction in breaks:
            _require(len(path) == 2)
            data = breaks[direction]
            _require(isinstance(data, dict))
            _require(data.get('arrival') == _event(path[0], 'arrival', flights)
                     and data.get('departure') == _event(path[1], 'departure', flights))
            arrival, departure = ranking._time(path[0]['arrival']), ranking._time(path[1]['departure'])
            if not rest._overnight(arrival, departure, data['arrival']['zone']):
                failures.add('not_overnight_break')
            ages = sorted(m['age_outbound' if direction == 'outbound' else 'age_return']
                          for m in request['party'] if m['age_outbound' if direction == 'outbound' else 'age_return'] < 18)
            _require(sorted(quotes._ids(data.get('party'))) == sorted(m['traveler_ref'] for m in request['party'])
                     and data.get('market') == request['point_of_sale'] and data.get('currency') == request['currency']
                     and sorted(quotes._list(data.get('child_ages'))) == ages)
            required_bags = sum(request['required_bags'].values()) * len(request['party'])
            if quotes._count(data.get('bags')) < required_bags:
                failures.add('required_bags_missing')
    _require(flights.keys() == index.keys())
    dates = [paths[d][0]['date'] for d in DIRECTIONS if d in paths]
    clock = dict(segments=[dict(s, direction=d) for d in DIRECTIONS for s in paths.get(d, [])], dates=dates)
    ranking._clock_checks(clock, request, failures, gaps)
    arrival = ranking._time(paths['outbound'][-1]['arrival'])
    clock.update(arrival_date=arrival.date().isoformat(), nights=clock.get('nights'), offset=clock.get('offset', 0))
    return index, clock, failures, gaps


def _same_day_scope(searches, clock, request):
    for search in searches:
        raw = search['inventory']
        graphs = [raw['graph']] + [choice['graph'] for choice in raw.get('return_choices', [])]
        for graph in graphs:
            if len(clock['dates']) == 2 and graph['return_date'] != clock['dates'][1]:
                continue
            if any(s['destination'] == request['destination'] and s['arrival'] is not None
                   and ranking._time(s['arrival']).date().isoformat() == clock['arrival_date']
                   for s in graph['segments']):
                return True
    return False


def _trigger(rows, coverage, clock, direction, cabin, policy, now):
    if policy['overnight'] == 'never' or policy['fallback_tier'] == 'excluded':
        return dict(state='suppressed', reason='overnight_not_permitted', same_day=[])
    if policy['overnight'] == 'requested':
        return dict(state='eligible', reason='requested', same_day=[])
    i = DIRECTIONS.index(direction)
    # Compare destination-local stays, not the departure date before a hotel break.
    comparable = []
    for row in rows:
        outward = [s for s in row['segments'] if s['direction'] == 'outbound']
        if (len(row['cabins']) <= i or not outward or not outward[-1]['arrival']
                or ranking._time(outward[-1]['arrival']).date().isoformat() != clock['arrival_date']
                or row['nights'] != clock['nights']):
            continue
        if len(clock['dates']) == 2 and (len(row['dates']) != 2 or row['dates'][1] != clock['dates'][1]):
            continue
        comparable.append(row)
    primary = [r for r in comparable if not r['fallback'][i]]
    verified = [r for r in primary if r['state'] == 'eligible' and r['fit'] == 'fit-verified'
                and r['total_minor'] is not None and r['observed_at'] <= now < r['current_until']]
    refs = sorted(r['id'] for r in verified)
    if verified:
        tiers = [r['cabins'][i] for r in verified]
        if cabin == 'international_first' and 'business' in tiers and 'international_first' not in tiers:
            return dict(state='eligible', reason='international_first_vs_same_day_business', same_day=refs)
        return dict(state='suppressed', reason='ordinary_same_day_available', same_day=refs)
    pending = any(r['state'] in ('conditional', 'eligible', 'expired') for r in primary)
    firm = coverage['complete'] and clock['same_day_scope'] and not pending
    return dict(state='eligible' if firm else 'conditional',
                reason='no_primary_same_day' if firm else 'primary_coverage_unresolved', same_day=[])


def _air(sale, candidate, index, requested, resolved, now, failures, gaps):
    quotes._fields(sale, ('id', 'shape', 'quote', 'seats', 'connections'))
    quotes._token(sale['id'])
    _require(sale['shape'] in SHAPES)
    raw = sale['quote']
    quotes._fields(raw, ('party', 'market', 'directions', 'tickets'))
    _require(raw['market'] == requested['request']['point_of_sale']
             and sorted(quotes._ids(raw['party'])) == sorted(m['traveler_ref'] for m in requested['request']['party']))
    segments = quotes._direction_map(raw['directions'])
    _require(raw['directions'].keys() == candidate['directions'].keys() and segments.keys() == index.keys())
    for direction, path in candidate['directions'].items():
        _require([s['id'] for s in path] == [s['id'] for s in raw['directions'][direction]])
        for part in raw['directions'][direction]:
            _require(part['date'] == index[part['id']]['date'] and part['flight'] in index[part['id']]['marketed'])
    raw_tickets = quotes._list(raw['tickets'])
    _require(raw_tickets and len(raw_tickets) <= 4)
    groups = _partition(quotes._ids(t['segments']) for t in raw_tickets)
    key = (sale['shape'], groups)
    if key not in _shapes(candidate['directions'], candidate['breaks']):
        failures.add('nested_requires_both_overnights_at_same_hub' if sale['shape'] == 'nested' else 'invalid_ticket_partition')
        return key, [], [], {}, []
    tickets, all_reasons = [], set()
    for ticket in raw_tickets:
        # A partition is quoted as a whole, including its conditional return.
        partition = [s for d in DIRECTIONS for s in raw['directions'].get(d, [])
                     if s['id'] in ticket['segments']]
        result = quotes.evaluate(dict(raw, directions={'outbound': partition}, tickets=[ticket]), now=now)
        tickets.extend(result['tickets'])
        all_reasons.update(result['reasons'])
        if result['state'] != 'current':
            gaps.add('airfare_not_current')
    _require(len({t['ticket'] for t in tickets}) == len(tickets))
    gaps.update(all_reasons)
    if {t['currency'] for t in tickets} != {requested['request']['currency']}:
        gaps.add('currency_mismatch')
    packets = {}
    for packet in quotes._list(sale['seats']):
        outcome, details = ranking._packet(packet, requested, now)
        _require(outcome['ticket'] not in packets and outcome['ticket'] in {t['ticket'] for t in tickets})
        packets[outcome['ticket']] = (outcome, details)
    legs, cabins = [], {}
    for direction, parts in raw['directions'].items():
        directional = []
        for part in parts:
            ticket = next(t for t in tickets if part['id'] in t['segments'])
            packet = packets.get(ticket['ticket'])
            leg = ranking._leg(index[part['id']], direction, ticket, part, packet, gaps, failures)
            policy = resolved['effective_policy'][direction]
            if part['cabin'] == 'first' and not policy['allow_first_premium'] and policy['cabin_floor'] != 'first':
                failures.add('unapproved_cabin_substitution')
            if packet:
                detail = packet[1][part['id']]
                if detail[2]['flight_revision'] != candidate['flights'][part['id']]['revision']:
                    gaps.add('seat_flight_revision_mismatch')
                if not detail[3] <= now < min(detail[3]+900, detail[4]):
                    gaps.add('seat_evidence_not_current')
            directional.append(leg)
        longest = max(directional, key=lambda s: ranking._time(s['arrival'])-ranking._time(s['departure']))
        cabins[direction] = ('business' if longest['cabin'] == 'business' else
                             longest['first_kind'] + '_first' if longest['first_kind'] in ('international', 'domestic') else 'unknown')
        legs.extend(directional)
    # Aggregate a ticket-wide seat charge once, not once for each segment.
    for ticket in tickets:
        amounts = {}
        for leg in legs:
            if leg['id'] not in ticket['segments']:
                continue
            for proposal in leg.get('seating', {}).get('proposals', [])[:1]:
                for line in proposal['pricing']['lines']:
                    amounts[line['fee_id']] = amounts.get(line['fee_id'], 0) + (line['amount_minor'] or 0)
        if any(line['id'] in amounts and amounts[line['id']] != line['subtotal_minor'] for line in ticket['lines']):
            gaps.add('required-seat-fee-mismatch')
    return key, tickets, legs, cabins, _continuous(sale, candidate, tickets, requested, now, failures, gaps)


def _continuous(sale, candidate, tickets, requested, now, failures, gaps):
    bindings = {}
    for binding in quotes._list(sale['connections']):
        quotes._fields(binding, ('id', 'direction', 'segments', 'ticket', 'comparison_class', 'evidence'), ('context',))
        pair = (binding['direction'], *quotes._ids(binding['segments']))
        _require(pair not in bindings)
        bindings[pair] = binding
    results, expected = [], set()
    for direction, path in candidate['directions'].items():
        if direction in candidate['breaks'] or len(path) != 2:
            continue
        pair = (direction, *(s['id'] for s in path))
        expected.add(pair)
        ticket = next(t for t in tickets if path[0]['id'] in t['segments'])
        _require(path[1]['id'] in ticket['segments'])
        binding = bindings.get(pair)
        if binding is None:
            gaps.add('continuous_connection_evidence_missing')
            continue
        _require(binding['ticket'] == ticket['ticket'])
        transfer = {k: binding[k] for k in ('id', 'direction', 'ticket', 'comparison_class')}
        transfer.update(date_pair=[candidate['directions'][d][0]['date'] for d in DIRECTIONS if d in candidate['directions']],
                        arrival=_event(path[0], 'arrival', candidate['flights']),
                        departure=_event(path[1], 'departure', candidate['flights']))
        data = dict(intent=requested, transfer=transfer, evidence=connections._evidence(binding['evidence'], direction),
                    evaluated_at=datetime.fromtimestamp(now, timezone.utc).isoformat())
        if 'context' in binding:
            data['context'] = binding['context']
        result = transfers.evaluate(data)
        for side, segment in zip(('arrival', 'departure'), path):
            operator = result['resolved_facts'].get(side + '_operator', {}).get('value')
            if operator is not None and segment['operating'] and operator != segment['operating'][:2]:
                gaps.add('schedule_operator_mismatch')
        if result['decision'] == 'rejected':
            failures.update(r['code'] for r in result['reasons'])
        elif result['decision'] != 'compliant':
            gaps.add('continuous_connection_unverified')
        results.append(result)
    _require(bindings.keys() <= expected)
    return results


def evaluate(payload):
    """Recompute same-day evidence and evaluate supplied whole-ticket stopovers."""
    try:
        quotes._fields(payload, ('now', 'same_day', 'candidates'))
        now = quotes._count(payload['now'])
        same_day, coverage, _ = ranking.build(payload['same_day'], now)
        resolved = intent.resolve(payload['same_day']['intent'])
        request = resolved['request']
        candidates = quotes._list(payload['candidates'])
        _require(1 <= len(candidates) <= 32)
        seen, rows, missing = set(), [], []
        hotel_work = 0
        for candidate in candidates:
            index, clock, base_failures, base_gaps = _journey(candidate, resolved)
            clock['same_day_scope'] = _same_day_scope(payload['same_day']['searches'], clock, request)
            _require(candidate['id'] not in seen)
            seen.add(candidate['id'])
            sales = quotes._list(candidate['sales'])
            _require(len(sales) <= 64 and len({quotes._token(s['id']) for s in sales}) == len(sales))
            expected, supplied, lodging = _shapes(candidate['directions'], candidate['breaks']), set(), None
            for sale in sales:
                failures, gaps = set(base_failures), set(base_gaps)
                key, tickets, legs, cabins, continuous = _air(sale, candidate, index, payload['same_day']['intent'], resolved, now, failures, gaps)
                supplied.add(key)
                triggers = {}
                for direction in candidate['breaks']:
                    hub = candidate['directions'][direction][0]['destination']
                    policy = resolved['effective_policy']['airports'].get(hub, resolved['effective_policy'])[direction]
                    triggers[direction] = _trigger(same_day, coverage, clock, direction, cabins.get(direction), policy, now)
                suppressed = any(t['state'] == 'suppressed' for t in triggers.values())
                if any(t['state'] == 'conditional' for t in triggers.values()):
                    gaps.add('primary_coverage_unresolved')
                if not failures and not suppressed and lodging is None:
                    lodging = {d: rest.evaluate(data, now=now) for d, data in candidate['breaks'].items()}
                    hotel_work += 1
                chosen = []
                if not failures and not suppressed:
                    for d, result in lodging.items():
                        option = result['options'][result['selected']] if result['selected'] is not None else result['options'][0]
                        chosen.append(dict(direction=d, **option))
                        failures.update(option['reasons'])
                        gaps.update(option['gaps'])
                        if result['pending_preference']:
                            gaps.add('preferred_hotel_unresolved')
                air = (None if not tickets or 'currency_mismatch' in gaps or any(t['total_minor'] is None for t in tickets)
                       else quotes._count(sum(t['total_minor'] for t in tickets)))
                costs = {k: None if not chosen or any(r['costs'][k] is None for r in chosen)
                         else quotes._count(sum(r['costs'][k] for r in chosen)) for k in ('hotel', 'to_hotel', 'to_airport')}
                ground = None if None in costs.values() else quotes._count(sum(costs.values()))
                total = None if air is None or ground is None or 'currency_mismatch' in gaps else quotes._count(air+ground)
                if total is not None and request.get('price_limit') and total > request['price_limit']['party_total_minor']:
                    failures.add('price_limit')
                separate = len(tickets) > 1
                split_break = bool(tickets) and any(not any(all(s['id'] in t['segments'] for s in candidate['directions'][d]) for t in tickets)
                                  for d in candidate['breaks'])
                path = [dict(seller=t['seller'], offer=t['booking_path'], segments=list(t['segments']),
                             flights=[dict(origin=index[p['id']]['origin'], destination=index[p['id']]['destination'],
                                           date=p['date'], marketed=p['flight'], cabin=p['cabin'], brand=p['brand'])
                                      for d in DIRECTIONS for p in sale['quote']['directions'].get(d, []) if p['id'] in t['segments']],
                             market=request['point_of_sale'], party=sorted(m['traveler_ref'] for m in request['party']),
                             refresh_required=True) for t in tickets]
                rows.append(dict(id='overnight-' + ranking._digest([candidate['id'], sale['id']]), candidate_id=candidate['id'], sale_id=sale['id'],
                                 shape=sale['shape'], state='rejected' if failures else 'suppressed' if suppressed else 'conditional' if gaps else 'eligible',
                                 reasons=sorted(failures), gaps=sorted(gaps), trigger=triggers, dates=clock['dates'],
                                 arrival_date=clock['arrival_date'], nights=clock['nights'], elapsed_minutes=clock['elapsed_minutes'],
                                 cabins=cabins, currency=request['currency'], airfare_minor=air, costs=costs,
                                 ground_and_hotel_minor=ground, total_minor=total, tickets=tickets, path=path,
                                 rest=chosen, transfers=continuous, hotel_work=bool(chosen),
                                 disclosures=(['no_guaranteed_onward_protection'] if split_break else []) +
                                             (['non_atomic_purchase_repricing', 'revalidate_all_components_before_first_handoff',
                                               'confirm_each_purchase_then_recheck_remaining'] if separate else []),
                                 recovery_options='unknown', review_verified=False))
            missing.extend(dict(candidate_id=candidate['id'], shape=shape, partitions=[list(g) for g in groups],
                                reason='unsupported_or_unquoted_shape') for shape, groups in expected if (shape, groups) not in supplied)
        summary = {state: sum(r['state'] == state for r in rows) for state in ('eligible', 'conditional', 'rejected', 'suppressed')}
        summary.update(unresolved=summary['conditional']+len(missing), hotel_designs_evaluated=hotel_work,
                       as_observed_age_seconds=max((now-t['observed_at'] for r in rows for t in r['tickets']), default=None))
        return dict(options=rows, same_day=[{k: r[k] for k in ('id', 'revision', 'state', 'reasons', 'dates', 'nights', 'cabins', 'total_minor',
                                                              'currency', 'fallback', 'path', 'observed_at', 'current_until')} for r in same_day],
                    coverage=dict(same_day=coverage, overnight='supplied-only', gaps=missing), summary=summary,
                    authority='supplied-only', recheck_required=True, review_verified=False)
    except (quotes.QuoteError, ranking.RankingError, intent.IntentError, routes.RouteError, rest.RestError,
            connections.ConnectionError, transfers.TransferError, seats.SeatError, layout.LayoutError,
            KeyError, TypeError, ValueError, OverflowError) as exc:
        if isinstance(exc, OvernightError):
            raise
        raise OvernightError('Invalid or out-of-scope overnight evidence.') from None
