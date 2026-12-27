"""One deliberate hotel break. Flight partition pricing remains a separate decision."""
from __future__ import annotations

import datetime as dt
import time
from zoneinfo import ZoneInfo

from flights import quotes, transfers


class RestError(ValueError):
    pass


INBOUND = ('deplane', 'entry', 'baggage', 'hotel_pickup', 'checkin')
OUTBOUND = ('checkout', 'airport_pickup')
LEADS = ('airport_target', 'checkin_cutoff', 'bag_cutoff', 'security_walk')
VEHICLES = ('hotel_car', 'large_suv', 'van', 'shuttle', 'walk')


def _require(ok):
    if not ok:
        raise RestError('Check the overnight fields, units and evidence scope.')


def _minutes(value):
    _require(type(value) is int and 0 <= value <= 1440)
    return value


def _window(value):
    if value is None:
        return None
    if type(value) is int:
        return (_minutes(value), value)
    _require(isinstance(value, list) and len(value) == 2)
    _require(_minutes(value[0]) <= _minutes(value[1]))
    return tuple(value)


def _overnight(arrival, departure, zone):
    """A local night, or an after-midnight continuation departing before noon."""
    arrival, departure = (at.astimezone(ZoneInfo(zone)) for at in (arrival, departure))
    days = (departure.date() - arrival.date()).days
    return arrival < departure and (days == 1 or (days == 0 and departure.hour < 12))


def _condition(value, reason, failures, gaps):
    _require(value is None or type(value) is bool)
    if value is False:
        failures.append(reason)
    if value is None:
        gaps.append(reason + '_unknown')


def _price(data, label, currency, scope, now, gaps):
    quotes._fields(data, ('kind', 'locator', 'observed_at', 'confidence', 'currency', 'total_minor',
                          'fees_included', 'valid_until'))
    _require(data['kind'] in ('manual', 'hotel' if label == 'hotel' else 'ground'))
    _require(data['fees_included'] is None or type(data['fees_included']) is bool)
    amount = data['total_minor']
    if amount is not None:
        quotes._count(amount)
    fact = quotes.Fact(amount, quotes._currency(data['currency']), data['kind'], data['locator'],
                       data['observed_at'], scope, data['confidence'], data['valid_until'])
    if (fact.confidence != 'confirmed' or amount is None or not data['fees_included']
            or fact.unit != currency or fact.observed_at > now or now >= fact.deadlines()[0]):
        gaps.append(label + '_price_unverified')
        return None
    return amount


def _timeline(arrival, departure, zone, room, durations, minimum, failures, gaps):
    opening, last_checkin, closing = (transfers._instant(room[k], zone) if room[k] is not None else None
                                       for k in ('available_at', 'last_checkin', 'checkout_by'))
    if None in (opening, last_checkin, closing) or None in durations.values():
        gaps.append('timing_unknown')
        return None
    _require(opening <= last_checkin <= closing)
    tz = ZoneInfo(zone)
    def local(at):
        return at.astimezone(tz).isoformat(timespec='minutes')

    def bound(index):
        def minutes(label):
            return durations[label][index]
        lead = max(minutes('airport_target'), max(minutes('checkin_cutoff'), minutes('bag_cutoff'))
                   + minutes('security_walk'))
        to_room = sum(minutes(key) for key in (*INBOUND, 'to_hotel'))
        to_gate = sum(minutes(key) for key in (*OUTBOUND, 'to_airport')) + lead
        access = max(opening, arrival + dt.timedelta(minutes=to_room))
        leave = min(closing - dt.timedelta(minutes=minutes('checkout')),
                    departure - dt.timedelta(minutes=to_gate))
        return dict(room_access=local(access), leave_room=local(leave), airport_lead=lead,
                    usable_minutes=int((leave-access).total_seconds()//60),
                    late=access > last_checkin)
    shortest, longest = bound(1), bound(0)
    if shortest['late']:
        failures.append('late_for_checkin')
    if shortest['usable_minutes'] <= 0:
        failures.append('no_usable_rest')
    elif minimum is None:
        gaps.append('ask_minimum_rest')
    elif shortest['usable_minutes'] < minimum:
        failures.append('below_minimum_rest')
    return {'conservative': shortest, 'optimistic': longest, 'minutes': durations}


def _option(option, data, clock, now, scope):
    arrival, departure, zone = clock
    failures, gaps = [], []
    quotes._fields(option, ('property', 'category', 'suite', 'room_count', 'night', 'available', 'guests', 'child_ages',
                            'beds_ok', 'available_at', 'last_checkin', 'checkout_by', 'cancellation',
                            'hotel', 'to_hotel', 'to_airport'))
    hotel = quotes._token(option['property'])
    category = quotes._token(option['category'])
    preferred = data['preferred']
    tier = 0 if [hotel, category] == preferred else 1 if hotel == preferred[0] else 2
    if tier == 2 and hotel not in data['approved_properties']:
        gaps.append('property_requires_approval')
    night = dt.date.fromisoformat(transfers._date(option['night']))
    morning = night + dt.timedelta(days=1)
    arrival_day = dt.date.fromisoformat(data['arrival']['at'][:10])
    if arrival_day not in (night, morning):
        failures.append('wrong_hotel_night')
    _condition(data['entry_allowed'], 'entry_denied', failures, gaps)
    _condition(data['overnight_essentials'], 'no_overnight_access', failures, gaps)
    if data['baggage'] == 'unknown':
        gaps.append('bag_disposition_unknown')
    if data['arrival']['airport'] != data['departure']['airport']:
        failures.append('airport_change')
    if data['departure']['at'][:10] != morning.isoformat():
        failures.append('not_next_day')
    if not _overnight(arrival, departure, zone):
        failures.append('not_overnight_break')
    if quotes._count(option['room_count']) != 1:
        failures.append('not_one_room')
    _require(type(option['suite']) is bool)
    _condition(option['available'], 'room_unavailable', failures, gaps)
    if (data['suite_required'] or data['child_ages']) and not option['suite']:
        failures.append('suite_required')
    _condition(option['beds_ok'], 'bed_provision', failures, gaps)
    capacity, ages = option['guests'], option['child_ages']
    too_small = capacity is not None and quotes._count(capacity) < len(scope.party)
    different_ages = ages is not None and sorted(map(quotes._count, quotes._list(ages))) != sorted(data['child_ages'])
    if too_small or different_ages:
        failures.append('occupancy')
    elif capacity is None or ages is None:
        gaps.append('occupancy_unknown')
    if quotes._token(option['cancellation']) == 'unknown':
        gaps.append('cancellation_unknown')
    durations = {key: _window(value) for key, value in data['minutes'].items()}
    costs = {'hotel': _price(option['hotel'], 'hotel', data['currency'], scope, now, gaps)}
    for name in ('to_hotel', 'to_airport'):
        ride = option[name]
        quotes._fields(ride, ('mode', 'operating', 'capacity', 'bags', 'restraints', 'minutes', 'quote'))
        mode = ride['mode']
        _require(mode in VEHICLES)
        if mode not in data['allowed_modes']:
            failures.append(name + '_mode')
        _condition(ride['operating'], name + '_not_operating', failures, gaps)
        for key, need in [('capacity', len(scope.party)), ('bags', data['bags']),
                          ('restraints', data['restraints'])]:
            if ride[key] is None:
                if mode != 'walk' and need:
                    gaps.append(name + '_' + key + '_unknown')
            elif quotes._count(ride[key]) < need and mode != 'walk':
                failures.append(name + '_' + key)
        durations[name] = _window(ride['minutes'])
        costs[name] = _price(ride['quote'], name, data['currency'], scope, now, gaps)
    timeline = _timeline(arrival, departure, zone, option, durations, data['minimum_minutes'], failures, gaps)
    total = None if None in costs.values() else quotes._count(sum(costs.values()))
    return dict(property=hotel, category=category, tier=tier, reasons=failures, gaps=gaps,
                state='rejected' if failures else 'conditional' if gaps else 'verified',
                timeline=timeline, costs=costs, ground_and_hotel_minor=total, currency=data['currency'],
                evidence=option)


def evaluate(data, *, now=None):
    """Evaluate supplied room packages in policy order, not headline-price order."""
    try:
        quotes._fields(data, ('arrival', 'departure', 'party', 'child_ages', 'bags', 'restraints',
                              'market', 'currency', 'entry_allowed', 'overnight_essentials', 'baggage',
                              'minimum_minutes', 'minutes', 'preferred', 'approved_properties',
                              'allowed_modes', 'suite_required', 'options'))
        now = int(time.time()) if now is None else quotes._count(now)
        arrival, departure = map(transfers._event, (data['arrival'], data['departure']))
        zone = data['arrival']['zone']
        if data['arrival']['airport'] == data['departure']['airport']:
            _require(zone == data['departure']['zone'])
        party = quotes._ids(data['party'])
        ages = quotes._list(data['child_ages'])
        _require(len(ages) < len(party) and all(quotes._count(age) <= 17 for age in ages))
        _require(quotes._count(data['restraints']) <= len(ages))
        quotes._count(data['bags'])
        quotes._currency(data['currency'])
        _require(data['baggage'] in ('collect', 'through', 'carry_on', 'unknown'))
        _require(type(data['suite_required']) is bool)
        if data['minimum_minutes'] is not None:
            _minutes(data['minimum_minutes'])
        quotes._fields(data['minutes'], INBOUND + OUTBOUND + LEADS)
        _require(len(quotes._list(data['preferred'])) == 2)
        for key in data['preferred'] + quotes._list(data['approved_properties']):
            quotes._token(key)
        _require(set(quotes._ids(data['allowed_modes'])) <= set(VEHICLES))
        _require(1 <= len(quotes._list(data['options'])) <= 32)
        legs = tuple(data[k]['segment'] for k in ('arrival','departure'))
        _require(legs[0] != legs[1])
        scope = quotes.Scope('overnight', legs, party, quotes._token(data['market']), 'supplied', data['arrival']['at'][:10])
        rows = [_option(option, data, (arrival, departure, zone), now, scope) for option in data['options']]
        rows.sort(key=lambda row: (('verified','conditional','rejected').index(row['state']), row['tier']))
        pending_preference = rows[0]['state'] == 'verified' and rows[0]['tier'] == 2 and any(
            row['tier'] < 2 and row['state'] == 'conditional' for row in rows)
        selected = 0 if rows[0]['state'] == 'verified' and not pending_preference else None
        return dict(options=rows, selected=selected, pending_preference=pending_preference,
                    basis='supplied-only', party=party,
                    arrival=data['arrival'], departure=data['departure'], baggage=data['baggage'],
                    minimum_minutes=data['minimum_minutes'], air_included=False)
    except (quotes.QuoteError, transfers.TransferError, OverflowError) as exc:
        raise RestError('Invalid or out-of-scope overnight evidence.') from exc
