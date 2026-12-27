"""Pure, sanitized calendar expansion; no clock, storage, provider or browser reads."""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flights.intent import IntentError, resolve

SCHEMA = 'flights.dates/v1'
DAY = dt.timedelta(days=1)
UTC = dt.timezone.utc


class DateError(ValueError):
    """Invalid date input. Messages deliberately do not echo supplied values."""


def _object(value, allowed, required=()):
    if (not isinstance(value, dict) or value.keys() - set(allowed)
            or set(required) - value.keys()):
        raise DateError('Unsupported or missing date fields.')
    return value


def _date(value):
    try:
        parsed = dt.date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except (ValueError, TypeError):
        raise DateError('Use an ISO local calendar date.') from None


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise DateError('Date quantity is outside the supported integer range.')
    return value


def _code(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}', value, re.ASCII):
        raise DateError('Use a short non-identifying date reference.')
    return value


def _zone(value):
    try:
        if not isinstance(value, str):
            raise ValueError
        return ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        raise DateError('Use an available IANA time zone.') from None


def _shift(date, days):
    try:
        return date + dt.timedelta(days=days)
    except OverflowError:
        raise DateError('The date window exceeds the supported calendar.') from None


def _issue(issues, code, field, reason):
    item = {'code': code, 'field': field, 'reason': reason}
    if item not in issues:
        issues.append(item)


def _event(value):
    _object(value, {'day_offset', 'time', 'zone', 'offset'}, {'day_offset', 'zone'})
    result = {'day_offset': _integer(value['day_offset'], -2, 14), 'zone': _zone(value['zone'])}
    if 'time' in value:
        if not isinstance(value['time'], str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value['time']):
            raise DateError('Use a local clock time in HH:MM format.')
        result['time'] = dt.time.fromisoformat(value['time'])
    if 'offset' in value:
        offset = value['offset']
        if not isinstance(offset, str) or not re.fullmatch(r'[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]', offset):
            raise DateError('Use a numeric UTC offset in signed HH:MM format.')
        if offset == '-00:00':
            raise DateError('An unknown negative-zero offset is not a resolved UTC offset.')
        minutes = int(offset[1:3]) * 60 + int(offset[4:])
        result['offset'] = dt.timedelta(minutes=minutes if offset[0] == '+' else -minutes)
    return result


def _paths(value, zones, round_trip):
    if not isinstance(value, list) or len(value) > 16:
        raise DateError('Supply at most sixteen bounded path templates.')
    result, seen = [], set()
    for path in value:
        _object(path, {'path_ref', 'outbound', 'return'}, {'path_ref', 'outbound'})
        ref = _code(path['path_ref'])
        if ref in seen or (not round_trip and 'return' in path):
            raise DateError('Duplicate path or return path on a one-way trip.')
        seen.add(ref)
        item = {'path_ref': ref}
        for direction in ('outbound', 'return'):
            if direction not in path:
                continue
            segments = path[direction]
            if not isinstance(segments, list) or not 1 <= len(segments) <= 2:
                raise DateError('Each direction needs one or two actual flight segments.')
            item[direction] = []
            for segment in segments:
                _object(segment, {'source', 'departure', 'arrival'}, {'source', 'departure', 'arrival'})
                item[direction].append({'source': _code(segment['source']),
                                        'departure': _event(segment['departure']),
                                        'arrival': _event(segment['arrival'])})
            start, end = ('origin', 'destination') if direction == 'outbound' else ('destination', 'origin')
            if (item[direction][0]['departure']['day_offset'] != 0
                    or item[direction][0]['departure']['zone'].key != zones[start].key
                    or item[direction][-1]['arrival']['zone'].key != zones[end].key):
                raise DateError('Path endpoints must use the supplied airport zones and departure-day anchor.')
            if any(a['arrival']['zone'].key != b['departure']['zone'].key
                   for a, b in zip(item[direction], item[direction][1:])):
                raise DateError('Adjacent path events must share the connection time zone.')
        result.append(item)
    return result


def _ages(value, party):
    if not isinstance(value, list) or len(value) > 20:
        raise DateError('Supply bounded sanitized age windows, never birth dates.')
    refs = {member['traveler_ref'] for member in party}
    result = {}
    for entry in value:
        _object(entry, {'traveler_ref', 'valid_from', 'valid_through', 'age', 'changes'},
                {'traveler_ref', 'valid_from', 'valid_through', 'age', 'changes'})
        ref = _code(entry['traveler_ref'])
        first, last = _date(entry['valid_from']), _date(entry['valid_through'])
        age = _integer(entry['age'], 0, 120)
        if ref not in refs or ref in result or first > last:
            raise DateError('Age windows need unique party references and ordered bounds.')
        changes = entry['changes']
        if not isinstance(changes, list) or len(changes) > 4:
            raise DateError('Supply a bounded list of age changes in the travel window.')
        timeline, previous = [(first, age)], first
        for change in changes:
            _object(change, {'on', 'age'}, {'on', 'age'})
            on, new_age = _date(change['on']), _integer(change['age'], 0, 120)
            if not previous < on <= last or new_age != age + 1:
                raise DateError('Age changes must be ordered single-year increments within the window.')
            timeline.append((on, new_age))
            previous, age = on, new_age
        result[ref] = (first, last, timeline)
    return result


def _age_on(window, date):
    if date is None or not window[0] <= date <= window[1]:
        return None
    age = window[2][0][1]
    for on, changed in window[2][1:]:
        if on > date:
            break
        age = changed
    return age


def _party(request, windows, outbound, returning):
    result, unresolved = [], []
    for member in request.get('party', []):
        item = dict(member)
        for direction, date in (('outbound', outbound), ('return', returning)):
            if direction == 'return' and request['trip_type'] == 'one_way':
                continue
            field = 'age_' + direction
            if member['traveler_ref'] in windows:
                age = _age_on(windows[member['traveler_ref']], date)
            else:
                anchor = request.get(direction + '_date')
                known_anchor = direction == 'return' or request['anchor_kind'] == 'home_departure'
                age = member.get(field) if known_anchor and date is not None and date.isoformat() == anchor else None
            item[field] = age
            if age is None:
                unresolved.append('age_window_unverified')
        result.append(item)
    return result, unresolved


def _stamp(template, departure_date, source):
    date = _shift(departure_date, template['day_offset'])
    zone = template['zone']
    result = {'date': date.isoformat(), 'time': None, 'zone': zone.key,
              'offset': None, 'utc': None, 'source': source}
    if 'time' not in template:
        return result, None, 'time_missing'
    local = dt.datetime.combine(date, template['time'])
    result['time'] = template['time'].isoformat(timespec='minutes')
    possible = {}
    try:
        for fold in (0, 1):
            instant = local.replace(tzinfo=zone, fold=fold)
            utc = instant.astimezone(UTC)
            if utc.astimezone(zone).replace(tzinfo=None) == local:
                possible[utc] = instant
    except (ValueError, OverflowError):
        raise DateError('A path time exceeds the supported calendar.') from None
    if not possible:
        return result, None, 'nonexistent_local_time'
    if 'offset' in template:
        possible = {utc: instant for utc, instant in possible.items() if instant.utcoffset() == template['offset']}
        if not possible:
            return result, None, 'offset_zone_mismatch'
    if len(possible) != 1:
        return result, None, 'ambiguous_local_time'
    utc, instant = next(iter(possible.items()))
    result.update(offset=instant.isoformat()[len(local.isoformat()):], utc=utc.isoformat(),
                  offset_source='supplied' if 'offset' in template else 'iana_unique')
    return result, utc, None


def _journey(segments, departure_date):
    result, unresolved, failures, previous = [], [], [], None
    endpoints = {}
    for segment in segments:
        row = {}
        for kind in ('departure', 'arrival'):
            stamp, instant, problem = _stamp(segment[kind], departure_date, segment['source'])
            row[kind] = stamp
            if problem:
                unresolved.append(problem)
            if previous is not None and instant is not None and instant <= previous:
                failures.append('nonpositive_path_time')
            # Do not compare nonadjacent events across an unresolved time.
            previous = instant
            if kind == 'departure':
                endpoints.setdefault('departure', (stamp, instant))
            else:
                endpoints['arrival'] = (stamp, instant)
        result.append(row)
    return result, endpoints, unresolved, failures


def _bounds(request, zones, dates, endpoints):
    failures, unresolved = [], []
    for bound in request.get('hard_bounds', []):
        direction, kind = bound['direction'], bound['kind']
        event, relation = kind.split('_')
        stamp, actual = endpoints.get(direction, {}).get(event, (None, None))
        try:
            limit = dt.datetime.fromisoformat(bound['at']).astimezone(UTC)
        except OverflowError:
            raise DateError('A hard bound exceeds the supported calendar.') from None
        if actual is not None:
            if (relation == 'before' and actual > limit) or (relation == 'after' and actual < limit):
                failures.append('hard_bound_violation')
            continue
        date = _date(stamp['date']) if stamp else dates.get((direction, event))
        endpoint = ('origin' if direction == 'outbound' else 'destination') if event == 'departure' else ('destination' if direction == 'outbound' else 'origin')
        try:
            limit_date = limit.astimezone(zones[endpoint]).date()
        except OverflowError:
            raise DateError('A hard bound exceeds the supported calendar.') from None
        if date is not None and ((relation == 'before' and date > limit_date) or (relation == 'after' and date < limit_date)):
            failures.append('hard_bound_violation')
        else:
            unresolved.append('hard_time_unverified')
    return failures, unresolved


def expand(payload):
    """Expand paired anchors and supplied path templates without fetching evidence."""
    _object(payload, {'request', 'policy', 'zones', 'evaluation_date', 'horizons', 'paths', 'age_boundaries'},
            {'request', 'zones', 'evaluation_date'})
    try:
        resolved = resolve({key: payload[key] for key in ('request', 'policy') if key in payload})
    except IntentError as exc:
        raise DateError(str(exc)) from None
    except OverflowError:
        raise DateError('An intent time exceeds the supported calendar.') from None
    request, issues = resolved['request'], list(resolved['issues'])
    if request.get('trip_type') == 'one_way' and 'nights' in request:
        _issue(issues, 'nights_requires_return', 'nights', 'Destination nights need a destination departure date.')
    zone_input = _object(payload['zones'], {'origin', 'destination'}, {'origin', 'destination'})
    zones = {key: _zone(value) for key, value in zone_input.items()}
    today = _date(payload['evaluation_date'])
    round_trip = request.get('trip_type') == 'round_trip'
    paths = _paths(payload.get('paths', []), zones, round_trip)
    age_windows = _ages(payload.get('age_boundaries', []), request.get('party', []))
    horizons = {}
    for direction, horizon in _object(payload.get('horizons', {}), {'outbound', 'return'}).items():
        _object(horizon, {'first', 'last'}, {'first', 'last'})
        first, last = _date(horizon['first']), _date(horizon['last'])
        if first > last or (direction == 'return' and not round_trip):
            raise DateError('Sale horizons need ordered bounds for a requested direction.')
        horizons[direction] = (first, last)
    for bound in request.get('hard_bounds', []):
        if bound['direction'] == 'return' and not round_trip:
            _issue(issues, 'trip_type_conflict', 'hard_bounds', 'A one-way request cannot constrain a return journey.')
    result = {'schema': SCHEMA, 'status': 'needs_input', 'resolved_intent': resolved,
              'seeds': [], 'candidates': [], 'clipped': [], 'unavailable': [], 'issues': issues,
              'counts': {}}
    essentials = {'outbound_date', 'trip_type', 'date_mode', 'anchor_kind'}
    if essentials - request.keys() or (round_trip and 'return_date' not in request):
        result['counts'] = {'seeds': 0, 'candidates': 0, 'clipped': 0, 'unavailable': 0,
                            'unresolved': 0, 'issues': len(issues)}
        return result
    base_out = _date(request['outbound_date'])
    base_return = _date(request['return_date']) if round_trip else None
    before, after = (request['date_window'][key] for key in ('before', 'after'))
    if request['date_mode'] == 'exact':
        before = after = 0
    out_window = (_shift(base_out, -before), _shift(base_out, after))
    return_window = (_shift(base_return, -before), _shift(base_return, after)) if round_trip else None
    for member in request.get('party', []):
        window = age_windows.get(member['traveler_ref'])
        if window:
            for direction, date in (('outbound', base_out), ('return', base_return)):
                if date is None or (direction == 'outbound' and request['anchor_kind'] == 'destination_arrival'):
                    continue
                age = _age_on(window, date)
                if age is not None and 'age_' + direction in member and member['age_' + direction] != age:
                    _issue(issues, 'party_age_conflict', 'age_boundaries', 'The age window disagrees with the supplied anchor-date age.')
    candidates, unavailable = {}, {}

    def missing_days(outbound, returning, seed_offset):
        for direction, date in (('outbound', outbound), ('return', returning)):
            if date is None or direction not in horizons:
                continue
            first, last = horizons[direction]
            if date < first or date > last:
                key = (direction, date)
                entry = unavailable.setdefault(key, {'direction': direction, 'date': date.isoformat(),
                                                      'reason': 'before_sale_horizon' if date < first else 'after_sale_horizon',
                                                      'seed_offsets': []})
                if seed_offset not in entry['seed_offsets']:
                    entry['seed_offsets'].append(seed_offset)

    for offset in range(-before, after + 1):
        anchor, returning = _shift(base_out, offset), _shift(base_return, offset) if round_trip else None
        seed = {'offset': offset, 'outbound_anchor': anchor.isoformat(),
                'return_anchor': returning.isoformat() if returning else None}
        result['seeds'].append(seed)
        for path in paths or [None]:
            arrival_offset = path['outbound'][-1]['arrival']['day_offset'] if path else None
            departure = (_shift(anchor, -arrival_offset) if request['anchor_kind'] == 'destination_arrival' and path
                         else anchor if request['anchor_kind'] == 'home_departure' else None)
            arrival = _shift(departure, arrival_offset) if path else anchor if request['anchor_kind'] == 'destination_arrival' else None
            variants = [(departure, returning, 'seed')]
            if round_trip and 'nights' in request and arrival is not None and (returning - arrival).days != request['nights']:
                if departure is not None:
                    earlier = _shift(returning, -request['nights'] - arrival_offset)
                    variants = [(earlier, returning, 'earlier_departure' if earlier < departure else 'later_departure'),
                                (departure, _shift(arrival, request['nights']),
                                 'later_return' if _shift(arrival, request['nights']) > returning else 'earlier_return')]
                else:
                    variants = [(None, _shift(arrival, request['nights']), 'preserve_nights')]
            for outbound, ret, adjustment in variants:
                actual_arrival = _shift(outbound, arrival_offset) if path else arrival
                actual_anchor = outbound if request['anchor_kind'] == 'home_departure' else actual_arrival
                failures, unresolved = [], []
                missing_days(outbound, ret, offset)
                if (actual_anchor is not None and not out_window[0] <= actual_anchor <= out_window[1]
                        or ret is not None and not return_window[0] <= ret <= return_window[1]):
                    failures.append('exact_anchor_conflict' if request['date_mode'] == 'exact' else 'outside_approved_window')
                if outbound is not None and outbound < today:
                    failures.append('past_departure')
                if outbound is None:
                    unresolved.append('departure_date_unverified')
                nights = (ret - actual_arrival).days if ret is not None and actual_arrival is not None else None
                if nights is not None and nights < 0:
                    failures.append('negative_destination_nights')
                if 'nights' in request and round_trip and nights is None:
                    unresolved.append('destination_nights_unverified')
                journeys, endpoints = {}, {}
                for direction, date in (('outbound', outbound), ('return', ret)):
                    if path and direction in path and date is not None:
                        journey, events, gaps, invalid = _journey(path[direction], date)
                        journeys[direction], endpoints[direction] = journey, events
                        unresolved.extend(gaps)
                        failures.extend(invalid)
                dates = {('outbound', 'departure'): outbound, ('outbound', 'arrival'): actual_arrival,
                         ('return', 'departure'): ret}
                invalid, gaps = _bounds(request, zones, dates, endpoints)
                failures.extend(invalid)
                unresolved.extend(gaps)
                stay_minutes = None
                arrival_instant = endpoints.get('outbound', {}).get('arrival', (None, None))[1]
                return_instant = endpoints.get('return', {}).get('departure', (None, None))[1]
                if arrival_instant is not None and return_instant is not None:
                    stay_minutes = int((return_instant - arrival_instant).total_seconds() // 60)
                    if stay_minutes < 0:
                        failures.append('return_precedes_destination_arrival')
                outbound_instant = endpoints.get('outbound', {}).get('departure', (None, None))[1]
                if outbound_instant is not None and return_instant is not None:
                    if return_instant <= outbound_instant:
                        failures.append('return_precedes_departure')
                if failures:
                    result['clipped'].append({'seed_offset': offset, 'path_ref': path['path_ref'] if path else None,
                                              'outbound_date': outbound.isoformat() if outbound else None,
                                              'return_date': ret.isoformat() if ret else None,
                                              'adjustment': adjustment, 'reasons': sorted(set(failures))})
                    if 'exact_anchor_conflict' in failures and 'nights' in request:
                        _issue(issues, 'fixed_nights_conflict', 'nights', 'Fixed anchors and destination nights conflict; do not shorten the stay.')
                    continue
                party, gaps = _party(request, age_windows, outbound, ret)
                unresolved.extend(gaps)
                disclosures = []
                if round_trip and nights is None:
                    disclosures.append('actual_destination_nights_unknown')
                if stay_minutes is not None and 0 <= stay_minutes < 1440:
                    disclosures.append('near_midnight_short_stay' if nights else 'short_destination_stay')
                for member, original in zip(party, request.get('party', [])):
                    ages = [member.get('age_' + direction) for direction in ('outbound', 'return')]
                    if any(age is not None and age != original.get('age_' + direction)
                           for age, direction in zip(ages, ('outbound', 'return'))) or (
                            None not in ages and ages[0] != ages[1]):
                        disclosures.append('age_changed_verify_carrier_rules')
                        break
                key = (path['path_ref'] if path else None, outbound, ret, actual_arrival)
                entry = candidates.get(key)
                if entry is not None:
                    if offset not in entry['seed_offsets']:
                        entry['seed_offsets'].append(offset)
                    if adjustment not in entry['adjustments']:
                        entry['adjustments'].append(adjustment)
                    continue
                candidates[key] = {'path_ref': path['path_ref'] if path else None,
                                   'outbound_date': outbound.isoformat() if outbound else None,
                                   'arrival_date': actual_arrival.isoformat() if actual_arrival else None,
                                   'return_date': ret.isoformat() if ret else None, 'nights': nights,
                                   'destination_stay_minutes': stay_minutes, 'disclosures': disclosures,
                                   'party': party, 'journeys': journeys, 'seed_offsets': [offset],
                                   'adjustments': [adjustment], 'unresolved': sorted(set(unresolved)),
                                   'status': 'needs_input' if unresolved else 'ok'}
    result['candidates'] = list(candidates.values())
    result['unavailable'] = list(unavailable.values())
    unresolved_count = sum(bool(row['unresolved']) for row in result['candidates'])
    if unresolved_count:
        _issue(issues, 'candidate_details_unverified', 'candidates', 'Resolve the listed age, time or destination-stay gaps before pricing those candidates.')
    result['status'] = 'needs_input' if issues else 'ok'
    result['counts'] = {'seeds': len(result['seeds']), 'candidates': len(candidates),
                        'clipped': len(result['clipped']), 'unavailable': len(unavailable),
                        'unresolved': unresolved_count, 'issues': len(issues)}
    return result
