"""Bounded, directional schedule intersection. No inventory or protection inference."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import re


class RouteError(ValueError):
    pass


_LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,47}')
_AIRPORT = re.compile('[A-Z]{3}')
_FLIGHT = re.compile('[A-Z0-9]{2}[0-9]{1,4}[A-Z]?')


def _code(value, pattern=_LABEL):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise RouteError('Invalid research code. Use the route input contract.')
    return value


def _date(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except (ValueError, TypeError):
        pass
    raise RouteError('Expected a local departure date in YYYY-MM-DD form.')


def _clock(value):
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d(?:Z|[+-](?:0\d|1[0-4]):[0-5]\d)', value):
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            pass
    raise RouteError('Use a local minute with UTC offset or null for an unknown time.')


def _segment(item):
    fields = {'id', 'source', 'origin', 'destination', 'date', 'departure', 'arrival',
              'operating', 'marketed', 'stops'}
    if not isinstance(item, dict) or item.keys() != fields:
        raise RouteError('Supply the exact segment fields, including unknowns.')
    for name in ('id', 'source'):
        _code(item[name])
    for name in ('origin', 'destination'):
        _code(item[name], _AIRPORT)
    if item['origin'] == item['destination']:
        raise RouteError('A segment must connect distinct airports.')
    if item['operating'] is not None:
        _code(item['operating'], _FLIGHT)
    if not isinstance(item['marketed'], list) or len(item['marketed']) > 32:
        raise RouteError('Supply at most 32 marketed numbers per observation.')
    for flight in item['marketed']:
        _code(flight, _FLIGHT)
    if item['stops'] is not None and (type(item['stops']) is not int or item['stops'] < 0):
        raise RouteError('Use an actual nonnegative stop count or null.')
    day = _date(item['date'])
    dep, arr = _clock(item['departure']), _clock(item['arrival'])
    if dep and dep.date() != day:
        raise RouteError('Segment date differs from its local departure day.')
    if dep and arr and arr <= dep:
        raise RouteError('Arrival must follow departure in UTC.')
    return day, dep, arr


def _index(segments):
    ids, physical, clocks = {}, {}, {}
    for item in segments:
        day, dep, arr = _segment(item)
        ref = item['id']
        if ref in ids:
            raise RouteError('Duplicate segment observation ID.')
        utc = dep.astimezone(timezone.utc).isoformat() if dep else None
        key = (item['operating'], item['origin'], item['destination'], utc)
        # Unknowns never collapse into a single anonymous flight.
        if not dep or not item['operating']:
            key = (ref,)
        if key not in physical:
            physical[key] = dict(item, observations=[], conflicts=[], departure_utc=utc)
            clocks[ref] = (day, dep, arr)
        seg = physical[key]
        ids[ref] = seg['id']
        seg['observations'].append({k: item[k] for k in ('id', 'source', 'marketed', 'departure', 'arrival', 'stops')})
        seg['marketed'] = sorted(set(seg['marketed']).union(item['marketed']))
        if seg['date'] != item['date']:
            raise RouteError('Conflicting departure days for the same physical flight; resolve the time zone.')
        if seg['arrival'] is None and arr:
            seg['arrival'] = item['arrival']
            clocks[seg['id']] = (day, dep, arr)
        if arr and clocks[seg['id']][2] != arr and 'arrival' not in seg['conflicts']:
            seg['conflicts'].append('arrival')
        if item['stops'] is not None:
            if seg['stops'] not in (None, item['stops']) and 'stops' not in seg['conflicts']:
                seg['conflicts'].append('stops')
            seg['stops'] = max(seg['stops'] or 0, item['stops'])
    return ids, {seg['id']: seg for seg in physical.values()}, clocks


def _assess(path, start, end, anchor, clocks, max_segments=2):
    failures, gaps = [], []
    if path[0]['origin'] != start or path[-1]['destination'] != end:
        failures.append('wrong-endpoints')
    if clocks[path[0]['id']][0] != anchor:
        failures.append('wrong-departure-day')
    if len(path) > max_segments:
        failures.append('extra-connection')
    if any(seg['stops'] and 'stops' not in seg['conflicts'] for seg in path):
        failures.append('technical-stop')
    if any(seg['stops'] is None for seg in path):
        gaps.append('stop-count-unknown')
    if any(not seg['operating'] for seg in path):
        gaps.append('operator-unknown')
    if any(not seg['arrival'] or not seg['departure'] for seg in path):
        gaps.append('time-unknown')
    if any(seg['conflicts'] for seg in path):
        gaps.append('conflicting-observations')
    for first, onward in zip(path, path[1:]):
        if first['destination'] != onward['origin']:
            failures.append('airport-change')
            continue
        arrival = clocks[first['id']][2]
        day, departure, _ = clocks[onward['id']]
        if arrival and 'arrival' not in first['conflicts']:
            if departure and departure <= arrival:
                failures.append('onward-not-after-arrival')
            else:
                # A UTC observation can fall on another day at the hub.
                # Preserve explicit local offsets across daylight-saving changes.
                if departure and first['arrival'].endswith('Z'):
                    arrival = arrival.astimezone(departure.tzinfo)
                if not 0 <= (day - arrival.date()).days <= 1:
                    failures.append('outside-onward-window')
    return ('rejected' if failures else 'unresolved' if gaps else 'candidate'), list(dict.fromkeys(failures + gaps))


def enumerate_routes(payload):
    required = {'origin', 'destination', 'outbound', 'return_date', 'segments', 'through'}
    if not isinstance(payload, dict) or payload.keys() != required:
        raise RouteError('Supply the airport pair, two date fields, segments and through paths.')
    origin, destination = (_code(payload[k], _AIRPORT) for k in ('origin', 'destination'))
    if origin == destination:
        raise RouteError('Use distinct endpoints.')
    outbound = _date(payload['outbound'])
    directions = {'outbound': (origin, destination, outbound)}
    if payload['return_date'] is not None:
        inbound = _date(payload['return_date'])
        if inbound < outbound:
            raise RouteError('Return precedes outbound.')
        directions['return'] = (destination, origin, inbound)
    if not all(isinstance(payload[key], list) and len(payload[key]) <= 400 for key in ('segments', 'through')):
        raise RouteError('Use at most 400 observations and 400 through paths per date pair.')
    ids, segments, clocks = _index(payload['segments'])
    rows = {}

    def add(direction, refs, lead=None):
        key = (direction, *refs)
        if key not in rows:
            if len(rows) >= 800:
                raise RouteError('Too many paths. Split by hub, preserving both sides and all aliases.')
            path = [segments[ref] for ref in refs]
            state, reasons = _assess(path, *directions[direction], clocks)
            rows[key] = dict(direction=direction, segments=refs, state=state, reasons=reasons,
                             connections=len(path)-1, through=[])
        if lead is not None:
            rows[key]['through'].append(lead)

    for direction, (start, end, anchor) in directions.items():
        inbound = {}
        for seg in segments.values():
            if seg['destination'] == end:
                inbound.setdefault(seg['origin'], []).append(seg['id'])
        for ref, seg in segments.items():
            if seg['origin'] != start or clocks[ref][0] != anchor:
                continue
            if seg['destination'] == end:
                add(direction, [ref])
            else:
                for onward in inbound.get(seg['destination'], ()):
                    add(direction, [ref, onward])
    for lead in payload['through']:
        if (not isinstance(lead, dict) or lead.keys() != {'direction', 'source', 'segments'}
                or _code(lead['direction']) not in directions or not isinstance(lead['segments'], list)
                or not 1 <= len(lead['segments']) <= 12 or any(_code(ref) not in ids for ref in lead['segments'])):
            raise RouteError('Through paths need a requested direction and known ordered segment IDs.')
        _code(lead['source'])
        add(lead['direction'], [ids[ref] for ref in lead['segments']], lead)
    result = dict(segments=list(segments.values()), routes=list(rows.values()), coverage='supplied-only',
                  inventory='not-checked')
    if len(json.dumps(result)) > 240000:
        raise RouteError('Output exceeds the host budget. Split by hub without dropping alternatives.')
    return result
