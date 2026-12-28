"""Join retained ticket designs to scoped, recomputed comparison evidence only."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import re

from flights import awards, boundary, intent as trip_intent, quotes, ranking, rest, seat_fit, seats, ticket_prices, transfers


_DIRECTIONS = ('outbound', 'return')
_HARD_PRICE = {'insufficient_party_inventory', 'unprotected_ticket'}


def _require(condition, message='Comparison evidence differs from the retained trip or ticket.'):
    ranking._require(condition, message)


def _clock(row, observed, end=None):
    """Every contributing observation bounds both clocks; missing clocks are zero."""
    if observed is None:
        row['current_until'] = row['compare_until'] = 0
        return
    observed = quotes._count(observed)
    end = observed + 86400 if end is None else quotes._count(end)
    _require(end >= observed, 'Evidence validity precedes its observation.')
    row['observed_at'] = min(row['observed_at'], observed)
    row['current_until'] = min(row['current_until'], observed + 900, end)
    row['compare_until'] = min(row['compare_until'], observed + 86400, end)


def _event(event, segment, side, revisions):
    transfers._event(event)
    _require(event['segment'] == segment['id'] and event['travel_date'] == segment['date']
             and event['airport'] == segment['destination' if side == 'arrival' else 'origin']
             and segment[side] is not None
             and ranking._time(event['at']) == ranking._time(segment[side]))
    if segment['id'] in revisions:
        _require(event['flight_revision'] == revisions[segment['id']], 'Seat and boundary flight revisions differ.')
    if event.get('marketing_carrier') is not None:
        _require(any(alias.startswith(event['marketing_carrier']) for alias in segment['marketed']))


def _facts_clock(row, evidence, now, gaps):
    count = 0
    for history in evidence.values():
        for fact in history if isinstance(history, list) else [history]:
            count += 1
            _clock(row, fact['observed_at'], fact.get('valid_until'))
            if fact['observed_at'] > now:
                gaps.add('future-observation')
    if not count:
        _clock(row, None)


def _prices(directions, party, design, price, request):
    flights, travelers = ticket_prices._context(directions, party)
    _require(price['design_id'] == design['id'] and price['market'] == request['point_of_sale']
             and price['party_size'] == len(travelers))
    _require(set(directions) == ({'outbound', 'return'} if request['trip_type'] == 'round_trip' else {'outbound'}))
    members = {member['traveler_ref']: member for member in request['party']}
    _require(members.keys() == travelers.keys(), 'The comparison must cover the entire requested party.')
    for direction, path in directions.items():
        for ref, traveler in travelers.items():
            age = traveler['ages'].get(path[0]['date'])
            requested = members[ref]['age_' + direction]
            _require((age == requested and (traveler['kind'] != 'adult' or requested >= 18))
                     or (age is None and traveler['kind'] == 'adult' and requested >= 18),
                     'Requested ages differ from the retained party.')
    planned, quoted = design['tickets'], price['tickets']
    _require(len(planned) == len(quoted) and planned, 'Every retained ticket needs a price component.')
    covered, index = [], {}
    for ticket, value in zip(planned, quoted):
        refs = ticket_prices._ticket_scope(ticket, flights)
        _require(value['ticket'] == ticket['id'] and list(value['segments']) == list(refs)
                 and value['shape'] == ticket['shape'] and value['slices'] == ticket['slices'])
        _require(ticket['id'] not in index)
        covered.extend(refs)
        index[ticket['id']] = value
        if value.get('party_ages') is not None:
            days = {flights[ref][1]['date'] for ref in refs}
            _require(value['party_ages'] == {ref: {day: member['ages'].get(day) for day in sorted(days)}
                                           for ref, member in travelers.items()})
        evidence = value.get('flight_evidence', [])
        _require(not evidence or [part['id'] for part in evidence] == list(refs))
        for part in evidence:
            actual = flights[part['id']][1]
            _require(part['date'] == actual['date'] and part['operating'] == actual['operating']
                     and part['marketed'] in actual['marketed'])
    _require(len(covered) == len(flights) and set(covered) == set(flights))
    vectors = design['boundaries']
    _require(set(vectors) == set(directions))
    owner = {ref: ticket['id'] for ticket in planned for ref in ticket['segments']}
    for direction, path in directions.items():
        vector = vectors[direction]
        _require(isinstance(vector, list) and len(vector) == len(path) - 1)
        for label, first, onward in zip(vector, path, path[1:]):
            _require(label in ticket_prices._BOUNDARIES
                     and ('independent' in label) == (owner[first['id']] != owner[onward['id']]))
    payments = [dict(ticket=ticket['ticket'], payment=ticket.get('payment', 'cash'),
                     currency=ticket['currency'], program=ticket.get('program')) for ticket in quoted]
    _require(all(item['payment'] in ('cash', 'award', 'unknown') for item in payments))
    if 'comparison_class' in price:
        _require(price['comparison_class'] == dict(boundaries=vectors, payment=payments),
                 'Payment and boundary vectors must retain their exact order.')
    else:
        _require(price['boundaries'] == vectors and price['payment_basis'] == [
            dict(ticket=item['ticket'], kind='cash', currency=item['currency']) for item in payments])
    return flights, owner, payments


def _packets(evidence, raw_intent, request, price, now):
    packets = {}
    tickets = {ticket['ticket']: ticket for ticket in price['tickets']}
    for data in quotes._list(evidence.get('seats', [])):
        ref = data['layout']['context']['ticket']
        _require(ref in tickets and ref not in packets)
        # Rights and required seat charges stay in the ticket's native currency.
        native_request = dict(request, currency=tickets[ref]['currency'] or request['currency'])
        native_request.pop('price_limit', None)
        evaluated, details = ranking._packet(data, dict(raw_intent, request=native_request), now)
        _require(evaluated.get('party') == sorted(member['traveler_ref'] for member in request['party'])
                 and evaluated['seller'] == tickets[ref].get('seller')
                 and list(details) == list(tickets[ref]['segments']))
        packets[ref] = evaluated, details
    return packets


def _access(leg, detail, request):
    """Evaluate the chosen graph relationships, never letters or an asserted score."""
    fit = leg.get('seating', {})
    if not detail or leg.get('fit') != 'fit-verified' or not fit.get('proposals'):
        return 'unknown'
    graph = detail[1]['seat_graph']
    if not graph:
        return 'unknown'
    chosen = fit['proposals'][0]['assignment']
    nodes = {node['id']: node for node in graph['nodes']}
    edges = seat_fit._edges(graph)
    outcomes = [seat_fit._relation(nodes, edges, chosen[link['adult']], chosen[link['child']], link['relationship'])
                for link in request.get('seating_relationships', [])
                if next(member for member in request['party'] if member['traveler_ref'] == link['child'])[
                    'age_' + leg['direction']] < 18]
    return 'inaccessible' if False in outcomes else 'unknown' if None in outcomes else 'verified'


def _rest(data, first, onward, party, request, now, row, gaps, failures):
    _require(sorted(data['party']) == sorted(member['traveler_ref'] for member in party)
             and data['market'] == request['point_of_sale'])
    ages = sorted(member['ages'][first['date']] for member in party
                  if member['ages'][first['date']] is not None and member['ages'][first['date']] < 18)
    _require(sorted(data['child_ages']) == ages)
    bags = request['required_bags']
    if data['bags'] < sum(bags.values()) * len(party):
        failures.add('overnight-required-bags-missing')
    if bags['checked_per_traveler'] and data['baggage'] == 'carry_on':
        failures.add('overnight-bag-disposition-mismatch')
    # Preserve a historically verified rest package for the comparison clock.
    # Its separate current clock still expires 15 minutes after each quote.
    assessed = max(value['observed_at'] for option in data['options']
                   for value in (option['hotel'], option['to_hotel']['quote'], option['to_airport']['quote']))
    _require(assessed <= now, 'A rest observation cannot be in the future.')
    result = rest.evaluate(data, now=assessed)
    chosen = result['selected']
    if chosen is None:
        option = result['options'][0]
        if all(item['state'] == 'rejected' for item in result['options']):
            failures.update(option['reasons'])
        else:
            gaps.update(option['gaps'] or ['overnight-preference-unresolved'])
    else:
        option = result['options'][chosen]
    for value in (option['evidence']['hotel'], option['evidence']['to_hotel']['quote'],
                  option['evidence']['to_airport']['quote']):
        _clock(row, value['observed_at'], value['valid_until'])
    return result, option


def _normalize(directions, party, design, price, raw_intent, evidence, now):
    now = quotes._count(now)
    quotes._fields(evidence, ('revision',), ('seats', 'boundaries', 'regions'))
    revision = quotes._count(evidence['revision'], 1)
    _require(len(quotes._list(evidence.get('seats', []))) <= 6
             and len(quotes._list(evidence.get('boundaries', []))) <= 4)
    resolved = trip_intent.resolve(raw_intent)
    request = resolved['request']
    _require(not resolved['issues'], 'Resolve the trip intent before comparing ticket designs.')
    flights, owner, payments = _prices(directions, party, design, price, request)
    names = [name for name in _DIRECTIONS if name in directions]
    tickets = price['tickets']
    kinds = {item['payment'] for item in payments}
    basis = 'unknown' if 'unknown' in kinds else 'mixed' if len(kinds) > 1 else next(iter(kinds))
    identity = [design['id'], payments, [dict(ticket=ticket['ticket'], seller=ticket.get('seller'),
                offer=ticket.get('booking_path'), flights=[
                    {key: part[key] for key in ('id', 'date', 'operating', 'marketed', 'cabin', 'brand')}
                    for part in ticket.get('flight_evidence', [])]) for ticket in tickets]]
    # Compare the ordered ticket topology, not the physical flight IDs. Two
    # competing airlines on the same journey must remain in the same class.
    positions = {leg['id']: (name, index) for name in names for index, leg in enumerate(directions[name])}
    payment_by_id = {entry['ticket']:entry for entry in payments}
    ordered_tickets = sorted(design['tickets'], key=lambda ticket: positions[ticket['segments'][0]])
    payments = [payment_by_id[ticket['id']] for ticket in ordered_tickets]
    shape = [(t['shape'], [[positions[ref] for ref in part] for part in t['slices']]) for t in ordered_tickets]
    row = dict(id='class-' + ranking._digest(identity), design_id=design['id'], revision=revision,
               watch_scope=ranking.watch_scope(resolved),
               watch_patterns={d:resolved['effective_policy'][d]['seat_groups'] for d in names},
               state='eligible', reasons=[], observed_at=now, current_until=now + 900,
               compare_until=now + 86400, total_minor=None, currency='',
               dates=[directions[name][0]['date'] for name in names], offset=0, nights=None,
               party=sorted(member['traveler_ref'] for member in party),
               restrictions=ranking._digest([ticket.get('terms') for ticket in tickets]),
               ticket_shape=ranking._digest(shape),
               boundaries=deepcopy(design['boundaries']), payment_basis=basis, payments=payments,
               cash_totals=awards._totals(tickets, 'currency', 'total_minor'),
               points_totals=awards._totals([ticket for ticket in tickets if ticket.get('payment') == 'award'], 'program', 'points'),
               family=len(party) > 1, adult_access='unknown', bag_steps=0, rest_minutes=0,
               recovery='unknown', comfort_reasons=[], seat_summary=[], rest_currencies=[],
               overnight=[], cabins=[], stops=[], product=0, fit='fit-verified', processes=0,
               buffer_minutes=None, elapsed_minutes=None, preferred_region=False, fallback=[],
               primary_closed=[False] * len(names), path=[], segments=[], tickets=deepcopy(tickets), transfers=[])
    failures, gaps = set(), set()
    if design.get('state') == 'rejected':
        failures.update(design.get('reasons') or ['rejected-design'])
    else:
        gaps.update(design.get('reasons', []))
    for reason in price['reasons']:
        if reason in _HARD_PRICE:
            failures.add(reason)
        elif reason != 'mixed_currencies' and reason != 'stale':
            gaps.add(reason)
    for ticket in tickets:
        _clock(row, ticket.get('observed_at'), ticket.get('compare_until'))
        row['current_until'] = min(row['current_until'], ticket.get('current_until') or 0)
        row['compare_until'] = min(row['compare_until'], ticket.get('compare_until') or 0)
        if ticket.get('total_minor') is None:
            gaps.add('incomplete-ticket-price')
    gaps.update('award-coverage:' + gap for gap in price.get('coverage_gaps', []))
    edges = {edge['id']: edge for edge in price.get('roster', {}).get('edges', [])}
    for ticket in row['tickets']:
        if ticket.get('payment') != 'award':
            continue
        used = {binding['edge_id'] for binding in ticket.get('redemption_edges', [])}
        ticket['relationship_evidence'] = [deepcopy(edges[ref]) for ref in sorted(used) if ref in edges]
        for edge in ticket['relationship_evidence']:
            _clock(row, edge['observed_at'], edge.get('valid_until'))
    if any(item['payment'] == 'unknown' or item['currency'] is None for item in payments):
        for total in row['cash_totals'] + row['points_totals']:
            total.update(complete=False, total=None)
    packets = _packets(evidence, raw_intent, request, price, now)
    fits, accesses, revisions, preferences = [], [], {}, []
    regions = evidence.get('regions', {})
    hubs = {segment['destination'] for path in directions.values() for segment in path[:-1]}
    _require(isinstance(regions, dict) and regions.keys() <= hubs
             and all(value in ('europe', 'north_america', 'other') for value in regions.values()))
    for name in names:
        path = directions[name]
        policy = resolved['effective_policy'][name]
        hard_caps = [rule['value'] for rule in resolved['policy']['rules'] + request.get('constraints', [])
                     if rule['field'] == 'max_connections' and rule['strength'] == 'hard'
                     and rule['direction'] in (name, 'both')
                     and rule['scope']['kind'] in ('general', 'trip', 'family' if len(party) > 1 else 'solo',
                                                  request.get('travel_mode'))]
        if hard_caps and len(path) - 1 > min(hard_caps):
            failures.add('extra-connection')
        _require(1 <= len(path) <= 3)
        start, end = (request['origin'], request['destination']) if name == 'outbound' else (request['destination'], request['origin'])
        if path[0]['origin'] != start or path[-1]['destination'] != end:
            failures.add('wrong-endpoints')
        legs, fallback = [], False
        for position, segment in enumerate(path):
            ticket = next(ticket for ticket in tickets if ticket['ticket'] == owner[segment['id']])
            part = next((part for part in ticket.get('flight_evidence', []) if part['id'] == segment['id']), None)
            if part is None:
                gaps.add('sold-product-unverified')
                part = dict(id=segment['id'], marketed='unknown', cabin='unknown', brand='unknown')
            fare_leg = dict(id=part['id'], flight=part['marketed'] or 'unknown', cabin=part['cabin'], brand=part['brand'])
            packet = packets.get(ticket['ticket'])
            if packet is None:
                _clock(row, None)
            leg = ranking._leg(segment, name, ticket, fare_leg, packet, gaps, failures)
            leg['ticket'] = ticket['ticket']
            details = packet[1][segment['id']] if packet else None
            if details:
                _clock(row, details[3], details[4])
                revisions[segment['id']] = details[2]['flight_revision']
                # A birthday inside a direction must not reuse its earlier age rules.
                for member in party:
                    age = member['ages'][segment['date']]
                    expected = next(value for value in request['party'] if value['traveler_ref'] == member['traveler_ref'])['age_' + name]
                    if age is not None and age != expected:
                        gaps.add('dated-seat-age-recheck-required')
            accesses.append(_access(leg, details, request))
            if leg['cabin'] in ('economy', 'premium_economy'):
                failures.add('cabin-below-business')
            elif leg['cabin'] not in ('business', 'first'):
                gaps.add('sold-cabin-unverified')
            if ((policy['cabin_floor'] == 'first' or any(rule['direction'] == name and rule['segment'] == position
                    and rule['cabin'] == 'first' for rule in request.get('cabin_floor_by_segment', [])))
                    and leg['cabin'] != 'first' and leg['cabin'] != 'unknown'):
                failures.add('cabin-policy')
            if leg['cabin'] == 'first' and not policy['allow_first_premium'] and policy['cabin_floor'] != 'first':
                failures.add('unapproved-cabin-substitution')
            if segment.get('stops') is None or not segment.get('operating'):
                gaps.add('physical-flight-unverified')
            elif segment['stops']:
                failures.add('technical-stop')
            if segment['departure'] is None or segment['arrival'] is None:
                gaps.add('unknown-clock')
            elif ranking._time(segment['arrival']) <= ranking._time(segment['departure']):
                failures.add('nonpositive-flight-duration')
            legs.append(leg)
            fits.append(leg['fit'])
        row['segments'].extend(legs)
        row['stops'].append(len(path) - 1)
        row['overnight'].append(any(label.startswith('overnight_') for label in design['boundaries'][name]))
        longest = max(legs, key=lambda leg: (ranking._time(leg['arrival']) - ranking._time(leg['departure'])).total_seconds()
                      if leg['arrival'] and leg['departure'] else -1)
        tier = ('business' if longest['cabin'] == 'business' else longest['first_kind'] + '_first'
                if longest['cabin'] == 'first' and longest['first_kind'] in ('international', 'domestic') else 'unknown')
        if tier == 'unknown':
            gaps.add('long-haul-cabin-unverified')
        row['cabins'].append(tier)
        row['product'] = max(row['product'], longest['product'])
        for first, onward in zip(path, path[1:]):
            if first['destination'] != onward['origin']:
                failures.add('airport-change')
            if first['arrival'] and onward['departure'] and ranking._time(first['arrival']) >= ranking._time(onward['departure']):
                failures.add('onward-not-after-arrival')
            rules = resolved['effective_policy']['airports'].get(first['destination'], {}).get(name, policy)
            fallback |= rules['fallback_tier'] == 'last_resort'
            if rules['fallback_tier'] == 'excluded':
                failures.add('airport-excluded')
            preferences.append(regions.get(first['destination']) == rules['preferred_hub_region'])
        row['fallback'].append(fallback)
    checks = {}
    for item in evidence.get('boundaries', []):
        quotes._fields(item, ('direction', 'index', 'check'))
        name, index = item['direction'], quotes._count(item['index'])
        _require(name in directions and index < len(directions[name]) - 1 and (name, index) not in checks)
        checks[name, index] = item['check']
    buffers, rests, unknown_rest_cost = [], [], False
    for name in names:
        for index, label in enumerate(design['boundaries'][name]):
            first, onward = directions[name][index:index + 2]
            data = checks.get((name, index))
            if data is None:
                gaps.add(label + '-evidence-missing')
                row['bag_steps'] = row['processes'] = None
                if label.startswith('overnight_'):
                    row['rest_minutes'] = None
                    unknown_rest_cost = True
                _clock(row, None)
                continue
            event_data = data if label.startswith('overnight_') else data['boundary' if label == 'same_day_independent' else 'transfer']
            for side, segment in (('arrival', first), ('departure', onward)):
                _event(event_data[side], segment, side, revisions)
            if label.startswith('overnight_'):
                result, selected = _rest(data, first, onward, party, request, now, row, gaps, failures)
                if resolved['effective_policy'][name]['overnight'] == 'never':
                    failures.add('overnight-not-permitted')
                if selected['state'] == 'verified' and result['selected'] is not None:
                    rests.append(selected['timeline']['conservative']['usable_minutes'])
                else:
                    row['rest_minutes'] = None
                if row['compare_until'] <= now:
                    gaps.add('overnight-evidence-expired')
                amount, unit = selected['ground_and_hotel_minor'], selected['currency']
                row['rest_currencies'].append(unit)
                native = next((total for total in row['cash_totals'] if total['unit'] == unit), None)
                if native is None:
                    native = dict(unit=unit, total=0, complete=True, known_subtotal=0, tickets=[])
                    row['cash_totals'].append(native)
                if amount is None or result['selected'] is None:
                    native.update(complete=False, total=None)
                else:
                    native['known_subtotal'] = quotes._count(native['known_subtotal'] + amount)
                    native['total'] = native['known_subtotal'] if native['complete'] else None
                if row['bag_steps'] is not None:
                    row['bag_steps'] = None if data['baggage'] == 'unknown' else row['bag_steps'] + 2 * int(data['baggage'] == 'collect')
                if row['processes'] is not None:
                    row['processes'] += sum(value is not None and (max(value) if isinstance(value, list) else value) > 0
                                            for key, value in data['minutes'].items() if key in rest.INBOUND + rest.OUTBOUND) + 2
            else:
                quotes._fields(data, ('boundary' if label == 'same_day_independent' else 'transfer', 'evidence'))
                _require(event_data['direction'] == name and event_data['date_pair'] == row['dates'])
                if label == 'same_day_independent':
                    _require(event_data['arrival_ticket'] == owner[first['id']] and event_data['departure_ticket'] == owner[onward['id']])
                else:
                    _require(event_data['ticket'] == owner[first['id']] == owner[onward['id']])
                scoped_intent = raw_intent
                if label == 'protected':
                    # Through-bag obligations end at this continuous ticket's
                    # actual endpoint, not beyond a later independent purchase.
                    endpoint = index + 1
                    vector = design['boundaries'][name]
                    while endpoint < len(vector) and vector[endpoint] == 'protected':
                        endpoint += 1
                    scoped_request = dict(request)
                    scoped_request['destination' if name == 'outbound' else 'origin'] = directions[name][endpoint]['destination']
                    scoped_intent = dict(raw_intent, request=scoped_request)
                evaluated = dict(data, intent=scoped_intent, evaluated_at=datetime.fromtimestamp(now, timezone.utc).isoformat())
                result = (boundary.evaluate if label == 'same_day_independent' else transfers.evaluate)(evaluated)
                failures.update(item['code'] for item in result['reasons'])
                gaps.update(item['field'] + ':' + item['code'] for item in result['gaps'])
                _facts_clock(row, data['evidence'], now, gaps)
                facts = result['resolved_facts']
                # Operator facts are carrier designators, not marketing identities.
                for side, segment in (('arrival', first), ('departure', onward)):
                    operator = facts.get(side + '_operator', {}).get('value')
                    actual = re.fullmatch(r'([A-Z0-9]{2,3}?)[0-9]{1,4}[A-Z]?', segment['operating'] or '')
                    if operator is not None and (actual is None or actual[1] != operator):
                        gaps.add('boundary-operating-identity-mismatch')
                if label == 'same_day_independent':
                    margin = result['usable_delay_margin_seconds']
                    if margin is not None:
                        buffers.append(int(margin // 60))
                    if row['bag_steps'] is not None:
                        disposition = facts.get('bag_disposition', {}).get('value')
                        row['bag_steps'] = (row['bag_steps'] + 2 * int(disposition == 'reclaim_recheck')
                                            if disposition is not None or not request['required_bags']['checked_per_traveler'] else None)
                    if row['processes'] is not None:
                        row['processes'] = row['processes'] + len(result['timeline']) if result['timeline_complete'] else None
                else:
                    minimum = facts.get('minimum_minutes', {}).get('value')
                    if minimum is not None:
                        buffers.append(int(result['layover_minutes'] - max(minimum, result['effective_policy']['connection_min_minutes'])))
                    if row['processes'] is not None:
                        row['processes'] += sum(item['code'] == 'required_process' for item in result['disclosures'])
                    if result['decision'] != 'compliant':
                        row['bag_steps'] = None
            row['transfers'].append(dict(result, boundary_type=label, direction=name, index=index))
    boundary_count = sum(len(vector) for vector in design['boundaries'].values())
    row['buffer_minutes'] = min(buffers) if buffers and len(buffers) == boundary_count else None
    if row['rest_minutes'] is not None:
        row['rest_minutes'] = sum(rests)
    if unknown_rest_cost:
        for total in row['cash_totals']:
            total.update(complete=False, total=None)
    row['cash_totals'].sort(key=lambda total: total['unit'])
    units = {item['unit'] for item in row['cash_totals']}
    row['currency'] = next(iter(units)) if len(units) == 1 else ''
    if basis == 'cash' and len(row['cash_totals']) == 1 and row['cash_totals'][0]['complete'] and not unknown_rest_cost:
        row['total_minor'] = row['cash_totals'][0]['total']
    limit = request.get('price_limit')
    if limit:
        if row['total_minor'] is None or row['currency'] != limit['currency']:
            gaps.add('price-limit-unverified-native-units')
        elif row['total_minor'] > limit['party_total_minor']:
            failures.add('price-limit')
    row['preferred_region'] = bool(preferences) and all(preferences)
    row['fit'] = max(fits, key=seats.STATES.index)
    row['adult_access'] = 'inaccessible' if 'inaccessible' in accesses else 'unknown' if 'unknown' in accesses else 'verified'
    independent = any('independent' in label for vector in design['boundaries'].values() for label in vector)
    row['recovery'] = 'independent' if independent else 'protected' if all(
        ticket.get('protection') == 'protected' for ticket in tickets) else 'unknown'
    for ticket in tickets:
        amounts = {}
        for leg in row['segments']:
            if leg['ticket'] != ticket['ticket']:
                continue
            for proposal in leg.get('seating', {}).get('proposals', [])[:1]:
                for line in proposal['pricing']['lines']:
                    amounts[line['fee_id']] = amounts.get(line['fee_id'], 0) + (line['amount_minor'] or 0)
        for fee in ticket.get('lines', []):
            if fee['id'] in amounts and amounts[fee['id']] != fee['subtotal_minor']:
                gaps.add('required-seat-fee-mismatch')
        row['path'].append(dict(seller=ticket.get('seller'), offer=ticket.get('booking_path'),
                               flights=[dict(origin=leg['origin'], destination=leg['destination'], date=leg['date'],
                                             marketed=leg['flight'], cabin=leg['cabin'], brand=leg['brand'])
                                        for leg in row['segments'] if leg['ticket'] == ticket['ticket']],
                               market=request['point_of_sale'], party_size=len(party), refresh_required=True))
    ranking._clock_checks(row, request, failures, gaps)
    for leg in row['segments']:
        fit = leg.get('seating', {})
        if fit.get('proposals'):
            pattern = fit['proposals'][0]['pattern'].replace('_', ' ')
            row['seat_summary'].append(pattern + ('; seats verified' if leg['fit'] == 'fit-verified' else '; seats unverified'))
        else:
            row['seat_summary'].append('Seat arrangement unverified')
    row['seat_summary'] = list(dict.fromkeys(row['seat_summary']))
    row['comfort_reasons'] = [
        'Whole-party seating verified' if row['fit'] == 'fit-verified' else 'Whole-party seats unverified',
        'Adult access verified' if row['adult_access'] == 'verified' else 'Adult access ' + row['adult_access'],
        str(sum(row['stops'])) + ' transfers',
        'Bag handling unverified' if row['bag_steps'] is None else str(row['bag_steps']) + ' reclaim/recheck steps',
        'Independent tickets; recovery at traveler expense' if independent else 'Protected ticket recovery' if row['recovery'] == 'protected' else 'Recovery protection unverified']
    if row['buffer_minutes'] is not None:
        row['comfort_reasons'].append(str(row['buffer_minutes']) + ' minutes above the assessed transfer minimum')
    if any(row['overnight']):
        row['comfort_reasons'].append('Rest unverified' if row['rest_minutes'] is None else str(row['rest_minutes']) + ' minutes usable rest')
    if any(result.get('layover_minutes', 0) > 240 and result['boundary_type'] == 'same_day_independent' for result in row['transfers']):
        row['comfort_reasons'].append('Long independent layover')
    row['reasons'] = sorted(failures | gaps)
    row['state'] = ('rejected' if failures else 'expired' if price['state'] == 'stale' or
                    (row['compare_until'] and now >= row['compare_until']) else 'conditional' if gaps else 'eligible')
    return deepcopy(row)


def normalize(directions, party, design, price, intent, evidence, now):
    """Normalize a partitions.resolve tuple and a pure price result, without I/O.

    Extra evidence is ``{revision, seats?, boundaries?, regions?}``. Seats are
    ranking packets; boundaries are ``{direction, index, check}`` entries. The
    retained vector selects boundary/transfers inputs (without intent or clock)
    or a rest input. Unknown evidence remains conditional; no supplied rank,
    eligibility, fallback-closure or comfort score is accepted.
    """
    try:
        return _normalize(directions, party, design, price, intent, evidence, now)
    except (ranking.RankingError, quotes.QuoteError):
        raise
    except (KeyError, TypeError, ValueError, OverflowError, IndexError, StopIteration):
        raise ranking.RankingError('Invalid or out-of-scope class comparison evidence.') from None
