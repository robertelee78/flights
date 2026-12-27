"""Pure directed roster accounting and conservative third-party schedule expansion.

A gap is open work, not evidence that a route does not operate. Timetables never
establish the operating carrier or actual stop count. No I/O or seller queries.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flights.routes import RouteError, _AIRPORT, _FLIGHT, _code, _date, _segment

STALE_AFTER_SECONDS = 7 * 86400
_MAX_OBSERVATIONS = 2000
_MAX_RESULTS = 10000
_CHUNK = 40


def _require(ok):
    if not ok:
        raise RouteError('Invalid schedule coverage input.')


def _token(value, size=80):
    _require(isinstance(value, str) and len(value) <= size
             and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', value) is not None)
    return value


def _integer(value, high=2**63 - 1):
    _require(type(value) is int and 0 <= value <= high)
    return value


def _list(value, high=_MAX_RESULTS):
    _require(isinstance(value, list) and len(value) <= high)
    return value


def _query(value):
    _require(isinstance(value, dict))
    site, kind = value.get('site'), value.get('kind')
    kinds = {'flightconnections': ('departures', 'arrivals', 'carriers'),
             'flightsfrom': ('departures', 'carriers'), 'flyteam': ('schedule',)}
    _require(isinstance(site, str) and site in kinds and kind in kinds[site])
    fields = {'site', 'kind', 'market', 'locale'}
    _require(value.get('market') == 'US' and value.get('locale') == 'en-US')
    if kind in ('departures', 'arrivals'):
        fields.add('airport')
        _code(value.get('airport'), _AIRPORT)
        if site == 'flightconnections':
            fields.add('city')
            _require(isinstance(value.get('city'), str) and len(value['city']) <= 48
                     and re.fullmatch('[a-z]+(?:-[a-z]+)*', value['city']) is not None)
    else:
        fields.update(('origin', 'destination'))
        _code(value.get('origin'), _AIRPORT)
        _code(value.get('destination'), _AIRPORT)
        _require(value['origin'] != value['destination'])
        if kind == 'schedule':
            fields.add('date')
            _date(value.get('date'))
    _require(value.keys() == fields)
    return dict(value)


def _local(value):
    _require(isinstance(value, dict) and value.keys() == {'local', 'terminal_lead'})
    text = value['local']
    _require(isinstance(text, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d', text) is not None)
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        raise RouteError('Invalid schedule coverage input.') from None
    terminal = value['terminal_lead']
    _require(terminal is None or isinstance(terminal, str)
             and re.fullmatch(r'T[A-Z0-9]{1,3}', terminal) is not None)
    return stamp


def _candidates(local, zone):
    if zone is None:
        return []
    values = {}
    for fold in (0, 1):
        stamp = local.replace(tzinfo=zone, fold=fold)
        utc = stamp.astimezone(timezone.utc)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            values[utc] = stamp
    return list(values.values())


def _resolve(dep, arr, origin_zone, destination_zone, duration):
    departures, arrivals = _candidates(dep, origin_zone), _candidates(arr, destination_zone)
    pairs = [(d, a) for d in departures for a in arrivals
             if a.astimezone(timezone.utc) - d.astimezone(timezone.utc) == timedelta(minutes=duration)]
    if len(pairs) == 1:
        return tuple(v.isoformat(timespec='minutes') for v in pairs[0]), None
    if origin_zone is None or destination_zone is None:
        return (departures[0].isoformat(timespec='minutes') if len(departures) == 1 else None,
                arrivals[0].isoformat(timespec='minutes') if len(arrivals) == 1 else None), 'time-zone-missing'
    reason = ('clock-nonexistent' if not departures or not arrivals else
              'clock-ambiguous' if len(pairs) > 1 else 'clock-duration-mismatch')
    return (None, None), reason


def _parts(values):
    return [values[i:i + _CHUNK] for i in range(0, len(values), _CHUNK)] or [[]]


def collect(trip, observations, zones, segments, now):
    """Return additional raw ``segments``, paginable ``edges``, ``gaps``, ``sources``.

    Every gap has reason, scope (shorter/bridge/evidence), work (bounded structured
    action), and optionally direction, refs, airports, date and preceding raw ID.
    Any gap means coverage is partial; an empty gap list is only complete within
    this directed, supplied-evidence, <=2-connection scope. Freshness is seven days.
    """
    _require(isinstance(trip, dict) and trip.keys() == {'origin', 'destination', 'outbound', 'return_date'})
    start, end = (_code(trip[key], _AIRPORT) for key in ('origin', 'destination'))
    _require(start != end)
    _date(trip['outbound'])
    if trip['return_date'] is not None:
        _require(_date(trip['return_date']) >= _date(trip['outbound']))
    _integer(now)
    _require(isinstance(observations, dict) and len(observations) <= _MAX_OBSERVATIONS)
    _require(isinstance(zones, dict) and len(zones) <= 17576)
    validated_zones = {}
    for airport, name in zones.items():
        _code(airport, _AIRPORT)
        _require(isinstance(name, str) and len(name) <= 100
                 and re.fullmatch(r'[A-Za-z0-9_+/-]+', name) is not None)
        try:
            validated_zones[airport] = ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            raise RouteError('Invalid schedule coverage input.') from None
    _list(segments, 100000)
    ids = set()
    links, reads = {}, defaultdict(list)
    added, sources, gaps, gap_keys = [], [], [], set()
    contexts = defaultdict(set)

    def gap(reason, scope='evidence', work=None, **fields):
        row = dict(reason=reason, scope=scope, work=work or {'action': 'review-evidence'}, **fields)
        key = json.dumps(row, sort_keys=True)
        if key not in gap_keys:
            gap_keys.add(key)
            gaps.append(row)

    def edge(origin, destination):
        return links.setdefault((origin, destination), dict(origin=origin, destination=destination,
                                carriers=set(), refs=set(), segment_ids=set(), season_claims=[], gaps=set(),
                                carrier_sites=set(), incomplete_sites=set()))

    for item in segments:
        _segment(item)
        _require(item['id'] not in ids)
        ids.add(item['id'])
        link = edge(item['origin'], item['destination'])
        link['segment_ids'].add(item['id'])
        if item['operating']:
            link['carriers'].add(item['operating'][:2])

    for ref in observations:
        _require(isinstance(ref, str) and re.fullmatch(r'edge-[0-9a-f]{64}', ref) is not None)
    for ref, observation in sorted(observations.items()):
        _require(isinstance(observation, dict) and observation.keys() ==
                 {'query', 'revision', 'adapter', 'observed_at', 'generation', 'result'})
        query = _query(observation['query'])
        _integer(observation['revision'])
        _integer(observation['generation'])
        _token(observation['adapter'])
        observed_at = _integer(observation['observed_at'])
        _require(observed_at <= now)
        result = observation['result']
        _require(isinstance(result, dict) and {'state', 'reason', 'results'} <= result.keys()
                 and result.keys() <= {'state', 'reason', 'results', 'advertised', 'exhausted', 'actions'})
        _require(result['state'] in ('observed', 'partial', 'blocked'))
        _token(result['reason'])
        values = _list(result['results'])
        advertised = result.get('advertised')
        if advertised is not None:
            _integer(advertised, 1000000)
        exhausted = result.get('exhausted', False)
        _require(type(exhausted) is bool)
        if 'actions' in result:
            _integer(result['actions'])
        stale = now - observed_at > STALE_AFTER_SECONDS
        summary = dict(kind='observation', ref=ref, query=query, revision=observation['revision'],
                       adapter=observation['adapter'], generation=observation['generation'],
                       observed_at=observed_at, stale=stale, state=result['state'], reason=result['reason'],
                       result_count=len(values), advertised=advertised, exhausted=exhausted)
        sources.append(summary)
        key = (query['site'], query['kind'], query.get('airport'), query.get('origin'),
               query.get('destination'), query.get('date'))
        reads[key].append(summary)
        if stale:
            gap('stale-evidence', refs=[ref], work={'action': 'refresh', **query})
        if result['state'] != 'observed':
            negative = result['reason'] == 'no-scheduled-flights'
            gap('schedule-negative' if negative else 'observation-' + result['state'], refs=[ref],
                work={'action': 'crosscheck-schedule' if negative else 'resume-read', **query})
        for index, value in enumerate(values):
            _require(isinstance(value, dict))
            origin, destination = (_code(value.get(k), _AIRPORT) for k in ('origin', 'destination'))
            _require(origin != destination)
            if query['kind'] in ('departures', 'arrivals'):
                _require((origin if query['kind'] == 'departures' else destination) == query['airport'])
            else:
                _require((origin, destination) == (query['origin'], query['destination']))
            link = edge(origin, destination)
            link['refs'].add(ref)
            if query['kind'] != 'schedule':
                _require({'kind', 'origin', 'destination', 'carriers', 'carriers_complete'} <= value.keys()
                         and value.keys() <= {'kind', 'origin', 'destination', 'carriers', 'carriers_complete',
                                             'season_notices', 'unknown_carriers'} and value['kind'] == 'edge')
                carriers = _list(value['carriers'], 1296)
                for carrier in carriers:
                    _require(isinstance(carrier, str) and re.fullmatch('[A-Z0-9]{2}', carrier) is not None)
                _require(type(value['carriers_complete']) is bool)
                link['carriers'].update(carriers)
                if value['carriers_complete'] and not stale and result['state'] != 'blocked':
                    link['carrier_sites'].add(query['site'])
                elif query['kind'] == 'carriers' or query['site'] == 'flightsfrom':
                    link['incomplete_sites'].add(query['site'])
                for unknown in _list(value.get('unknown_carriers', [])):
                    _require(isinstance(unknown, str) and re.fullmatch(r'carrier-label-\d{1,6}', unknown) is not None)
                    sources.append(dict(kind='carrier-label', ref=ref, origin=origin, destination=destination,
                                        label=unknown))
                for notice in _list(value.get('season_notices', [])):
                    _require(isinstance(notice, dict) and notice.keys() == {'kind', 'date_label'}
                             and notice['kind'] in ('begins_in', 'ending_at', 'new_airline'))
                    label = notice['date_label']
                    _require(isinstance(label, str) and len(label) <= 30 and re.fullmatch(
                        r'(?:[A-Z]{3,9} \d{1,2}, \d{4}|\d{4}-\d\d-\d\d|\d\d/\d\d)', label) is not None)
                    claim = dict(ref=ref, kind=notice['kind'], date_label=label)
                    link['season_claims'].append(claim)
                    link['gaps'].add('season-unresolved')
                continue
            _require(value.keys() == {'kind', 'origin', 'destination', 'flight', 'departure', 'arrival',
                                      'aliases', 'equipment', 'duration_minutes', 'technical_stops'}
                     and value['kind'] == 'schedule-lead' and value['technical_stops'] is None)
            flight = _code(value['flight'], _FLIGHT)
            aliases = _list(value['aliases'], 10000)
            for alias in aliases:
                _code(alias, _FLIGHT)
            dep, arr = _local(value['departure']), _local(value['arrival'])
            _require(dep.date().isoformat() == query['date'])
            _require(abs((arr.date() - dep.date()).days) <= 2)
            duration = _integer(value['duration_minutes'], 6000)
            _require(duration > 0)
            equipment = value['equipment']
            _require(equipment is None or isinstance(equipment, str) and re.fullmatch(
                r'[A-Z0-9][A-Za-z0-9 .-]{1,22}(?: \((?:Sharklets|WL)\))?', equipment) is not None)
            (departure, arrival), clock_gap = _resolve(dep, arr, validated_zones.get(origin),
                                                      validated_zones.get(destination), duration)
            raw_ids = []
            # Each raw row obeys routes' 32-number bound, preserving every alias.
            chunks = [aliases[i:i + 31] for i in range(0, len(aliases), 31)] or [[]]
            for part, alias_chunk in enumerate(chunks):
                raw_id = 'tt-' + hashlib.sha256(f'{ref}:{index}:{part}'.encode()).hexdigest()[:40]
                _require(raw_id not in ids)
                ids.add(raw_id)
                raw = dict(id=raw_id, source='tt-' + ref[5:45], origin=origin, destination=destination,
                           date=query['date'], departure=departure, arrival=arrival, operating=None,
                           marketed=list(dict.fromkeys([flight, *alias_chunk])), stops=None)
                _segment(raw)
                added.append(raw)
                raw_ids.append(raw_id)
                link['segment_ids'].add(raw_id)
                sources.append(dict(kind='schedule', ref=ref, result_index=index, part=part,
                                    segment_ids=[raw_id], origin=origin, destination=destination,
                                    flight=flight, aliases=list(alias_chunk), equipment=equipment,
                                    departure=dict(value['departure']), arrival=dict(value['arrival']),
                                    duration_minutes=duration, technical_stops=None,
                                    operating=None, clock_gap=clock_gap))
            link['gaps'].update(('operator-unknown', 'stop-count-unknown'))
            if clock_gap:
                link['gaps'].add(clock_gap)
                gap(clock_gap, refs=[ref], origin=origin, destination=destination, date=query['date'],
                    work={'action': 'resolve-zones-and-clocks', 'segment_ids': raw_ids[:_CHUNK]})

    for link in links.values():
        if link['incomplete_sites'] - link['carrier_sites']:
            link['gaps'].add('carrier-list-incomplete')

    all_segments = segments + added
    by_day = defaultdict(list)
    for item in all_segments:
        by_day[item['origin'], item['destination'], item['date']].append(item)
    adjacency = defaultdict(set)
    for origin, destination in links:
        adjacency[origin].add(destination)

    def require_read(site, kind, scope, direction, **target):
        key = (site, kind, target.get('airport'), target.get('origin'), target.get('destination'), target.get('date'))
        evidence = reads.get(key, [])
        for row in evidence:
            contexts[row['ref']].add((direction, scope))
        fresh = [row for row in evidence if not row['stale'] and row['state'] != 'blocked']
        complete = [row for row in fresh if row['state'] == 'observed' and row['exhausted']
                    and row['advertised'] == row['result_count']]
        if not complete:
            reason = 'missing-' + kind if not evidence else ('stale-' + kind if not fresh else 'partial-' + kind)
            if evidence and all(row['state'] == 'blocked' for row in evidence):
                reason = 'blocked-' + kind
            gap(reason, scope, dict(action='read-roster', site=site, kind=kind, **target), direction=direction,
                **target)

    directions = [('outbound', start, end, trip['outbound'])]
    if trip['return_date'] is not None:
        directions.append(('return', end, start, trip['return_date']))
    for direction, origin, destination, anchor in directions:
        for site in ('flightconnections', 'flightsfrom'):
            require_read(site, 'departures', 'shorter', direction, airport=origin)
        require_read('flightconnections', 'arrivals', 'shorter', direction, airport=destination)
        hubs = sorted(adjacency[origin] - {origin, destination})
        for hub in hubs:
            for site in ('flightconnections', 'flightsfrom'):
                require_read(site, 'departures', 'bridge', direction, airport=hub)
        # Follow only known directed edges. Missing hub rosters are bounded work,
        # not one speculative task for every pair in the two hub sets.
        reachable = [{destination}]
        for _ in range(2):
            reachable.append(reachable[-1] | {a for a, b in links if b in reachable[-1]})
        pending = [(origin, anchor, (origin,), None)]
        seen = set()
        while pending:
            airport, day, visited, preceding = pending.pop()
            marker = (airport, day, visited, preceding)
            if marker in seen:
                continue
            seen.add(marker)
            depth = len(visited) - 1
            if depth >= 3:
                continue
            targets = {b for b in adjacency[airport] if b not in visited and b in reachable[2 - depth]}
            if depth == 0:
                targets = (adjacency[airport] - set(visited)) | {destination}
            for target in sorted(targets):
                scope = 'bridge' if depth >= 2 or depth == 1 and target != destination else 'shorter'
                link = links.get((airport, target))
                if link:
                    for ref in link['refs']:
                        contexts[ref].add((direction, scope))
                    for site in ('flightconnections', 'flightsfrom'):
                        complete = site in link['carrier_sites']
                        if not complete:
                            gap('carrier-crosscheck-missing', scope,
                                dict(action='read-carriers', site=site, origin=airport, destination=target),
                                direction=direction, origin=airport, destination=target)
                    for reason in sorted(link['gaps']):
                        gap(reason, scope, dict(action='resolve-leg-evidence', origin=airport, destination=target),
                            direction=direction, origin=airport, destination=target)
                matching = by_day[airport, target, day]
                read_key = ('flyteam', 'schedule', None, airport, target, day)
                dated_reads = reads.get(read_key, [])
                for row in dated_reads:
                    contexts[row['ref']].add((direction, scope))
                if not any(not row['stale'] and row['state'] != 'blocked' for row in dated_reads):
                    gap('missing-service-day', scope, dict(action='read-schedule', site='flyteam', kind='schedule',
                        origin=airport, destination=target, date=day), direction=direction, origin=airport,
                        destination=target, date=day, **({'preceding_segment_id': preceding} if preceding else {}))
                if target == destination or depth >= 2:
                    continue
                for item in matching:
                    if item['arrival']:
                        stamp = datetime.fromisoformat(item['arrival'].replace('Z', '+00:00'))
                        zone = validated_zones.get(target)
                        if zone is None:
                            gap('onward-zone-missing', scope, dict(action='supply-zone', airport=target),
                                direction=direction, preceding_segment_id=item['id'])
                            continue
                        local_day = stamp.astimezone(zone).date()
                    else:
                        gap('onward-day-unresolved', scope, dict(action='resolve-arrival', segment_id=item['id']),
                            direction=direction, preceding_segment_id=item['id'])
                        continue
                    for offset in (0, 1):
                        pending.append((target, (local_day + timedelta(days=offset)).isoformat(),
                                        (*visited, target), item['id']))

    edges = []
    for _, link in sorted(links.items()):
        arrays = {name: _parts(sorted(link[name]) if name != 'season_claims' else link[name])
                  for name in ('carriers', 'refs', 'segment_ids', 'season_claims')}
        for part in range(max(map(len, arrays.values()))):
            edges.append(dict(origin=link['origin'], destination=link['destination'], part=part,
                              gaps=sorted(link['gaps']), **{name: chunks[part] if part < len(chunks) else []
                                                           for name, chunks in arrays.items()}))
    scoped_gaps = []
    for row in gaps:
        relevant = set().union(*(contexts[ref] for ref in row.get('refs', [])))
        if row['scope'] == 'evidence' and 'direction' not in row and relevant:
            scoped_gaps.extend(dict(row, direction=direction, scope=scope) for direction, scope in sorted(relevant))
        else:
            scoped_gaps.append(row)
    return dict(segments=added, edges=edges, gaps=scoped_gaps, sources=sources)
