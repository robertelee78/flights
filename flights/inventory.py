"""Account for supplied airline searches without turning schedules into inventory.

Pure research calculation: no I/O, live observations, selection or approval.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import re

from flights.ledger import LedgerError, _identity as ledger_identity
from flights.quotes import QuoteError, evaluate as evaluate_quote
from flights.routes import RouteError, enumerate_routes


class InventoryError(ValueError):
    """A payload-free refusal suitable for the public operation boundary."""


_TOKEN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,47}')
_OUTCOMES = ('exhausted', 'no_match', 'not_on_sale', 'truncated', 'blocked',
             'failed', 'pending', 'cancelled', 'stale')
_MODES = ('business', 'first', 'first_business')


def _require(condition):
    if not condition:
        raise InventoryError('Invalid inventory input. Use the inventory contract; do not include private data.')


def _fields(value, required, optional=()):
    _require(type(value) is dict and set(required) <= value.keys() <= set(required) | set(optional))


def _token(value):
    _require(type(value) is str and _TOKEN.fullmatch(value) is not None)
    return value


def _number(value):
    _require(type(value) is int and 0 <= value <= 2**53 - 1)
    return value


def _items(value, limit=400):
    _require(type(value) is list and len(value) <= limit)
    return value


def _ids(value):
    result = [_token(v) for v in _items(value, 50)]
    _require(result and len(result) == len(set(result)))
    return sorted(result)


def _encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _key(prefix, value):
    return prefix + hashlib.sha256(_encoded(value).encode()).hexdigest()[:32]


def _physical(segment):
    key = [segment['operating'], segment['origin'], segment['destination'], segment['departure_utc']]
    # Match #23: an unresolved operating identity or clock is never a dedup key.
    return key if key[0] and key[3] else ['provisional', segment['id']]


def _graph(value):
    _fields(value, ('origin', 'destination', 'outbound', 'return_date', 'segments', 'through'))
    _items(value['segments'])
    _items(value['through'])
    # Resolve aliases consistently even when source observations arrive out of order.
    _require(all(type(s) is dict and 'id' in s for s in value['segments']))
    for segment in value['segments']:
        _token(segment['id'])
    return enumerate_routes(dict(value, segments=sorted(value['segments'], key=lambda s: s['id']),
                                 through=sorted(value['through'], key=_encoded)))


def sale_identity(offer, segments):
    """Return the reusable sale key and identity for a validated quote wrapper.

    ``segments`` is the #23 normalized segment index (mapping ID to segment).
    Prices, observation IDs and local ticket labels are revisions, not identity.
    """
    try:
        _fields(offer, ('quote', 'booking_classes', 'protected'))
        quote = offer['quote']
        # Validate before constructing or returning any supplied field.
        checked = evaluate_quote(quote, now=0)
        _require(type(offer['booking_classes']) is dict)
        _require(offer['protected'] is None or type(offer['protected']) is bool)
        positions, directions = {}, {}
        for direction in ('outbound', 'return'):
            if direction not in quote['directions']:
                continue
            directions[direction] = []
            for index, leg in enumerate(quote['directions'][direction]):
                ref = leg['id']
                _require(ref in segments and ref in offer['booking_classes'])
                booking = offer['booking_classes'][ref]
                if booking is not None:
                    _token(booking)
                segment = segments[ref]
                _require(leg['date'] == segment['date'])
                positions[ref] = [direction, index]
                directions[direction].append(dict(physical=_physical(segment), marketed=leg['flight'],
                                                  cabin=leg['cabin'], brand=leg['brand'], booking_class=booking))
        _require(set(offer['booking_classes']) == set(positions))
        tickets = [dict(seller=t['seller'], segments=[positions[s] for s in t['segments']], terms=t['terms'],
                        requires_login=t.get('requires_login', False)) for t in quote['tickets']]
        tickets.sort(key=_encoded)
        identity = dict(market=checked['market'], party=sorted(quote['party']), directions=directions,
                        tickets=tickets, protected=offer['protected'])
        return dict(sale_id=_key('sale-', identity), identity=identity)
    except (QuoteError, RouteError, LedgerError, KeyError, TypeError, ValueError, OverflowError):
        raise InventoryError('Invalid sale identity. Use the scoped inventory offer contract.') from None


def _scope(payload):
    graph = payload['graph']
    indexed = _graph(graph)
    segments = {s['id']: s for s in indexed['segments']}
    aliases = {o['id']: s['id'] for s in segments.values() for o in s['observations']}
    all_routes, outbound, inbound = {}, [], []

    def register(row, index):
        path = [index[s] for s in row['segments']]
        identity = dict(direction=row['direction'], physical=[_physical(s) for s in path])
        rid = _key('route-', identity)
        result = dict(row, route_id=rid)
        # An adjusted-date graph also contains flights from the seed date. Its
        # wrong-day rejection must not erase the eligible seed-date revision.
        previous = all_routes.get(rid)
        if previous is None or previous['state'] == 'rejected' or row['state'] != 'rejected':
            all_routes[rid] = result
        return all_routes[rid]

    for row in indexed['routes']:
        result = register(row, segments)
        if row['state'] != 'rejected':
            (outbound if row['direction'] == 'outbound' else inbound).append(result)
    extra = {}
    return_days = {graph['return_date']} if graph['return_date'] else set()
    for choice in _items(payload.get('return_choices', []), 40):
        _fields(choice, ('outbound', 'graph'))
        refs = _items(choice['outbound'], 2)
        _require(refs and all(type(r) is str and r in aliases for r in refs))
        matched = [r for r in outbound if r['segments'] == [aliases[s] for s in refs]]
        _require(len(matched) == 1 and graph['return_date'] is not None)
        other = choice['graph']
        result = _graph(other)
        _require(all(other[k] == graph[k] for k in ('origin', 'destination', 'outbound')))
        _require(other['return_date'] is not None)
        return_days.add(other['return_date'])
        other_index = {s['id']: s for s in result['segments']}
        # Segment labels are local immutable references, including across adjusted pairs.
        for ref, seg in other_index.items():
            if ref in segments:
                retained = segments[ref]
                _require(_physical(retained) == _physical(seg) and retained['date'] == seg['date'])
                known = {o['id']: o for o in retained['observations']}
                for observation in seg['observations']:
                    _require(known.setdefault(observation['id'], observation) == observation)
                retained['observations'] = [known[key] for key in sorted(known)]
                retained['marketed'] = sorted(set(retained['marketed']).union(seg['marketed']))
            else:
                segments[ref] = seg
        rows = []
        for row in result['routes']:
            if row['direction'] == 'return':
                registered = register(row, other_index)
                if row['state'] != 'rejected':
                    rows.append(registered)
        extra.setdefault(matched[0]['route_id'], []).append((other['return_date'], rows))
    hubs = set(_ids(payload['hubs'])) if payload['hubs'] else set()
    _require(all(re.fullmatch('[A-Z]{3}', hub) for hub in hubs))
    for row in all_routes.values():
        if len(row['segments']) == 2:
            hubs.add(segments[row['segments'][0]]['destination'])
    combinations = {}
    for out in outbound or [None]:
        choices = [(graph['return_date'], inbound)] if graph['return_date'] else [(None, [])]
        if out:
            choices += extra.get(out['route_id'], [])
        for day, returns in choices:
            for back in returns or [None]:
                routes = dict(outbound=out)
                if day:
                    routes['return'] = back
                paths = {d: r['route_id'] if r else None for d, r in routes.items()}
                pair = [graph['outbound']] + ([day] if day else [])
                combinations[_encoded([paths, pair])] = (routes, pair)
    return segments, all_routes, sorted(hubs), sorted(return_days), list(combinations.values())


def _branches(payload, segments, routes, hubs, return_days, combinations):
    sources = {}
    for source in _items(payload['sources'], 40):
        _fields(source, ('id', 'kind'))
        ref = _token(source['id'])
        _require(source['kind'] in ('schedule', 'discovery', 'airline') and ref not in sources)
        sources[ref] = source['kind']
    plans = {}
    directions = {'outbound', 'return'} if payload['graph']['return_date'] else {'outbound'}
    for plan in _items(payload['cabin_plans'], 20):
        _fields(plan, {'id'} | directions)
        _require(_token(plan['id']) not in plans)
        _require(all(plan[d] in _MODES for d in directions))
        plans[plan['id']] = {d: plan[d] for d in sorted(directions)}
    _require(plans)
    shapes = _items(payload['ticket_shapes'], 2)
    _require(shapes and len(shapes) == len(set(shapes)) and set(shapes) <= {'round_trip', 'directional'})
    _require(directions != {'outbound'} or shapes == ['directional'])
    branches = {}

    def add(data):
        data = dict(data, market=payload['market'], party=payload['party'],
                    origin=payload['graph']['origin'], destination=payload['graph']['destination'])
        branch_id = _key('branch-', data)
        _require(len(branches) < 2000 or branch_id in branches)
        # Reuse the ledger's exact task identity validator; no second queue schema.
        source = data.get('source')
        cabin = 'schedule'
        if data['kind'] == 'inventory':
            source = '.'.join(data['sellers'])
            if len(source) > 64:
                source = _key('sellers-', data['sellers'])
            modes = set(data['cabins'].values())
            cabin = next(iter(modes)) if len(modes) == 1 else 'first_business'
        identity = ledger_identity(dict(source=source, market=payload['market'], date_pair=data['date_pair'],
                                        journey_shape=data.get('ticket_shape', 'schedule'), party=payload['party'],
                                        cabin=cabin, query_variant=branch_id))
        branches[branch_id] = dict(data, branch_id=branch_id, task_identity=identity)

    days = [('outbound', payload['graph']['outbound'])] + [('return', d) for d in return_days]
    for source, kind in sorted(sources.items()):
        if kind == 'schedule':
            for direction, day in days:
                for hub in ['nonstop'] + hubs:
                    add(dict(kind='schedule', source=source, direction=direction, hub=hub, date_pair=[day]))
    sellers = sorted(s for s, kind in sources.items() if kind == 'airline')
    for paths, pair in combinations:
        for plan_id in sorted(plans):
            for shape in sorted(shapes):
                seller_groups = ((s,) for s in sellers) if shape == 'round_trip' else itertools.product(sellers, repeat=len(paths))
                for group in seller_groups:
                    add(dict(kind='inventory', sellers=list(group), ticket_shape=shape, cabin_plan=plan_id,
                             cabins=plans[plan_id], date_pair=pair,
                             routes={d: r['route_id'] if r else None for d, r in paths.items()}))
    holes = []
    if 'schedule' not in sources.values():
        holes.append('schedule-source-missing')
    if not sellers:
        holes.append('airline-seller-missing')
    if any(row['state'] == 'unresolved' for row in routes.values()):
        holes.append('unresolved-route-evidence')
    return branches, sources, holes


def _observations(values, branches, frozen_at, now):
    latest, seen = {}, {}
    for obs in _items(values, 4000):
        _fields(obs, ('branch_id', 'revision', 'outcome', 'observed_at', 'valid_until', 'evidence', 'confirmed'),
                ('pagination_end', 'party_confirmed', 'returns_complete', 'offers'))
        ref = obs['branch_id']
        _require(type(ref) is str and ref in branches)
        _require(_number(obs['revision']) > 0 and obs['outcome'] in _OUTCOMES)
        _require(frozen_at <= _number(obs['observed_at']) <= now)
        _require(_number(obs['valid_until']) >= obs['observed_at'])
        _ids(obs['evidence'])
        for flag in ('confirmed', 'pagination_end', 'party_confirmed', 'returns_complete'):
            _require(type(obs.get(flag, False)) is bool)
        _items(obs.get('offers', []), 100)
        identity = ref, obs['revision']
        if identity in seen:
            _require(seen[identity] == obs)
        seen[identity] = obs
        if ref not in latest or obs['revision'] > latest[ref]['revision']:
            latest[ref] = obs
    return latest


def _sale(offer, branch, segments, routes, payload, obs):
    identity = sale_identity(offer, segments)
    quote = offer['quote']
    result = evaluate_quote(quote, now=payload['now'])
    expected = {d: routes[r]['segments'] if r else [] for d, r in branch['routes'].items()}
    _require(set(quote['directions']) == set(expected))
    def physical(refs):
        return [_physical(segments[ref]) for ref in refs]
    _require(all(physical(s['id'] for s in quote['directions'][d]) == physical(expected[d]) for d in expected))
    _require(quote['market'] == payload['market'])
    _require(all(payload['frozen_at'] <= t['observed_at'] <= obs['observed_at'] for t in quote['tickets']))
    tickets = quote['tickets']
    if branch['ticket_shape'] == 'round_trip':
        _require(len(tickets) == 1 and tickets[0]['seller'] == branch['sellers'][0])
    else:
        _require(len(tickets) == len(expected))
        for direction, seller in zip(('outbound', 'return'), branch['sellers']):
            matches = [t for t in tickets if physical(t['segments']) == physical(expected[direction])]
            _require(len(matches) == 1 and matches[0]['seller'] == seller)
    hard, gaps = [], list(result['reasons'])
    if not obs['confirmed'] or not obs.get('party_confirmed'):
        gaps.append('seller_scope_unconfirmed')
    if sorted(quote['party']) != payload['party']:
        gaps.append('insufficient_party_inventory')
    for direction, legs in quote['directions'].items():
        for leg in legs:
            segment = segments[leg['id']]
            if leg['flight'] != segment['operating'] and leg['flight'] not in segment['marketed']:
                gaps.append('marketed_flight_unverified')
        cabins = [s['cabin'] for s in legs]
        if any(c not in ('first', 'business', 'unknown') for c in cabins):
            hard.append('below_cabin_floor')
        if 'unknown' in cabins:
            gaps.append('sold_cabin_unknown')
        mode = branch['cabins'][direction]
        if (mode == 'business' and any(c == 'first' for c in cabins)
                or mode == 'first' and any(c == 'business' for c in cabins)
                or mode == 'first_business' and 'first' not in cabins and 'unknown' not in cabins):
            hard.append('unapproved_cabin_substitution')
    if offer['protected'] is False:
        hard.append('unprotected_direction')
    elif offer['protected'] is None:
        gaps.append('protection_unknown')
    if any(r and routes[r]['state'] == 'unresolved' for r in branch['routes'].values()):
        gaps.append('unresolved_route')
    # A known cabin veto is a disposition, not a missing fare read.
    if hard and 'cabin_or_brand_gap' in gaps and all(s['brand'] != 'unknown' for legs in quote['directions'].values() for s in legs):
        gaps.remove('cabin_or_brand_gap')
    gaps = sorted(set(gaps))
    state = 'rejected' if hard else 'stale' if result['state'] == 'stale' else 'unresolved' if gaps else 'verified'
    return dict(identity, branch_id=branch['branch_id'], observation_revision=obs['revision'],
                state=state, reasons=sorted(set(hard + gaps)), gaps=gaps, quote=result,
                transfer='not_checked', seating='not_checked',
                total_minor=result['total_minor'] if state == 'verified' else None)


def evaluate(payload):
    """Evaluate a frozen supplied scope; return JSON-ready receipt and missing work."""
    try:
        return _evaluate(payload)
    except InventoryError:
        raise
    except (QuoteError, RouteError, LedgerError, KeyError, TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
        raise InventoryError('Invalid inventory input. Use the inventory contract; do not include private data.') from None


def _evaluate(payload):
    _fields(payload, ('graph', 'party', 'market', 'now', 'frozen_at', 'hubs', 'sources',
                      'cabin_plans', 'ticket_shapes', 'observations'), ('return_choices', 'discovery'))
    _require(len(_encoded(payload)) <= 1_048_576)
    party = _ids(payload['party'])
    _token(payload['market'])
    _require(_number(payload['frozen_at']) <= _number(payload['now']))
    _items(payload['hubs'], 40)
    payload = dict(payload, party=party)
    segments, routes, hubs, return_days, combinations = _scope(payload)
    branches, sources, holes = _branches(payload, segments, routes, hubs, return_days, combinations)
    # Seller observations keep their original IDs, including fee and ticket
    # references. Resolve those IDs only at the physical-flight join.
    by_observation, marketed = {}, {}
    for segment in segments.values():
        key = tuple(_physical(segment))
        numbers = marketed.setdefault(key, set())
        numbers.update(segment['marketed'])
        indexed = dict(segment, marketed=numbers)
        for observation in segment['observations']:
            existing = by_observation.setdefault(observation['id'], indexed)
            _require(_physical(existing) == _physical(segment))
    observations = _observations(payload['observations'], branches, payload['frozen_at'], payload['now'])
    discovery = {}
    for lead in _items(payload.get('discovery', []), 40):
        _fields(lead, ('source', 'outcome', 'observed_at', 'evidence'))
        source = _token(lead['source'])
        _require(source in sources and sources[source] == 'discovery' and source not in discovery)
        _require(lead['outcome'] in _OUTCOMES and _number(lead['observed_at']) <= payload['now'])
        discovery[source] = dict(lead, evidence=_ids(lead['evidence']))
    discovery = [discovery.get(source, dict(source=source, outcome='pending', observed_at=None, evidence=[]))
                 for source, kind in sorted(sources.items()) if kind == 'discovery']
    rows, sales = [], []
    for branch_id, branch in sorted(branches.items()):
        obs = observations.get(branch_id)
        outcome, reasons, offered = 'pending', [], []
        if obs:
            outcome = obs['outcome']
            if obs['valid_until'] <= payload['now']:
                outcome = 'stale'
            if outcome in ('exhausted', 'no_match'):
                if not obs['confirmed']:
                    reasons.append('unconfirmed_closure')
                if not obs.get('pagination_end', False):
                    reasons.append('pagination_incomplete')
                if branch['kind'] == 'inventory':
                    if not obs.get('party_confirmed', False):
                        reasons.append('party_inventory_unverified')
                    if not obs.get('returns_complete', False):
                        reasons.append('conditional_returns_incomplete')
            if branch['kind'] == 'schedule':
                _require(not obs.get('offers'))
                if outcome == 'no_match':
                    for route in routes.values():
                        if route['state'] == 'rejected' or route['direction'] != branch['direction']:
                            continue
                        path = [segments[s] for s in route['segments']]
                        hub = path[0]['destination'] if len(path) == 2 else 'nonstop'
                        if hub == branch['hub'] and path[0]['date'] == branch['date_pair'][0]:
                            reasons.append('conflicting_schedule_no_match')
                            break
            else:
                if obs['outcome'] == 'no_match':
                    _require(not obs.get('offers'))
                for offer in obs.get('offers', []):
                    row = _sale(offer, branch, by_observation, routes, payload, obs)
                    if outcome in ('stale', 'failed', 'blocked', 'cancelled', 'not_on_sale', 'pending'):
                        row = dict(row, state='stale' if outcome != 'pending' else 'unresolved', total_minor=None,
                                   reasons=sorted(set(row['reasons'] + ['search_' + outcome])))
                    offered.append(row)
                    reasons += row['gaps']
                if outcome == 'exhausted' and not offered:
                    reasons.append('empty_exhaustion_without_no_match')
        closed = outcome in ('exhausted', 'no_match') and not reasons
        rows.append(dict(branch, outcome=outcome, closed=closed, reasons=sorted(set(reasons)),
                         observed_at=obs['observed_at'] if obs else None,
                         evidence=sorted(obs['evidence']) if obs else [], result_count=len(offered)))
        sales += offered
    # Same sale can recur on a resumed page. Retain distinct evidence/price revisions.
    sales = list({_encoded(row): row for row in sales}.values())
    sales.sort(key=lambda row: (row['sale_id'], row['branch_id'], row['observation_revision'], _encoded(row)))
    missing = [row['branch_id'] for row in rows if not row['closed']]
    closed = len(rows) - len(missing)
    counts = {outcome: sum(r['outcome'] == outcome for r in rows) for outcome in _OUTCOMES}
    complete = bool(rows) and not missing and not holes
    coverage = dict(complete=complete, total=len(rows), closed=closed, missing=len(missing), counts=counts,
                    denominator_id=_key('scope-', [payload['frozen_at'], [r['branch_id'] for r in rows]]),
                    branch_ids=[row['branch_id'] for row in rows], missing_branch_ids=missing,
                    known_holes=holes, frozen_at=payload['frozen_at'], as_of=payload['now'],
                    sources=[dict(id=s, kind=k) for s, k in sorted(sources.items())], hubs=hubs,
                    statement='complete within listed sources and scope' if complete else 'partial within listed sources and scope',
                    authority='supplied-only', discovery=discovery)
    verified = sum(s['state'] == 'verified' for s in sales)
    return dict(state='ok' if complete else 'blocked' if rows and all(r['outcome'] == 'blocked' for r in rows) else 'partial',
                result='matches' if verified else 'no_match' if complete else 'unresolved',
                coverage=coverage, branches=rows, sales=sales,
                resume=[dict(branch_id=r['branch_id'], identity=r['task_identity']) for r in rows if not r['closed']],
                routes=sorted(routes.values(), key=lambda r: r['route_id']),
                segments=sorted(segments.values(), key=lambda s: s['id']),
                verified=verified, unresolved=len(missing) + len(holes),
                unresolved_sales=sum(s['state'] in ('unresolved', 'stale') for s in sales),
                conditional=sum(s['state'] == 'unresolved' for s in sales), suppressed=0,
                research_only=True, live_verified=False)
