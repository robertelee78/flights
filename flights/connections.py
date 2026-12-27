"""Bind supplied dated route evidence to independent continuous-transfer checks."""
from __future__ import annotations

import datetime as dt
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flights.intent import IntentError, resolve
from flights.routes import RouteError, enumerate_routes
from flights.transfers import TransferError, evaluate as evaluate_transfer


class ConnectionError(ValueError):
    """Invalid sanitized connection input; messages never echo supplied values."""


def _require(condition, message):
    if not condition:
        raise ConnectionError(message)


def _fields(value, required, optional=()):
    _require(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
             'Missing or unsupported connection fields.')


def _code(value):
    _require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}', value),
             'Use a short non-identifying connection code.')


def _evidence(value, direction):
    _require(isinstance(value, dict), 'Supply a typed connection evidence object.')
    result = {}
    for field, history in value.items():
        facts = history if isinstance(history, list) else [history]
        _require(1 <= len(facts) <= 32, 'Supply a bounded nonempty fact history.')
        stripped = []
        for fact in facts:
            _require(isinstance(fact, dict) and isinstance(fact.get('scope'), dict),
                     'Every connection fact needs an explicit scope.')
            scope = fact['scope']
            _require(scope.get('direction') == direction,
                     'Every fact direction must match its connection; do not reuse reverse-direction evidence.')
            stripped.append(dict(fact, scope={key: item for key, item in scope.items() if key != 'direction'}))
        result[field] = stripped if isinstance(history, list) else stripped[0]
    return result


def _event(segment, side, flights):
    _require(segment['id'] in flights, 'Supply flight revision and airport zones before binding connection evidence.')
    at = segment['arrival' if side == 'arrival' else 'departure']
    _require(at is not None, 'Resolve the dated flight clock before binding connection evidence.')
    flight = flights[segment['id']]
    return {'segment': segment['id'], 'flight_revision': flight['revision'], 'travel_date': segment['date'],
            'airport': segment['destination' if side == 'arrival' else 'origin'], 'at': at,
            'zone': flight[side + '_zone']}


def _evaluate(payload):
    _fields(payload, {'intent', 'routes', 'flights', 'connections', 'evaluated_at'})
    intent = resolve(payload['intent'])
    try:
        _require(isinstance(payload['evaluated_at'], str), 'Supply an explicit UTC evaluation clock.')
        now = dt.datetime.fromisoformat(payload['evaluated_at'].replace('Z', '+00:00'))
        _require(now.utcoffset() == dt.timedelta(0), 'Supply an explicit UTC evaluation clock.')
    except (ValueError, OverflowError):
        raise ConnectionError('Supply an explicit UTC evaluation clock.') from None
    graph = enumerate_routes(payload['routes'])
    supplied = payload['routes']
    request = intent['request']
    for field, graph_field in (('origin', 'origin'), ('destination', 'destination'),
                               ('outbound_date', 'outbound'), ('return_date', 'return_date')):
        _require(field not in request or request[field] == supplied[graph_field],
                 'Route endpoints and dates must match the current trip intent.')
    _require(request.get('trip_type') not in {'one_way', 'round_trip'} or
             (request['trip_type'] == 'round_trip') == (supplied['return_date'] is not None),
             'Route directions must match the current trip type.')
    dates = [supplied['outbound']] + ([supplied['return_date']] if supplied['return_date'] is not None else [])
    segments = {segment['id']: segment for segment in graph['segments']}
    flights = payload['flights']
    _require(isinstance(flights, dict) and flights.keys() <= segments.keys(),
             'Flight metadata must use canonical route segment IDs, not marketed aliases.')
    for flight in flights.values():
        _fields(flight, {'revision', 'arrival_zone', 'departure_zone'})
        _code(flight['revision'])
        for field in ('arrival_zone', 'departure_zone'):
            try:
                _require(isinstance(flight[field], str), 'Use a valid IANA airport zone.')
                ZoneInfo(flight[field])
            except (ValueError, ZoneInfoNotFoundError):
                raise ConnectionError('Use a valid IANA airport zone.') from None
    bindings = payload['connections']
    _require(isinstance(bindings, list) and len(bindings) <= 400,
             'Supply at most 400 connection evidence bindings per batch.')
    pairs, routes, candidate_routes = {}, [], set()
    for route in graph['routes']:
        route_id = route['direction'] + ':' + ','.join(route['segments'])
        if route['state'] == 'candidate':
            candidate_routes.add(route_id)
        route_pairs = []
        for arrival, departure in zip(route['segments'], route['segments'][1:]):
            key = (route['direction'], arrival, departure)
            pairs.setdefault(key, {'routes': [], 'options': []})['routes'].append(route_id)
            route_pairs.append(key)
        routes.append(dict(route, id=route_id, transfer_pairs=[list(pair) for pair in route_pairs]))
    results, seen = [], set()
    for binding in bindings:
        _fields(binding, {'id', 'direction', 'segments', 'ticket', 'comparison_class', 'evidence'}, {'context'})
        for field in ('id', 'ticket', 'comparison_class'):
            _code(binding[field])
        _require(binding['id'] not in seen, 'Connection IDs must be distinct.')
        seen.add(binding['id'])
        _require(isinstance(binding['direction'], str) and binding['direction'] in {'outbound', 'return'}
                 and isinstance(binding['segments'], list) and len(binding['segments']) == 2
                 and all(isinstance(ref, str) for ref in binding['segments']),
                 'Bind two ordered canonical segment IDs and a requested direction.')
        key = (binding['direction'], *binding['segments'])
        _require(key in pairs, 'Connection must be an adjacent pair in the current directional route graph.')
        arrival, departure = [segments[ref] for ref in binding['segments']]
        transfer = {'id': binding['id'], 'direction': binding['direction'], 'ticket': binding['ticket'],
                    'date_pair': dates, 'comparison_class': binding['comparison_class'],
                    'arrival': _event(arrival, 'arrival', flights),
                    'departure': _event(departure, 'departure', flights)}
        data = {'intent': payload['intent'], 'evaluated_at': payload['evaluated_at'], 'transfer': transfer,
                'evidence': _evidence(binding['evidence'], binding['direction'])}
        if 'context' in binding:
            data['context'] = binding['context']
        result = evaluate_transfer(data)
        # The transfer engine owns policy. Here only bind its facts back to the
        # graph's physical identity, retaining provisional/conflicting schedules.
        for side, segment in (('arrival', arrival), ('departure', departure)):
            field = side + '_operator'
            operator = result['resolved_facts'].get(field, {}).get('value')
            issue = ('schedule_identity_unresolved' if segment['operating'] is None else
                     'schedule_operator_mismatch' if operator is not None and operator != segment['operating'][:2] else
                     None)
            if issue:
                result['gaps'].append({'code': issue, 'field': field})
                result['selection_invalidated'] = True
            if segment['conflicts']:
                result['gaps'].append({'code': 'schedule_observations_conflicting', 'field': side})
                result['selection_invalidated'] = True
        if result['gaps']:
            if result['decision'] != 'rejected':
                result['decision'] = 'conditional'
                result['next'] = 'confirm_evidence'
            result['eligible_for_compliant_handoff'] = False
            result['gaps'].sort(key=lambda row: (row['field'], row['code']))
        if result['selection_invalidated']:
            disclosure = {'code': 'selection_requires_revalidation', 'field': 'flight_revision'}
            if disclosure not in result['disclosures']:
                result['disclosures'].append(disclosure)
                result['disclosures'].sort(key=lambda row: (row['field'], row['code']))
        for fact in result['evidence']:
            fact['scope'] = dict(fact['scope'], direction=binding['direction'])
        result['route_candidate'] = any(ref in candidate_routes for ref in pairs[key]['routes'])
        if not result['route_candidate']:
            result['eligible_for_compliant_handoff'] = False
            result['disclosures'].append({'code': 'route_requires_resolution', 'field': 'routes'})
            result['disclosures'].sort(key=lambda row: (row['field'], row['code']))
        result.update(segments=list(binding['segments']), ticket=binding['ticket'], routes=pairs[key]['routes'])
        pairs[key]['options'].append(binding['id'])
        results.append(result)
    for key, pair in pairs.items():
        if not pair['options']:
            ref = 'missing:' + key[0] + ':' + ','.join(key[1:])
            pair['options'].append(ref)
            results.append({'transfer_id': ref, 'segments': list(key[1:]), 'routes': pair['routes'],
                            'scope': {'direction': key[0], 'date_pair': dates}, 'decision': 'conditional',
                            'reasons': [], 'gaps': [{'code': 'connection_evidence_missing', 'field': 'evidence'}],
                            'disclosures': [], 'evidence': [], 'resolved_facts': {},
                            'eligible_for_compliant_handoff': False, 'selection_invalidated': False,
                            'recheck_required': True, 'next': 'collect_connection_evidence',
                            'authority': 'supplied_evidence_only'})
    oldest, newest = None, None
    clock = now.timestamp()
    for row in results:
        for fact in row['evidence']:
            age = clock - fact['observed_at']
            oldest = age if oldest is None else max(oldest, age)
            newest = age if newest is None else min(newest, age)
    groups = {decision: sorted(row['transfer_id'] for row in results if row['decision'] == decision)
              for decision in ('compliant', 'conditional', 'rejected')}
    return {'status': 'needs_input' if intent['issues'] else 'ok', 'issues': intent['issues'],
            'policy_revision': intent['policy']['revision'], 'segments': graph['segments'], 'routes': routes,
            'connections': results, **groups,
            'transfer_pairs': [{'direction': key[0], 'segments': list(key[1:]), **pair} for key, pair in pairs.items()],
            'summary': {'routes': len(routes),
                        'nonstops': sum(len(row['segments']) == 1 and segments[row['segments'][0]]['stops'] == 0
                                        for row in routes),
                        'connections': len(results), **{key: len(value) for key, value in groups.items()},
                        'unresolved_routes': sum(row['state'] == 'unresolved' for row in routes),
                        'rejected_routes': sum(row['state'] == 'rejected' for row in routes),
                        'unresolved': len(groups['conditional']) + sum(row['state'] == 'unresolved' for row in routes),
                        'suppressed': 0, 'as_observed_age_seconds': {'oldest': oldest, 'newest': newest}},
            'coverage': 'supplied-only', 'inventory': 'not-checked', 'authority': 'supplied_evidence_only',
            'recheck_required': True}


def evaluate(payload):
    """Evaluate supplied route evidence without I/O, live collection or private authority."""
    try:
        result = _evaluate(payload)
    except (IntentError, RouteError, TransferError):
        raise ConnectionError('Invalid connection research input. Check intent, route, transfer evidence and scope.') from None
    _require(len(json.dumps(result)) <= 240000,
             'Connection output exceeds the host budget. Split by hub or ticket comparison without losing alternatives.')
    return result
