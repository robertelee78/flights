"""Research-only party proposals for one ticket. Never reserve, assign or accept."""
from __future__ import annotations

import hashlib
import json

from flights import intent, layout, quotes, seat_fit, seat_rights


class SeatError(ValueError):
    pass


STATES = ('fit-verified', 'layout-capable', 'needs-acceptance', 'conditional', 'rejected')


def _rules(leg, survey, ages, now):
    if survey is None:
        return ['operator-rules-missing']
    quotes._fields(survey, ('operator', 'flight_revision', 'equipment_revision', 'configuration', 'date',
                            'ages', 'locator', 'observed_at', 'valid_until', 'complete'))
    quotes._token(survey['locator'])
    if type(survey['complete']) is not bool or not isinstance(survey['ages'], dict):
        raise SeatError('Supply the dated operator rule check for this party.')
    for age in survey['ages'].values():
        quotes._count(age)
    observed = quotes._count(survey['observed_at'])
    expiry = quotes._count(survey['valid_until'])
    if not observed <= now < expiry:
        return ['operator-rules-stale']
    if (not survey['complete'] or survey['ages'] != ages or survey['operator'] != leg['operating'][:2]
            or any(survey[key] != leg[key] for key in ('date','configuration','flight_revision','equipment_revision'))):
        return ['operator-rules-unverified']
    return []


def _proposal(candidate, leg, rights, patterns, currency, context):
    assignment = candidate['assignment']
    cost = seat_rights.price(assignment, rights['seats'], currency)
    statuses = {traveler: rights['seats'].get(seat, {}).get('status', 'unknown')
                for traveler, seat in assignment.items()}
    drawbacks = list(candidate['drawbacks'])
    if cost['total_minor'] is None or 'unknown' in statuses.values():
        state = 'conditional'
    elif candidate['pattern'] not in patterns:
        state = 'needs-acceptance'
        drawbacks.append('alternative-arrangement-needs-traveler-acceptance')
    elif cost['selectable']:
        state = 'fit-verified'
    elif 'locked' in statuses.values():
        state = 'layout-capable'
        drawbacks.append('locked-until-purchase-seats-unverified')
    else:
        state = 'conditional'
    key = [context['ticket'], context['market'], context['access'], leg['operating'], leg['date'],
           leg['segment'], leg['flight_revision'], leg['configuration'], leg['equipment_revision'],
           leg['seller'], leg['product'], rights['map_revision'], assignment, cost, statuses]
    ref = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:24]
    return dict(id=ref, assignment=assignment, statuses=statuses, pattern=candidate['pattern'], state=state,
                drawbacks=sorted(set(drawbacks)), pricing=cost)


def _assess(leg, direction, party, resolved, data, context, now):
    ref = leg['segment']
    result = {k: leg[k] for k in ('segment','operating','marketed','date','flight_revision','equipment_revision',
                                  'configuration','seller','product','evidence','plan_evidence')}
    result.update(direction=direction, state='conditional', proposals=[], gaps=[], rejections=[])
    if leg['state'] != 'eligible':
        key = 'rejections' if leg['state'] == 'rejected' else 'gaps'
        result[key] = leg['reasons']
        result['state'] = leg['state']
        return result
    request = resolved['request']
    rules = resolved['effective_policy'][direction]
    segment = next(s for s in data['layout']['segments'] if s['id'] == ref)
    start = request['origin' if direction == 'outbound' else 'destination']
    position = int(segment['origin'] != start)
    first_required = rules['cabin_floor'] == 'first' or any(
        rule['direction'] == direction and rule['segment'] == position and rule['cabin'] == 'first'
        for rule in request.get('cabin_floor_by_segment', ()))
    if ((first_required and leg['sold']['cabin'] != 'first')
            or (leg['sold']['blocked_middle'] and not rules['blocked_middle_business'])):
        result.update(state='rejected', rejections=['cabin-policy'])
        return result
    ages = {member['traveler_ref']: member['age_' + direction] for member in party}
    relationships = [r for r in request.get('seating_relationships', []) if ages[r['child']] < 18]
    survey = data['rules'].get(ref)
    gaps = _rules(leg, survey, ages, now)
    if gaps:
        result['gaps'] = gaps
        return result
    currency = request['currency']
    rights = seat_rights.resolve(leg, context, data['rights'].get(ref, []), now, currency)
    result.update(operator_rules=survey['locator'], rights_source=rights['locator'], observed_at=rights['observed_at'],
                  map_revision=rights['map_revision'], rules_expire_at=survey['valid_until'])
    patterns = rules['seat_groups']
    options = seat_fit.solve(leg, ages, relationships, patterns, rights['seats'])
    result['gaps'] = sorted(set(rights['gaps'] + options['gaps']))
    result['rejections'] = options['rejections']
    proposals = [_proposal(choice, leg, rights, patterns, currency, context) for choice in options['proposals']]
    proposals.sort(key=lambda p: (STATES.index(p['state']),
                                  patterns.index(p['pattern']) if p['pattern'] in patterns else len(patterns),
                                  p['pricing']['total_minor'] is None, p['pricing']['total_minor'] or 0))
    if proposals and not proposals[0]['pricing']['selectable']:
        fallback = next((p for p in proposals if p['pricing']['selectable']
                         and p['pricing']['total_minor'] is not None), None)
        if fallback:
            proposals.remove(fallback)
            proposals.insert(1, fallback)
    result['proposals'] = proposals[:2]
    if proposals:
        result['state'] = proposals[0]['state']
        if len(proposals) == 1:
            result['alternate'] = 'no-other-supported-arrangement'
    elif not result['gaps']:
        result['state'] = 'rejected'
        result['rejections'] = sorted(set(result['rejections'] + ['no-permitted-arrangement']))
    return result


def evaluate(data):
    """Recompute from the raw layout and intent; an asserted eligibility flag is not a capability."""
    try:
        quotes._fields(data, ('intent','layout','directions','rules','rights'))
        resolved = intent.resolve(data['intent'])
        if resolved['issues']:
            return dict(status='needs_input', issues=resolved['issues'], legs=[])
        evaluated = layout.evaluate(data['layout'])
        now = data['layout']['now']
        context = data['layout']['context']
        request = resolved['request']
        party = request['party']
        if (sorted(context['party']) != sorted(p['traveler_ref'] for p in party)
                or request['point_of_sale'] != context['market']):
            raise SeatError('Ticket party or market differs from the request.')
        ids = {leg['segment'] for leg in evaluated['legs']}
        if (not all(isinstance(data[k], dict) and data[k].keys() <= ids for k in ('directions','rules','rights'))
                or data['directions'].keys() != ids
                or not all(d == 'outbound' or (d == 'return' and request['trip_type'] == 'round_trip')
                           for d in data['directions'].values())):
            raise SeatError('Use canonical flight IDs and cover each flight direction exactly once.')
        legs = [_assess(leg, data['directions'][leg['segment']], party, resolved, data, context, now)
                for leg in evaluated['legs']]
        state = max((leg['state'] for leg in legs), key=STATES.index)
        total = None
        if state in ('fit-verified', 'layout-capable'):
            total = quotes._count(sum(leg['proposals'][0]['pricing']['total_minor'] for leg in legs))
        result = dict(state=state, legs=legs, ticket=context['ticket'], party=sorted(context['party']),
                      seller=context['seller'], market=context['market'], currency=request['currency'],
                      seat_fees_minor=total, policy_revision=resolved['policy']['revision'], evaluated_at=now,
                      inventory='not-checked', authority='proposals-only')
        if len(json.dumps(result)) > 240000:
            raise SeatError('Seat proposals exceed the host limit. Check each operating flight separately.')
        return result
    except (intent.IntentError, layout.LayoutError, quotes.QuoteError, seat_fit.FitError, seat_rights.RightsError) as exc:
        raise SeatError(str(exc)) from None
