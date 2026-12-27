"""Dated physical-flight joins, without seller queries or preference pruning.

Construction indexes observations, not combinations. ``walk`` performs at most
``max(64, 8 * limit)`` traversal steps and can return an empty, resumable page.
Cursors belong to the exact graph snapshot and survive JSON/process round trips.
"""
from __future__ import annotations

from bisect import bisect_left
from copy import deepcopy
from hashlib import sha256
import json

from flights.routes import RouteError, _AIRPORT, _assess, _clock, _code, _date, _index


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                             ensure_ascii=True).encode('ascii')).hexdigest()


class Graph:
    """Index arbitrary supplied observations and enumerate simple 0/1/2-stop paths.

    The trip has exactly origin, destination, outbound, and return_date fields.
    Observations/through leads follow routes.py, without its 400-row input cap.
    Unknown physical identities remain distinct by their raw observation IDs.
    """

    def __init__(self, trip, segments, through):
        fields = {'origin', 'destination', 'outbound', 'return_date'}
        if not isinstance(trip, dict) or trip.keys() != fields:
            raise RouteError('Supply the airport pair and both trip date fields.')
        origin, destination = (_code(trip[k], _AIRPORT) for k in ('origin', 'destination'))
        if origin == destination:
            raise RouteError('Use distinct endpoints.')
        outbound = _date(trip['outbound'])
        self._directions = {'outbound': (origin, destination, outbound)}
        if trip['return_date'] is not None:
            inbound = _date(trip['return_date'])
            if inbound < outbound:
                raise RouteError('Return precedes outbound.')
            self._directions['return'] = (destination, origin, inbound)
        if not isinstance(segments, list) or not isinstance(through, list):
            raise RouteError('Supply observation and through-path lists.')

        # Validate IDs before sorting so heterogeneous values cannot leak errors.
        # _index supplies all remaining validation and existing conflict rules.
        for item in segments:
            if not isinstance(item, dict):
                raise RouteError('Supply the exact segment fields, including unknowns.')
            _code(item.get('id'))
        try:
            raw_ids, indexed, clocks = _index(sorted(segments, key=lambda item: item['id']))
        except (OverflowError, TypeError):
            raise RouteError('Invalid segment observation. Use the route input contract.') from None
        canonical = {}
        for ref, flight in indexed.items():
            identity = [flight['operating'], flight['origin'], flight['destination'],
                        flight['departure_utc']]
            if flight['operating'] is None or flight['departure'] is None:
                identity = ['unknown', ref, *identity, flight['date']]
            canonical[ref] = 'leg-' + _digest(identity)[:40]
        self.flights = {}
        self._clocks = {}
        for ref, flight in indexed.items():
            key = canonical[ref]
            # Own the snapshot, including nested alias and observation lists.
            flight = deepcopy(flight)
            flight['id'] = key
            flight['conflicts'].sort()
            self.flights[key] = flight
            self._clocks[key] = clocks[ref]
        self.flights = dict(sorted(self.flights.items()))
        aliases = {ref: canonical[key] for ref, key in raw_ids.items()}

        self._through = {}
        for lead in through:
            if (not isinstance(lead, dict) or lead.keys() != {'direction', 'source', 'segments'}
                    or not isinstance(lead['direction'], str)
                    or lead['direction'] not in self._directions
                    or not isinstance(lead['segments'], list)
                    or not 1 <= len(lead['segments']) <= 12):
                raise RouteError('Through paths need a requested direction and known ordered segment IDs.')
            _code(lead['source'])
            refs = []
            for ref in lead['segments']:
                _code(ref)
                if ref not in aliases:
                    raise RouteError('Through paths need a requested direction and known ordered segment IDs.')
                refs.append(aliases[ref])
            self._through.setdefault((lead['direction'], *refs), []).append(deepcopy(lead))
        for leads in self._through.values():
            leads.sort(key=lambda lead: (lead['source'], lead['segments']))

        # A bucket is real directed service on a real local departure day. Its
        # references are reused; no successor or hub Cartesian product is built.
        by_day = {}
        for ref, flight in self.flights.items():
            key = (flight['origin'], self._clocks[ref][0].toordinal())
            by_day.setdefault(key, []).append(ref)
        self._starts = {direction: (by_day.get((start, anchor.toordinal()), ()),)
                        for direction, (start, _, anchor) in self._directions.items()}
        self._arrivals = {}
        self._next = {}
        for ref, flight in self.flights.items():
            arrivals = sorted({observation['arrival'] for observation in flight['observations']
                               if observation['arrival'] is not None})
            local_days, utc_minutes, days = set(), [], set()
            for text in arrivals:
                arrival = _clock(text)
                day = arrival.toordinal()
                if text.endswith('Z'):
                    utc_minutes.append(day * 1440 + arrival.hour * 60 + arrival.minute)
                    days.update(range(day - 1, day + 3))
                else:
                    local_days.add(day)
                    days.update((day, day + 1))
            self._arrivals[ref] = (frozenset(local_days), tuple(sorted(utc_minutes)))
            if not days:
                # No arrival-day evidence: keep same/next-service-day leads as
                # unresolved, rather than joining unrelated return-date rosters.
                day = self._clocks[ref][0].toordinal()
                days.update((day, day + 1))
            self._next[ref] = tuple(by_day[flight['destination'], day] for day in sorted(days)
                                    if (flight['destination'], day) in by_day)
        self._explicit = sorted(key for key in self._through if not self._discoverable(key))
        self._names = tuple(self._directions)
        self._fingerprint = _digest([trip, self.flights, sorted(self._through.items())])

    def _in_window(self, first, onward):
        day, departure, _ = self._clocks[onward]
        local_days, utc_minutes = self._arrivals[first]
        if not local_days and not utc_minutes:
            return 0 <= (day - self._clocks[first][0]).days <= 1
        ordinal = day.toordinal()
        if ordinal in local_days or ordinal - 1 in local_days:
            return True
        offset = int(departure.utcoffset().total_seconds() // 60) if departure else 0
        first_minute = (ordinal - 1) * 1440 - offset
        index = bisect_left(utc_minutes, first_minute)
        return index < len(utc_minutes) and utc_minutes[index] < (ordinal + 1) * 1440 - offset

    def _simple(self, refs):
        airports = [self.flights[refs[0]]['origin']]
        for ref in refs:
            flight = self.flights[ref]
            if flight['origin'] != airports[-1] or flight['destination'] in airports:
                return False
            airports.append(flight['destination'])
        return True

    def _discoverable(self, key):
        direction, *refs = key
        start, end, anchor = self._directions[direction]
        return (len(refs) <= 3 and self._simple(refs)
                and self.flights[refs[0]]['origin'] == start
                and self.flights[refs[-1]]['destination'] == end
                and self._clocks[refs[0]][0] == anchor
                and all(self._in_window(a, b) for a, b in zip(refs, refs[1:])))

    def _row(self, direction, refs):
        path = [self.flights[ref] for ref in refs]
        state, reasons = _assess(path, *self._directions[direction], self._clocks, max_segments=3)
        airports = [path[0]['origin'], *(flight['destination'] for flight in path)]
        if len(set(airports)) != len(airports):
            reasons.insert(0, 'cycle')
            state = 'rejected'
        key = (direction, *refs)
        return dict(id='path-' + _digest(key)[:40], direction=direction, segments=list(refs),
                    connections=len(refs) - 1, state=state, reasons=reasons,
                    through=deepcopy(self._through.get(key, [])))

    def _buckets(self, state, level):
        if level == 0:
            return self._starts[self._names[state['direction']]]
        return self._next[state['path'][level - 1]]

    def _cursor(self, cursor):
        if cursor is None:
            return dict(version=1, graph=self._fingerprint, phase='graph', direction=0,
                        path=[], stack=[[0, 0]], through=0)
        fields = {'version', 'graph', 'phase', 'direction', 'path', 'stack', 'through'}
        invalid = RouteError('Invalid path cursor. Resume the same graph snapshot.')
        if not isinstance(cursor, dict) or cursor.keys() != fields:
            raise invalid
        if (type(cursor['version']) is not int or cursor['version'] != 1
                or cursor['graph'] != self._fingerprint
                or cursor['phase'] not in ('graph', 'through')
                or type(cursor['direction']) is not int
                or type(cursor['through']) is not int
                or not 0 <= cursor['through'] <= len(self._explicit)
                or not isinstance(cursor['path'], list)
                or not isinstance(cursor['stack'], list)):
            raise invalid
        if cursor['phase'] == 'through':
            if cursor['direction'] != len(self._names) or cursor['path'] or cursor['stack']:
                raise invalid
            return deepcopy(cursor)
        if (not 0 <= cursor['direction'] < len(self._names)
                or cursor['through'] != 0 or len(cursor['path']) > 2
                or len(cursor['stack']) != len(cursor['path']) + 1
                or any(not isinstance(ref, str) or ref not in self.flights for ref in cursor['path'])):
            raise invalid
        if cursor['path']:
            start, end, anchor = self._directions[self._names[cursor['direction']]]
            if (not self._simple(cursor['path'])
                    or self.flights[cursor['path'][0]]['origin'] != start
                    or self._clocks[cursor['path'][0]][0] != anchor
                    or any(self.flights[ref]['destination'] == end for ref in cursor['path'])
                    or any(not self._in_window(a, b) for a, b in zip(cursor['path'], cursor['path'][1:]))):
                raise invalid
        for level, frame in enumerate(cursor['stack']):
            buckets = self._buckets(cursor, level)
            if (not isinstance(frame, list) or len(frame) != 2
                    or any(type(value) is not int for value in frame)):
                raise invalid
            bucket, offset = frame
            if not 0 <= bucket <= len(buckets) or offset < 0:
                raise invalid
            if bucket == len(buckets):
                if offset != 0:
                    raise invalid
            elif offset > len(buckets[bucket]):
                raise invalid
            if level < len(cursor['path']):
                if (bucket == len(buckets) or offset == 0
                        or buckets[bucket][offset - 1] != cursor['path'][level]):
                    raise invalid
        return deepcopy(cursor)

    def walk(self, cursor, limit):
        """Return at most limit paths and a resumable cursor (or None at EOF).

        limit is an integer in 1..1000. A bounded traversal can yield an empty
        page with a non-None cursor; consumers must continue to EOF.
        """
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise RouteError('Use a path page limit from 1 to 1000.')
        state = self._cursor(cursor)
        rows = []
        budget = max(64, 8 * limit)
        while budget and len(rows) < limit:
            budget -= 1
            if state['phase'] == 'through':
                if state['through'] == len(self._explicit):
                    return rows, None
                direction, *refs = self._explicit[state['through']]
                state['through'] += 1
                rows.append(self._row(direction, refs))
                continue
            level = len(state['path'])
            buckets = self._buckets(state, level)
            bucket, offset = state['stack'][-1]
            if bucket == len(buckets):
                state['stack'].pop()
                if state['path']:
                    state['path'].pop()
                else:
                    state['direction'] += 1
                    if state['direction'] == len(self._names):
                        state['phase'] = 'through'
                    else:
                        state['stack'] = [[0, 0]]
                continue
            if offset == len(buckets[bucket]):
                state['stack'][-1] = [bucket + 1, 0]
                continue
            ref = buckets[bucket][offset]
            state['stack'][-1][1] += 1
            refs = [*state['path'], ref]
            if not self._simple(refs) or (level and not self._in_window(state['path'][-1], ref)):
                continue
            direction = self._names[state['direction']]
            if self.flights[ref]['destination'] == self._directions[direction][1]:
                rows.append(self._row(direction, refs))
            elif level < 2:
                state['path'].append(ref)
                state['stack'].append([0, 0])
        if state['phase'] == 'through' and state['through'] == len(self._explicit):
            return rows, None
        return rows, state
