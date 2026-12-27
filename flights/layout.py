"""Resolve supplied dated cabin and seat-plan evidence; never read or select seats."""
from __future__ import annotations

from datetime import date
import json
import re

from flights.quotes import Fact, QuoteError, Scope
from flights.routes import RouteError, _index


class LayoutError(ValueError):
    """Malformed sanitized input; errors never include supplied values."""


def _require(condition, message='Invalid layout input. Use the documented layout contract.'):
    if not condition:
        raise LayoutError(message)


def _fields(value, required, optional=()):
    _require(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
             'Missing or unsupported layout fields.')


def _code(value):
    _require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value) is not None,
             'Use opaque codes, not URLs, page text or identifying values.')
    return value


def _number(value, maximum=2**53-1):
    _require(type(value) is int and 0 <= value <= maximum, 'Expected a nonnegative whole number.')
    return value


def _items(value, maximum):
    _require(isinstance(value, list) and len(value) <= maximum, 'Expected a bounded list.')
    return value


def _ids(value, maximum=400):
    values = [_code(item) for item in _items(value, maximum)]
    _require(len(values) == len(set(values)), 'References must be distinct.')
    return values


def _day(value):
    try:
        _require(isinstance(value, str) and date.fromisoformat(value).isoformat() == value)
    except (ValueError, TypeError):
        raise LayoutError('Expected a local date in YYYY-MM-DD form.') from None


def _fingerprint(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def _geometry(value):
    _fields(value, {'rows'}, {'edges', 'restrictions', 'markers', 'orientations'})
    seats, rows, row_keys = {}, [], set()
    for row in _items(value['rows'], 150):
        _fields(row, {'number', 'cabin', 'blocks'})
        _require(type(row['number']) is int and 1 <= row['number'] <= 999)
        _require(row['cabin'] in ('first', 'business', 'premium_economy', 'economy'))
        _require(row['number'] not in row_keys, 'A row number cannot occur twice.')
        row_keys.add(row['number'])
        blocks = _items(row['blocks'], 6)
        _require(blocks, 'A seat row must contain a block.')
        for block, values in enumerate(blocks):
            labels = _ids(values, 12)
            _require(labels, 'A seat block cannot be empty.')
            for position, label in enumerate(labels):
                _require(label not in seats, 'A seat cannot occur twice.')
                seats[label] = dict(id=label, row=row['number'], cabin=row['cabin'], block=block, position=position)
        rows.append(row)
    _require(seats and len(seats) <= 1000, 'Provide a nonempty bounded seat geometry.')
    orientations = value.get('orientations', {})
    _require(isinstance(orientations, dict) and orientations.keys() <= seats.keys())
    for seat, orientation in orientations.items():
        _require(orientation in ('forward', 'rear', 'angled', 'unknown'))
        seats[seat]['orientation'] = orientation
    edges, keys = [], set()
    for edge in _items(value.get('edges', []), 8000):
        _fields(edge, {'from', 'to', 'kind', 'value'})
        _require(isinstance(edge['from'], str) and isinstance(edge['to'], str)
                 and edge['from'] in seats and edge['to'] in seats and edge['from'] != edge['to'])
        _require(edge['kind'] in ('adjacency', 'aisle_separation', 'orientation', 'partition',
                                  'companion_eligibility', 'row_alignment'))
        _require(type(edge['value']) is bool or isinstance(edge['value'], str))
        if isinstance(edge['value'], str):
            _code(edge['value'])
        if edge['kind'] != 'orientation' and edge['from'] > edge['to']:
            edge = dict(edge, **{'from': edge['to'], 'to': edge['from']})
        key = (edge['from'], edge['to'], edge['kind'])
        _require(key not in keys, 'A labeled edge cannot occur twice.')
        keys.add(key)
        edges.append(edge)
    restrictions = []
    restriction_ids = set()
    for rule in _items(value.get('restrictions', []), 2000):
        _fields(rule, {'id', 'kind', 'seats', 'value', 'unit'})
        for name in ('id', 'kind', 'unit'):
            _code(rule[name])
        _require(rule['id'] not in restriction_ids, 'Restriction IDs must be distinct.')
        restriction_ids.add(rule['id'])
        refs = _ids(rule['seats'], 1000)
        _require(refs and set(refs) <= seats.keys())
        _require(type(rule['value']) in (int, bool) or isinstance(rule['value'], str))
        if type(rule['value']) is int:
            _number(rule['value'])
        elif isinstance(rule['value'], str):
            _code(rule['value'])
        restrictions.append(dict(rule, seats=sorted(refs)))
    markers = sorted(_ids(value.get('markers', []), 32))
    return dict(rows=sorted(rows, key=lambda row: row['number']), nodes=sorted(seats.values(), key=lambda seat: seat['id']),
                edges=sorted(edges, key=_fingerprint), restrictions=sorted(restrictions, key=_fingerprint), markers=markers)


def _features(value):
    _fields(value, set(), {'product_name', 'seat_type', 'direct_aisle_access', 'privacy_door',
                         'connectivity', 'bed_length', 'pitch', 'width', 'limitations'})
    for name, feature in value.items():
        if name in ('direct_aisle_access', 'privacy_door'):
            _require(type(feature) is bool)
        elif name in ('bed_length', 'pitch', 'width'):
            _fields(feature, {'value', 'unit'})
            _require(feature['unit'] == 'mm' and type(feature['value']) is int and 0 < feature['value'] <= 10000,
                     'Seat measurements require positive integer millimeters.')
        elif name == 'seat_type':
            _require(feature in ('standard', 'recliner', 'angled_flat', 'lie_flat', 'suite'))
        elif name == 'limitations':
            _ids(feature, 32)
        else:
            _code(feature)


def _aircraft(value, with_geometry=False):
    _fields(value, {'family', 'subtype', 'configuration'} | ({'geometry'} if with_geometry else set()))
    for name in ('family', 'subtype', 'configuration'):
        if value[name] is not None:
            _code(value[name])
    if with_geometry:
        return _geometry(value['geometry'])


def _cabin(value):
    _fields(value, {'cabin', 'booking_class', 'brand', 'product_name', 'seat_type', 'blocked_middle',
                    'first_kind', 'boarding', 'baggage'})
    _require(value['cabin'] in ('first', 'business', 'premium_economy', 'economy', 'unknown'))
    _require(value['first_kind'] in (None, 'international', 'domestic', 'unknown'))
    _require(value['seat_type'] in (None, 'standard', 'recliner', 'angled_flat', 'lie_flat', 'suite'))
    _require(value['blocked_middle'] is None or type(value['blocked_middle']) is bool)
    for name in ('booking_class', 'brand', 'product_name', 'boarding', 'baggage'):
        if value[name] is not None:
            _code(value[name])
    if value['blocked_middle']:
        _require(value['cabin'] == 'business' and value['seat_type'] == 'standard',
                 'Blocked-middle business must describe a standard seat, not a bed.')
    _require(value['cabin'] == 'first' or value['first_kind'] is None)


def _stamp(value, now):
    _number(value['observed_at'])
    _require(value['observed_at'] <= now, 'An observation cannot follow the evaluation clock.')
    if value.get('valid_until') is not None:
        _number(value['valid_until'])
        _require(value['valid_until'] >= value['observed_at'], 'Validity cannot precede observation.')
    return value.get('valid_until') is not None and now >= value['valid_until']


def _plan(value, now):
    _fields(value, {'id', 'operator', 'family', 'subtype', 'configuration', 'geometry', 'features',
                    'source_kind', 'locator', 'observed_at', 'confidence'}, {'valid_until'})
    for name in ('id', 'operator', 'family', 'subtype', 'configuration', 'locator'):
        _code(value[name])
    _require(re.fullmatch('[A-Z0-9]{2}', value['operator']) is not None)
    _require(value['source_kind'] in ('operator', 'reference'))
    _require(value['confidence'] in ('confirmed', 'inferred', 'unknown', 'conflicting'))
    _fields(value['features'], set(), {'first', 'business', 'premium_economy', 'economy'})
    for features in value['features'].values():
        _features(features)
        _require(not (features.get('seat_type') in ('standard', 'recliner') and 'bed_length' in features),
                 'A non-bed seat cannot claim a bed length.')
    geometry = _geometry(value['geometry'])
    return geometry, _stamp(value, now)


def _observation(value, context, segments, aliases, now):
    _fields(value, {'id', 'kind', 'segment', 'value', 'unit', 'source_kind', 'locator', 'observed_at',
                    'scope', 'confidence'}, {'valid_until', 'reason'})
    for name in ('id', 'segment', 'source_kind', 'locator'):
        _code(value[name])
    _require(value['kind'] in ('cabin', 'equipment', 'seat_map'))
    _require(value['segment'] in aliases, 'Observation refers to an unknown segment.')
    segment = aliases[value['segment']]
    raw = value['scope']
    _fields(raw, {'ticket', 'segments', 'party', 'market', 'access', 'travel_date', 'seller', 'product',
                 'flight_revision', 'equipment_revision'})
    scoped_segments = _ids(raw['segments'])
    _require(len(scoped_segments) == 1 and scoped_segments[0] in aliases)
    party = _ids(raw['party'], 32)
    for name in ('ticket', 'seller', 'product', 'market'):
        if raw[name] is not None:
            _code(raw[name])
    for name in ('access', 'flight_revision', 'equipment_revision'):
        _code(raw[name])
    _day(raw['travel_date'])
    units = {'cabin': 'cabin', 'equipment': 'aircraft', 'seat_map': 'seat_graph'}
    _require(value['unit'] == units[value['kind']], 'Layout fact has the wrong unit.')
    if 'reason' in value:
        _code(value['reason'])
    try:
        Fact(value['value'], value['unit'], value['source_kind'], value['locator'], value['observed_at'],
             Scope(raw['ticket'], tuple(scoped_segments), tuple(party), raw['market'], raw['access'], raw['travel_date']),
             value['confidence'], value.get('valid_until'), value.get('reason'))
    except QuoteError:
        raise LayoutError('Invalid typed layout fact.') from None
    _stamp(value, now)
    evaluated = value
    if value['value'] is None:
        _require(value['confidence'] in ('unknown', 'conflicting'))
    elif value['kind'] == 'cabin':
        _cabin(value['value'])
    else:
        geometry = _aircraft(value['value'], value['kind'] == 'seat_map')
        if geometry is not None:
            evaluated = dict(value, value=dict(value['value'], geometry=geometry))
    reason = None
    if segment not in context['products']:
        reason = 'outside-journey'
    elif aliases[scoped_segments[0]] != segment or raw['travel_date'] != segments[segment]['date']:
        reason = 'scope-mismatch'
    elif raw['flight_revision'] != context['flight_revisions'][segment]:
        reason = 'flight-revised'
    elif raw['equipment_revision'] != context['equipment_revisions'][segment]:
        reason = 'equipment-revised'
    else:
        scoped_sale = (raw['ticket'] == context['ticket'] and raw['seller'] == context['seller']
                       and raw['product'] == context['products'][segment] and set(party) == set(context['party'])
                       and raw['market'] == context['market'] and raw['access'] == context['access'])
        physical = (value['kind'] != 'cabin' and raw['ticket'] is None and raw['seller'] is None
                    and raw['product'] is None and raw['market'] is None and not party and raw['access'] == 'public')
        if not scoped_sale and not physical:
            reason = 'sale-scope-mismatch'
    allowed = {'cabin': {'seller'}, 'equipment': {'seller', 'operator'}, 'seat_map': {'seller', 'operator'}}
    if reason is None and value['source_kind'] not in allowed[value['kind']]:
        reason = 'non-authoritative-source'
    return segment, reason, evaluated


def _latest(observations, aliases, now):
    """Replace only older observations of the same authority and exact scope."""
    groups = {}
    for observation in observations:
        scope = dict(observation['scope'], party=sorted(observation['scope']['party']),
                     segments=[aliases[ref] for ref in observation['scope']['segments']])
        key = (observation['kind'], observation['source_kind'], _fingerprint(scope))
        groups.setdefault(key, []).append(observation)
    current, unused = [], []
    for group in groups.values():
        newest = max(item['observed_at'] for item in group)
        for item in group:
            if item['observed_at'] != newest:
                unused.append(dict(id=item['id'], reason='superseded'))
            elif item.get('valid_until') is not None and now >= item['valid_until']:
                unused.append(dict(id=item['id'], reason='expired'))
            else:
                current.append(item)
    return sorted(current, key=lambda item: item['id']), unused


def _resolved(observations):
    if not observations:
        return None, False
    if any(item['confidence'] == 'conflicting' for item in observations):
        return None, True
    usable = [item for item in observations if item['value'] is not None
              and item['confidence'] in ('confirmed', 'inferred')]
    if observations[0]['kind'] == 'equipment':
        aircraft, confirmed = {}, {}
        for item in usable:
            for name, value in item['value'].items():
                if value is not None:
                    if name in aircraft and aircraft[name] != value:
                        return None, True
                    aircraft[name] = value
                    if item['confidence'] == 'confirmed':
                        confirmed[name] = value
        if any(item['confidence'] == 'confirmed' for item in usable):
            return {name: confirmed.get(name) for name in ('family', 'subtype', 'configuration')}, False
        return None, False
    if len({_fingerprint(item['value']) for item in usable}) > 1:
        return None, True
    confirmed = [item['value'] for item in usable if item['confidence'] == 'confirmed']
    return (confirmed[0] if confirmed else None), False


def _compatible(plan, aircraft):
    return all(aircraft[name] is None or aircraft[name] == plan[name]
               for name in ('family', 'subtype', 'configuration'))


def _matches(reference, observed):
    if reference['rows'] != observed['rows'] or not set(observed['markers']) <= set(reference['markers']):
        return False
    edges = {(edge['from'], edge['to'], edge['kind']): edge['value'] for edge in reference['edges']}
    if any((edge['from'], edge['to'], edge['kind']) in edges
           and edges[edge['from'], edge['to'], edge['kind']] != edge['value'] for edge in observed['edges']):
        return False
    rules = {rule['id']: rule for rule in reference['restrictions']}
    if any(rule['id'] in rules and rule != rules[rule['id']] for rule in observed['restrictions']):
        return False
    orientations = {seat['id']: seat.get('orientation') for seat in reference['nodes']}
    return all(seat.get('orientation') in (None, 'unknown') or orientations[seat['id']] in (None, 'unknown')
               or seat['orientation'] == orientations[seat['id']] for seat in observed['nodes'])


def _graph(reference, observed):
    nodes = {seat['id']: dict(seat) for seat in reference['nodes']}
    for seat in observed['nodes']:
        for name, value in seat.items():
            if name != 'orientation' or value != 'unknown' or name not in nodes[seat['id']]:
                nodes[seat['id']][name] = value
    # Keep independently scoped restrictions rather than silently replacing a rule by ID.
    def union(name):
        values = {_fingerprint(item): item for item in reference[name] + observed[name]}
        return [values[key] for key in sorted(values)]
    return dict(rows=reference['rows'], nodes=list(nodes.values()), edges=union('edges'),
                restrictions=union('restrictions'), markers=sorted(set(reference['markers']) | set(observed['markers'])))


def evaluate(payload):
    """Evaluate the entire ordered journey at an explicit epoch-second clock; no I/O."""
    _fields(payload, {'segments', 'journey', 'context', 'observations', 'plans', 'now'})
    now = _number(payload['now'])
    _items(payload['segments'], 400)
    try:
        aliases, segments, _ = _index(payload['segments'])
    except RouteError:
        raise LayoutError('Invalid route segment. Use the exact routes segment contract.') from None
    journey = _ids(payload['journey'], 12)
    _require(journey and all(ref in aliases for ref in journey), 'Provide an ordered journey of known segment IDs.')
    journey = [aliases[ref] for ref in journey]
    _require(len(set(journey)) == len(journey), 'A physical flight cannot occur twice in the journey.')
    context = payload['context']
    _fields(context, {'seller', 'ticket', 'party', 'market', 'access', 'products', 'flight_revisions', 'equipment_revisions'})
    for name in ('seller', 'ticket', 'market', 'access'):
        _code(context[name])
    _require(context['access'] in ('public', 'sanitized'), 'Only supplied public or sanitized observations are supported.')
    _require(_ids(context['party'], 32), 'Provide the whole passenger group as opaque references.')
    for name in ('products', 'flight_revisions', 'equipment_revisions'):
        _require(isinstance(context[name], dict) and set(context[name]) == set(journey),
                 'Products and revisions must cover the canonical journey segments exactly.')
        for value in context[name].values():
            _code(value)
    plans, geometries = {}, {}
    for plan in _items(payload['plans'], 64):
        geometry, expired = _plan(plan, now)
        _require(plan['id'] not in plans, 'Reference plan IDs must be distinct.')
        plans[plan['id']] = (plan, expired)
        geometries[plan['id']] = geometry
    observations, unused, seen = {ref: [] for ref in journey}, [], set()
    for observation in _items(payload['observations'], 1200):
        segment, reason, evaluated = _observation(observation, context, segments, aliases, now)
        _require(observation['id'] not in seen, 'Observation IDs must be distinct.')
        seen.add(observation['id'])
        if reason:
            unused.append(dict(id=observation['id'], reason=reason))
        else:
            observations[segment].append(evaluated)
    legs = []
    for ref in journey:
        segment = segments[ref]
        current, superseded = _latest(observations[ref], aliases, now)
        unused.extend(superseded)
        grouped = {kind: [item for item in current if item['kind'] == kind] for kind in ('cabin', 'equipment', 'seat_map')}
        sold, cabin_conflict = _resolved(grouped['cabin'])
        equipment, equipment_conflict = _resolved(grouped['equipment'])
        seat_map, map_conflict = _resolved(grouped['seat_map'])
        reasons = []
        cabin_state = 'passes'
        if sold and sold['cabin'] in ('economy', 'premium_economy'):
            cabin_state = 'rejected'
            reasons.append('cabin-below-business')
        elif cabin_conflict or not sold or sold['cabin'] == 'unknown':
            cabin_state = 'conditional'
            reasons.append('cabin-conflicting' if cabin_conflict else 'sold-cabin-unverified')
        elif sold['blocked_middle'] and (sold['boarding'] is None or sold['baggage'] is None):
            cabin_state = 'conditional'
            reasons.append('blocked-middle-benefits-unverified')
        operator = segment['operating'][:2] if segment['operating'] else None
        if operator is None or not segment['departure'] or segment['conflicts']:
            reasons.append('operating-flight-unresolved')
        possible = [plan for plan, expired in plans.values() if not expired and plan['confidence'] == 'confirmed'
                    and plan['operator'] == operator and (equipment is None or _compatible(plan, equipment))]
        alternatives = []
        observed_geometry = seat_map['geometry'] if seat_map else None
        if seat_map:
            alternatives = [plan for plan in possible if _compatible(plan, seat_map)
                            and _matches(geometries[plan['id']], observed_geometry)]
        elif equipment and any(equipment.values()):
            alternatives = possible
        layout_state = 'unknown'
        if equipment_conflict or map_conflict:
            layout_state = 'conflicting'
            reasons.append('conflicting-seat-plans')
        elif seat_map and not alternatives:
            layout_state = 'conflicting'
            reasons.append('equipment-layout-mismatch')
        elif len(alternatives) > 1:
            layout_state = 'ambiguous'
            reasons.append('configuration-ambiguous')
        elif seat_map and len(alternatives) == 1 and 'operating-flight-unresolved' not in reasons:
            layout_state = 'verified'
        else:
            reasons.append('dated-layout-unverified')
        chosen = alternatives[0] if layout_state == 'verified' else None
        features = dict(chosen['features'].get(sold['cabin'], {})) if chosen and sold else {}
        if chosen and sold and sold['cabin'] != 'unknown' and sold['cabin'] not in {row['cabin'] for row in geometries[chosen['id']]['rows']}:
            layout_state, chosen, features = 'conflicting', None, {}
            reasons.append('sold-cabin-not-in-layout')
        if chosen and sold and sold['seat_type'] and features.get('seat_type') and sold['seat_type'] != features['seat_type']:
            layout_state, chosen, features = 'conflicting', None, {}
            reasons.append('sold-product-layout-conflict')
        graph = _graph(geometries[chosen['id']], observed_geometry) if chosen else None
        cabin_counts = {}
        for seat in graph['nodes'] if graph else []:
            cabin_counts[seat['cabin']] = cabin_counts.get(seat['cabin'], 0) + 1
        state = 'rejected' if cabin_state == 'rejected' else ('eligible' if cabin_state == 'passes'
                and layout_state == 'verified' else 'conditional')
        legs.append(dict(segment=ref, operating=segment['operating'], marketed=segment['marketed'], date=segment['date'],
                         flight_revision=context['flight_revisions'][ref], equipment_revision=context['equipment_revisions'][ref],
                         seller=context['seller'], product=context['products'][ref], party=context['party'],
                         state=state, cabin_state=cabin_state, sold=sold, equipment=equipment, layout_state=layout_state,
                         configuration=chosen['configuration'] if chosen else None,
                         alternatives=sorted(plan['id'] for plan in alternatives), features=features, seat_graph=graph,
                         observed_seat_graph=None if graph else observed_geometry, cabin_count=len(cabin_counts) if graph else None,
                         seat_count_by_cabin=cabin_counts,
                         reasons=sorted(set(reasons)), evidence=[item['id'] for item in current],
                         plan_evidence=[chosen['id']] if chosen else [],
                         as_observed_age_seconds=max([now-item['observed_at'] for item in current]
                                                     + ([now-chosen['observed_at']] if chosen else [0]))))
    state = 'rejected' if any(leg['state'] == 'rejected' for leg in legs) else (
        'conditional' if any(leg['state'] == 'conditional' for leg in legs) else 'eligible')
    result = dict(state=state, legs=legs, observation_ids=sorted(seen), plan_ids=sorted(plans),
                  unused_observations=sorted(unused, key=lambda item: item['id']),
                  inventory='not-checked', seat_rights='not-checked', authority='supplied_evidence_only')
    _require(len(json.dumps(result)) <= 240000,
             'Layout exceeds the host budget. Split by operating segment, retaining each leg and all its evidence.')
    return result
