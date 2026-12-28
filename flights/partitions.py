"""Persistent ticket designs over selected physical paths; no seller or fare I/O."""
from __future__ import annotations

from itertools import product
import json

from flights import network, routes
from flights.storage import Storage


_SCHEMA = (
    'CREATE TABLE IF NOT EXISTS partition_plans ('
    'id TEXT PRIMARY KEY, network TEXT NOT NULL REFERENCES network_heads(id) ON DELETE CASCADE, '
    'run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, revision INTEGER NOT NULL, '
    'inputs TEXT NOT NULL, count INTEGER NOT NULL)',
    'CREATE TABLE IF NOT EXISTS partition_designs ('
    'plan TEXT NOT NULL REFERENCES partition_plans(id) ON DELETE CASCADE, position INTEGER NOT NULL, '
    'id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(plan,position), UNIQUE(plan,id))',
)
_PAGE = 40


def _check(ok, reason='Invalid partition request. Check the operation guide.'):
    if not ok:
        raise routes.RouteError(reason)


def _selected(db, request, handle, paths):
    _check(isinstance(paths, dict) and {'outbound'} <= paths.keys() <= {'outbound', 'return'})
    _check(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='network_heads'").fetchone(),
           'Start a network checkpoint before designing tickets.')
    head = network._load(db, request, handle)
    expected = {'outbound', 'return'} if head['inputs']['trip']['return_date'] is not None else {'outbound'}
    _check(paths.keys() == expected, 'Select one active physical path for every requested direction.')
    selected, directions = {}, {}
    for direction in ('outbound', 'return'):
        if direction not in paths:
            continue
        path = network._item(db, handle, 'paths', paths[direction])
        _check(path['direction'] == direction, 'Selected path has the wrong direction.')
        _check(1 <= len(path['segments']) <= 3, 'Select a physical path within the connection cap.')
        selected[direction] = path
        directions[direction] = [network._item(db, handle, 'flights', ref) for ref in path['segments']]
    return head, selected, directions


def _party(value, directions):
    days = sorted({flight['date'] for flights in directions.values() for flight in flights})
    _check(isinstance(value, list) and value, 'Supply the complete party with anonymous traveler references.')
    refs, result = set(), []
    for member in value:
        _check(isinstance(member, dict) and member.keys() == {'traveler_ref', 'kind', 'ages'})
        ref = routes._code(member['traveler_ref'])
        _check(ref not in refs, 'Use a unique reference for each traveler.')
        refs.add(ref)
        kind, ages = member['kind'], member['ages']
        _check(kind in ('adult', 'child') and isinstance(ages, dict) and ages.keys() == set(days),
               'Give each traveler an age on every actual local flight departure day.')
        previous = None
        for day in days:
            age = ages[day]
            _check((kind == 'adult' and age is None) or
                   (type(age) is int and (18 <= age <= 120 if kind == 'adult' else 0 <= age <= 120)
                    and (kind != 'child' or day != days[0] or age < 18)),
                   'Use necessary child ages or adult ages/null, never dates of birth.')
            if age is not None and previous is not None:
                old_day, old_age = previous
                elapsed = (routes._date(day) - routes._date(old_day)).days
                _check(old_age <= age <= old_age + (elapsed + 364) // 365,
                       'Traveler ages conflict across the actual departure dates.')
            if age is not None:
                previous = day, age
        result.append(dict(traveler_ref=ref, kind=kind, ages={day: ages[day] for day in days}))
    _check(any(member['kind'] == 'adult' for member in result), 'Keep the whole party with an adult.')
    return sorted(result, key=lambda member: member['traveler_ref'])


def _nights(value, directions):
    _check(isinstance(value, dict) and {'outbound'} <= value.keys() <= directions.keys())
    result = {}
    for direction, flights in directions.items():
        indices = value.get(direction, [])
        _check(isinstance(indices, list) and all(type(i) is int and 0 <= i < len(flights) - 1 for i in indices)
               and len(indices) == len(set(indices)), 'Use unique zero-based connection boundary indices for nights.')
        result[direction] = sorted(indices)
    return result


def _blocks(flights, mask):
    blocks, start = [], 0
    for index in range(len(flights) - 1):
        if mask & (1 << index):
            blocks.append(flights[start:index + 1])
            start = index + 1
    blocks.append(flights[start:])
    return blocks


def _matchings(left, right):
    """All partial bipartite matchings, with unpaired blocks as one-way tickets."""
    def walk(index, remaining, tickets):
        if index == len(left):
            yield tickets + [[right[i]] for i in remaining]
            return
        yield from walk(index + 1, remaining, tickets + [[left[index]]])
        for i in remaining:
            yield from walk(index + 1, tuple(j for j in remaining if j != i),
                            tickets + [[left[index], right[i]]])
    yield from walk(0, tuple(range(len(right))), [])


def _boundary(first, onward, independent, intentional):
    reasons = []
    arrival, departure = routes._clock(first['arrival']), routes._clock(onward['departure'])
    if first['destination'] != onward['origin']:
        reasons.append('airport-change')
    if arrival and departure and 'arrival' not in first['conflicts']:
        local_arrival = arrival.astimezone(departure.tzinfo) if first['arrival'].endswith('Z') else arrival
        actual_night = departure.date() > local_arrival.date()
        if intentional and not actual_night:
            reasons.append('night-not-supported-by-clocks')
        elapsed = (departure - arrival).total_seconds() / 60
        if elapsed <= 0:
            reasons.append('onward-not-after-arrival')
        if independent and elapsed < 120:
            reasons.append('independent-below-120-minutes')
        if not intentional and elapsed >= 24 * 60:
            reasons.append('extended-wait-rest-unverified')
    label = ('overnight_' if intentional else '') + ('independent' if independent else 'protected')
    if label == 'independent':
        label = 'same_day_independent'
    return label, reasons


def _ticket(blocks, nights):
    slices = []
    for direction, flights, start in blocks:
        beginning = 0
        for index in range(len(flights) - 1):
            label, _ = _boundary(flights[index], flights[index + 1], False,
                                 start + index in nights[direction])
            if label == 'overnight_protected':
                slices.append(flights[beginning:index + 1])
                beginning = index + 1
        slices.append(flights[beginning:])
    shape = 'one_way'
    if len(slices) == 2 and slices[0][0]['origin'] == slices[1][-1]['destination'] \
            and slices[0][-1]['destination'] == slices[1][0]['origin']:
        shape = 'return'
    elif len(slices) > 1:
        shape = 'multi_city'
    refs = [[flight['id'] for flight in portion] for portion in slices]
    return dict(id='ticket-' + network._digest([shape, refs])[:40],
                segments=[ref for portion in refs for ref in portion], shape=shape, slices=refs)


def _designs(plan, paths, directions, nights):
    names = tuple(directions)
    journey_failures = []
    if 'return' in directions:
        arrival = routes._clock(directions['outbound'][-1]['arrival'])
        departure = routes._clock(directions['return'][0]['departure'])
        if arrival and departure and 'arrival' not in directions['outbound'][-1]['conflicts'] and departure <= arrival:
            journey_failures.append('return-not-after-outbound')
    for masks in product(*(range(1 << (len(directions[name]) - 1)) for name in names)):
        boundaries, reasons, portions = {}, list(journey_failures), {}
        for name, mask in zip(names, masks):
            flights = directions[name]
            boundaries[name] = []
            reasons.extend(paths[name]['reasons'])
            for index, (first, onward) in enumerate(zip(flights, flights[1:])):
                label, failures = _boundary(first, onward, bool(mask & (1 << index)), index in nights[name])
                boundaries[name].append(label)
                reasons.extend(failures)
            start, portions[name] = 0, []
            for block in _blocks(flights, mask):
                portions[name].append((name, block, start))
                start += len(block)
        for grouping in _matchings(portions['outbound'], portions.get('return', [])):
            tickets = [_ticket(blocks, nights) for blocks in grouping]
            tickets.sort(key=lambda ticket: ticket['segments'])
            state = 'rejected' if any(paths[name]['state'] == 'rejected' for name in names) or any(
                reason in reasons for reason in ('airport-change', 'onward-not-after-arrival',
                                                 'independent-below-120-minutes', 'return-not-after-outbound',
                                                 'night-not-supported-by-clocks')) else 'conditional'
            gaps = ['seller-protection-unconfirmed', 'cabin-and-party-fit-unverified']
            if len(tickets) > 1:
                gaps.append('separate-ticket-price-clocks-unverified')
            independent = any('independent' in label for vector in boundaries.values() for label in vector)
            if independent:
                gaps.extend(['separate-ticket-failure-exposure', 'entry-baggage-transfer-and-cutoffs-unverified'])
            if 'extended-wait-rest-unverified' in reasons or any(
                    label.startswith('overnight_') for vector in boundaries.values() for label in vector):
                gaps.append('hotel-and-ground-feasibility-unverified')
            yield dict(id='design-' + network._digest([plan, boundaries, tickets])[:40], tickets=tickets,
                       boundaries=boundaries, state=state, reasons=list(dict.fromkeys(reasons)), gaps=gaps,
                       protection='design-only', pricing='not-requested')


def _load(db, request, plan_id):
    _check(isinstance(plan_id, str))
    _check(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='partition_plans'").fetchone(),
           'Plan ticket partitions before inspecting them.')
    row = db.execute('SELECT network,inputs,count FROM partition_plans WHERE id=? AND run_id=? AND revision=?',
                     (plan_id, request['run_id'], request['revision'])).fetchone()
    _check(row, 'Missing or stale partition plan. Select active network paths and replan.')
    inputs = json.loads(row[1])
    head, paths, directions = _selected(db, request, row[0], inputs['paths'])
    return dict(plan_id=plan_id, network_id=row[0], inputs=inputs, count=row[2]), head, paths, directions


def _summary(plan, head):
    inventory = network._summary(head)
    return dict(plan_id=plan['plan_id'], network_id=plan['network_id'], paths=plan['inputs']['paths'],
                design_count=plan['count'], progress='enumerated', pricing='not-requested',
                network_progress=inventory['progress'], coverage=inventory['coverage'],
                observed_at=inventory['observed_at'])


def _decision(db, head, paths, design, explicit):
    checks = {}
    for name, path in paths.items():
        vector = design['boundaries'][name]
        independent = any('independent' in label for label in vector)
        night = any(label.startswith('overnight_') for label in vector)
        protection = ('overnight_' if night else '') + ('independent' if independent else 'protected')
        if protection == 'independent':
            protection = 'same_day_independent'
        checks[name] = network._pricing(db, head, path, protection, explicit)
    return dict(design, pricing_checks=checks,
                price_eligible=design['state'] != 'rejected' and all(check['eligible'] for check in checks.values()))


def _item(db, plan_id, design_id):
    _check(isinstance(design_id, str))
    row = db.execute('SELECT payload FROM partition_designs WHERE plan=? AND id=?', (plan_id, design_id)).fetchone()
    _check(row, 'Unknown ticket design in this plan.')
    return json.loads(row[0])


def resolve(store, request, plan_id, design_id):
    """Rebind a seller request to its active plan; reject deferred work before I/O."""
    db = store.connection
    plan, head, paths, directions = _load(db, request, plan_id)
    data = request['payload']
    if 'network_id' in data:
        _check(data['network_id'] == plan['network_id'], 'Selected network differs from the partition plan.')
    if 'paths' in data:
        _check(data['paths'] == plan['inputs']['paths'], 'Selected active paths differ from the partition plan.')
    if 'party' in data:
        _check(_party(data['party'], directions) == plan['inputs']['party'], 'Selected party differs from the partition plan.')
    design = _decision(db, head, paths, _item(db, plan_id, design_id), plan['inputs']['include_reserve'])
    _check(design['price_eligible'], 'Ticket design is deferred or excluded. Inspect its pricing checks.')
    return directions, plan['inputs']['party'], design


def run(store, request):
    data = request['payload']
    action = data.get('action')
    fields = {'plan': {'action', 'network_id', 'paths', 'party', 'include_reserve', 'nights'},
              'page': {'action', 'plan_id'}, 'inspect': {'action', 'plan_id', 'design_id'}}
    _check(isinstance(action, str) and action in fields)
    _check(fields[action] <= data.keys() <= fields[action] | ({'offset'} if action == 'page' else set()))
    with store.transaction() as db:
        if action == 'plan':
            key = 'partitions:' + network._digest([request['run_id'], request['revision'], request['request_id']])
            prior = db.execute('SELECT payload FROM storage_records WHERE id=? AND run_id=?',
                               (key, request['run_id'])).fetchone()
            if prior:
                saved = json.loads(prior[0])
                _check(saved['request'] == network._digest(request), 'Partition request ID conflict.')
                return dict(saved['result'], historical=True)
            head, paths, directions = _selected(db, request, data['network_id'], data['paths'])
            _check(type(data['include_reserve']) is bool)
            inputs = dict(paths=data['paths'], party=_party(data['party'], directions),
                          include_reserve=data['include_reserve'], nights=_nights(data['nights'], directions))
            for sql in _SCHEMA:
                db.execute(sql)
            plan_id = 'plan-' + network._digest([head['network_id'], inputs])
            existing = db.execute('SELECT count FROM partition_plans WHERE id=?', (plan_id,)).fetchone()
            if existing:
                count = existing[0]
            else:
                db.execute('INSERT INTO partition_plans VALUES (?,?,?,?,?,0)',
                           (plan_id, head['network_id'], request['run_id'], request['revision'], network._json(inputs)))
                count = 0
                for position, design in enumerate(_designs(plan_id, paths, directions, inputs['nights'])):
                    db.execute('INSERT INTO partition_designs VALUES (?,?,?,?)',
                               (plan_id, position, design['id'], network._json(design)))
                    count = position + 1
                db.execute('UPDATE partition_plans SET count=? WHERE id=?', (count, plan_id))
            result = _summary(dict(plan_id=plan_id, network_id=head['network_id'], inputs=inputs, count=count), head)
            db.execute('INSERT INTO storage_records VALUES (?,?,?,?)',
                       (key, request['run_id'], 'partition-request', network._json(dict(request=network._digest(request), result=result))))
            return result
        plan, head, paths, _ = _load(db, request, data['plan_id'])
        if action == 'inspect':
            design = _item(db, plan['plan_id'], data['design_id'])
            return dict(_summary(plan, head), design=_decision(db, head, paths, design, plan['inputs']['include_reserve']))
        offset = data.get('offset', 0)
        _check(type(offset) is int and 0 <= offset <= plan['count'])
        rows, size = [], 0
        for raw, in db.execute('SELECT payload FROM partition_designs WHERE plan=? AND position>=? ORDER BY position LIMIT ?',
                               (plan['plan_id'], offset, _PAGE)):
            design = _decision(db, head, paths, json.loads(raw), plan['inputs']['include_reserve'])
            encoded = network._json(design)
            if size + len(encoded) > 180000:
                break
            rows.append(design)
            size += len(encoded)
        end = offset + len(rows)
        return dict(_summary(plan, head), rows=rows, next_offset=end if end < plan['count'] else None)


def execute(request):
    with Storage() as store:
        return run(store, request)
