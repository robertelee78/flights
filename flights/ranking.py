"""Join scoped itinerary research, not hand-entered scores or recommendations."""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import time

from flights import connections, intent, inventory, layout, ordering, quotes, seats, snapshots
from flights.storage import Storage


class RankingError(ValueError):
    pass


def _require(ok, message='Invalid comparison input. Check the itinerary and its evidence scopes.'):
    if not ok:
        raise RankingError(message)


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]


def _time(value):
    return datetime.fromisoformat(value) if value else None


def _product(features):
    seat = features.get('seat_type')
    if seat in ('lie_flat', 'suite'):
        return 0 if features.get('direct_aisle_access') else 1
    return {'angled_flat': 2, 'recliner': 2, 'standard': 3}.get(seat, 4)


def _packet(data, requested, now):
    quotes._fields(data, ('layout','directions','rules','rights'))
    # Preserve a historical fit for as-observed comparison; do not silently
    # refresh seat entitlement when a fare alone is reread.
    assessed = quotes._count(data['layout']['now'])
    _require(assessed <= now, 'The seat check cannot be in the future.')
    raw = dict(data, intent=requested)
    seat_result = seats.evaluate(raw)
    leg_details = layout.evaluate(raw['layout'])['legs']
    segments = {segment['id']:segment for segment in raw['layout']['segments']}
    result = {}
    for detail, fit in zip(leg_details, seat_result['legs']):
        ref = detail['segment']
        segment = segments[ref]
        survey = raw['rules'].get(ref)
        dates, limits = [assessed], []
        if fit.get('operator_rules'):
            limits.append(survey['valid_until'])
            dates.append(survey['observed_at'])
        for fact in raw['rights'].get(ref, []) if fit.get('map_revision') else ():
            if fact['scope']['map_revision'] != fit['map_revision']:
                continue
            dates.append(fact['observed_at'])
            if fact.get('valid_until') is not None:
                limits.append(fact['valid_until'])
        for fact in raw['layout']['observations']:
            if fact['id'] in detail['evidence']:
                dates.append(fact['observed_at'])
                if fact.get('valid_until') is not None:
                    limits.append(fact['valid_until'])
        result[ref] = (segment, detail, fit, min(dates), min([min(dates)+86400, *limits]))
    return seat_result, result


def _leg(segment, direction, ticket, fare_leg, packet, gaps, failures):
    leg = {key:segment[key] for key in ('origin','destination','departure','arrival','operating','marketed','date')}
    leg['id'] = fare_leg['id']
    leg.update(direction=direction, flight=fare_leg['flight'], brand=fare_leg['brand'], cabin=fare_leg['cabin'],
               fit='conditional', product=4, first_kind=None)
    if packet is None:
        gaps.add('seat-evidence-missing')
        return leg
    outcome, details = packet
    _require(outcome['ticket'] == ticket['ticket'] and outcome['seller'] == ticket['seller'])
    _require(set(details) == set(ticket['segments']), 'Seat evidence must cover the entire seller ticket.')
    source, detail, fit, observed, expiry = details[fare_leg['id']]
    leg['seat_observed_at'] = observed
    leg['seats_compare_until'] = expiry
    _require(all(source[k] == segment[k] for k in ('operating','origin','destination','departure','arrival','date'))
             and fit['direction'] == direction, 'The seat evidence describes another flight.')
    sold = detail['sold']
    if not sold or sold['cabin'] != leg['cabin'] or sold['brand'] != leg['brand']:
        gaps.add('sold-product-mismatch')
    else:
        leg['first_kind'] = sold['first_kind']
    if fit['state'] == 'rejected':
        failures.update(fit['rejections'] or ['no-permitted-assignment'])
    elif fit['state'] not in ('fit-verified','layout-capable'):
        gaps.update(fit['gaps'] or [fit['state']])
    leg.update(fit=fit['state'], product=_product(detail['features']), features=detail['features'],
               equipment=detail['equipment'], configuration=detail['configuration'], sold=sold,
               seating=fit, layout_evidence=detail['evidence'], seat_rows=[],
               topology_key=_digest(detail['seat_graph']) if detail['seat_graph'] else None)
    if detail['seat_graph'] and fit['proposals']:
        chosen = {seat for proposal in fit['proposals'] for seat in proposal['assignment'].values()}
        leg['seat_rows'] = [row for row in detail['seat_graph']['rows']
                            if any(chosen.intersection(block) for block in row['blocks'])]
        for line in fit['proposals'][0]['pricing']['lines']:
            matches = [fee for fee in ticket['lines'] if fee['id'] == line['fee_id'] and fee['kind'] in ('seat','suite')]
            if (not matches or matches[0]['currency'] != line['currency']
                    or matches[0]['subtotal_minor'] != line['amount_minor']
                    or not set(line['travelers']) <= set(matches[0]['applies_to'])):
                gaps.add('required-seat-fee-mismatch')
    return leg


def _clock_checks(row, request, failures, gaps):
    duration = 0
    for direction in ('outbound','return'):
        path = [item for item in row['segments'] if item['direction'] == direction]
        if not path:
            continue
        start, end = _time(path[0]['departure']), _time(path[-1]['arrival'])
        if not start or not end:
            gaps.add('unknown-clock')
            duration = None
            continue
        if duration is not None:
            duration += int((end-start).total_seconds()//60)
        for bound in request.get('hard_bounds', []):
            if bound['direction'] == direction:
                ref = start if bound['kind'].startswith('departure') else end
                limit = _time(bound['at'])
                if (ref > limit if bound['kind'].endswith('before') else ref < limit):
                    failures.add('hard-time-limit')
        if direction == 'outbound':
            anchor = end if request['anchor_kind'] == 'destination_arrival' else start
            offset = (anchor.date() - date.fromisoformat(request['outbound_date'])).days
            row['offset'] = offset
            if not -request['date_window']['before'] <= offset <= request['date_window']['after']:
                failures.add('outside-date-window')
            if len(row['dates']) == 2:
                back = date.fromisoformat(row['dates'][1])
                row['nights'] = (back - end.date()).days
                change = (back - date.fromisoformat(request['return_date'])).days
                if (row['nights'] < 0 or ('nights' in request and row['nights'] != request['nights'])
                        or (request['date_mode'] == 'exact' and change != 0)
                        or ('nights' not in request and change != offset)):
                    failures.add('stay-or-return-conflict')
                returning = _time(next(s for s in row['segments'] if s['direction']=='return')['departure'])
                if returning is not None and returning <= end:
                    failures.add('return-before-arrival')
    row['elapsed_minutes'] = duration


def watch_scope(resolved):
    """Bind rechecks to the same traveler ages, requirements and date window."""
    request = resolved['request']
    return dict(party_key=_digest(sorted(request['party'],key=lambda person:person['traveler_ref'])),
                policy_revision=_digest([resolved['policy'],request]),
                market=request['point_of_sale'],flexible=request['date_mode']=='flexible')


def _sale(sale, branch, receipt, index, packet, checks, regions, resolved):
    request = resolved['request']
    quote = sale['quote']
    failures, gaps = set(), set()
    dates = branch['date_pair']
    tickets = quote['tickets']
    directions = [key for key in ('outbound','return') if key in quote['directions']]
    row = dict(id=sale['sale_id'], revision=sale['observation_revision'], state='eligible', reasons=sale['reasons'],
               observed_at=min(t['observed_at'] for t in tickets), current_until=min(t['current_until'] for t in tickets),
               compare_until=min(t['compare_until'] for t in tickets), total_minor=sale['total_minor'],
               currency=quote['currency'] or request['currency'], dates=dates, offset=0, nights=None,
               party=sale['identity']['party'], restrictions=_digest([t['terms'] for t in tickets]),
               ticket_shape=branch['ticket_shape'], overnight=[False]*len(directions), cabins=[], stops=[],
               product=0, fit='fit-verified', processes=0, buffer_minutes=None, elapsed_minutes=None,
               preferred_region=False, fallback=[], primary_closed=[], path=[], segments=[], tickets=tickets, transfers=[],
               branch_id=branch['branch_id'], watch_scope=watch_scope(resolved),
               watch_patterns={d:resolved['effective_policy'][d]['seat_groups'] for d in directions})
    if sale['state'] == 'rejected':
        failures.update(sale['reasons'])
    elif sale['state'] != 'verified':
        gaps.update(sale['reasons'] or ['unverified-fare'])
    if quote['currency'] != request['currency']:
        gaps.add('currency-mismatch')
    if request.get('price_limit') and row['total_minor'] is not None and row['total_minor'] > request['price_limit']['party_total_minor']:
        failures.add('price-limit')
    fits, preferences, buffers = [], [], []
    for direction in directions:
        parts = quote['directions'][direction]
        ticket = next(t for t in tickets if parts[0]['id'] in t['segments'])
        legs = [_leg(index[part['id']], direction, ticket, part, packet.get(ticket['ticket']), gaps, failures)
                for part in parts]
        row['segments'].extend(legs)
        for leg in legs:
            if 'seat_observed_at' in leg:
                row['observed_at'] = min(row['observed_at'], leg['seat_observed_at'])
                row['compare_until'] = min(row['compare_until'], leg['seats_compare_until'])
                row['current_until'] = min(row['current_until'], row['observed_at']+900, row['compare_until'])
        fits.extend(leg['fit'] for leg in legs)
        row['stops'].append(len(legs)-1)
        def elapsed(leg):
            if leg['arrival'] and leg['departure']:
                return (_time(leg['arrival']) - _time(leg['departure'])).total_seconds()
            return -1
        longest = max(legs, key=elapsed)
        row['product'] = max(row['product'], longest['product'])
        tier = 'business' if longest['cabin'] == 'business' else 'unknown'
        if longest['cabin'] == 'first' and longest['first_kind'] in ('international','domestic'):
            tier = longest['first_kind'] + '_first'
        if tier == 'unknown':
            gaps.add('long-haul-cabin-unverified')
        row['cabins'].append(tier)
        fallback = False
        if len(legs) > 1:
            hub = legs[0]['destination']
            policy = resolved['effective_policy']
            rules = policy['airports'].get(hub, policy)[direction]
            fallback = rules['fallback_tier'] == 'last_resort'
            preferences.append(hub in regions and regions[hub] == rules['preferred_hub_region'])
            pair = (ticket['ticket'],direction,*(leg['id'] for leg in legs))
            transfer = checks.get(pair)
            if not transfer:
                gaps.add('transfer-evidence-missing')
            else:
                row['transfers'].append(transfer)
                if any('seating' in leg and leg['seating']['flight_revision'] != transfer['flight_revisions'][leg['id']]
                       for leg in legs):
                    gaps.add('transfer-flight-revision-mismatch')
                if transfer['decision'] == 'rejected':
                    failures.update(reason['code'] for reason in transfer['reasons'])
                elif transfer['decision'] != 'compliant' or not transfer['route_candidate']:
                    gaps.update(g['field'] + ':' + g['code'] for g in transfer['gaps'])
                    gaps.add('transfer-unverified')
                row['processes'] += sum(d['code']=='required_process' for d in transfer['disclosures'])
                minimum = transfer['resolved_facts'].get('minimum_minutes', {}).get('value')
                if minimum is not None:
                    buffers.append(int(transfer['layover_minutes'])-minimum)
        row['fallback'].append(fallback)
        row['primary_closed'].append(receipt['coverage']['complete'])
    for ticket in tickets:
        steps = [dict(origin=leg['origin'], destination=leg['destination'], date=leg['date'],
                      marketed=leg['flight'], cabin=leg['cabin'], brand=leg['brand'])
                 for leg in row['segments'] if leg['id'] in ticket['segments']]
        row['path'].append(dict(seller=ticket['seller'], offer=ticket['booking_path'], flights=steps,
                                market=request['point_of_sale'], party_size=len(row['party']), refresh_required=True))
        amounts = {}
        for leg in row['segments']:
            if leg['id'] in ticket['segments']:
                for proposal in leg.get('seating', {}).get('proposals', [])[:1]:
                    for line in proposal['pricing']['lines']:
                        amounts[line['fee_id']] = amounts.get(line['fee_id'], 0) + (line['amount_minor'] or 0)
        for line in ticket['lines']:
            if line['id'] in amounts and amounts[line['id']] != line['subtotal_minor']:
                gaps.add('required-seat-fee-mismatch')
    row['preferred_region'] = bool(preferences) and all(preferences)
    row['buffer_minutes'] = min(buffers) if buffers and len(buffers)==len(preferences) else None
    row['fit'] = max(fits, key=seats.STATES.index)
    _clock_checks(row, request, failures, gaps)
    row['reasons'] = sorted(failures | gaps)
    row['state'] = ('rejected' if failures else 'expired' if sale['state']=='stale' else
                    'conditional' if gaps else 'eligible')
    return row


def _unpriced(route, index, requested, frozen):
    parts = [dict(index[k], direction=route['direction']) for k in route['segments']]
    return dict(id=route['route_id'], revision=1, state='rejected' if route['state']=='rejected' else 'lead',
                reasons=route['reasons'] or ['no-airline-quote'], observed_at=frozen,
                current_until=0, compare_until=0, total_minor=None, currency=requested['currency'],
                dates=[parts[0]['date']], party=sorted(m['traveler_ref'] for m in requested['party']),
                offset=0, nights=None, restrictions='unknown', ticket_shape='unpriced', overnight=[False],
                cabins=['unknown'], stops=[route['connections']], fit='conditional', product=4,
                processes=None, buffer_minutes=None, elapsed_minutes=None, preferred_region=False,
                fallback=[False], primary_closed=[False], path=[], segments=parts, tickets=[], transfers=[])


def _search(item, raw_intent, resolved, now):
    quotes._fields(item, ('inventory','evidence','regions'))
    query = dict(item['inventory'], now=now)
    receipt = inventory.evaluate(query)
    requested = resolved['request']
    graph = query['graph']
    _require(all(graph[k] == requested[k] for k in ('origin','destination'))
             and (graph['return_date'] is not None) == (requested['trip_type']=='round_trip')
             and query['market'] == requested['point_of_sale']
             and sorted(query['party']) == sorted(m['traveler_ref'] for m in requested['party']),
             'Search party, market, direction or endpoints differ from this trip.')
    regions = item['regions']
    _require(isinstance(regions, dict) and all(k in receipt['coverage']['hubs']
             and v in ('europe','north_america','other') for k,v in regions.items()))
    index = {obs['id']:s for s in receipt['segments'] for obs in s['observations']}
    branches = {b['branch_id']:b for b in receipt['branches']}
    evidence = item['evidence']
    _require(isinstance(evidence,dict) and evidence.keys() <= {s['sale_id'] for s in receipt['sales']})
    seen, rows = set(), []
    for sale in receipt['sales']:
        branch = branches[sale['branch_id']]
        seen.update(branch['routes'].values())
        extra = evidence.get(sale['sale_id'], {})
        quotes._fields(extra, (), ('seats','connections'))
        packets = {}
        for packet in quotes._list(extra.get('seats', [])):
            outcome, details = _packet(packet, raw_intent, now)
            _require(outcome['ticket'] not in packets)
            packets[outcome['ticket']] = (outcome, details)
        checks = {}
        if 'connections' in extra:
            data = extra['connections']
            quotes._fields(data, ('flights','connections'))
            dated = dict(requested, outbound_date=branch['date_pair'][0])
            if len(branch['date_pair']) == 2:
                dated['return_date'] = branch['date_pair'][1]
            # Re-evaluate only the actual ordered legs. An adjusted inbound
            # graph may use other local labels than the seed date.
            parts = []
            for direction in ('outbound','return'):
                for leg in sale['quote']['directions'].get(direction, []):
                    segment = index[leg['id']]
                    fields = ('source','origin','destination','date','departure','arrival','operating','marketed','stops')
                    parts.append(dict({k:segment[k] for k in fields}, id=leg['id']))
            partial_graph = dict(graph, segments=parts, through=[], return_date=dated.get('return_date'))
            facts = connections.evaluate(dict(data, routes=partial_graph, intent=dict(raw_intent,request=dated),
                                         evaluated_at=datetime.fromtimestamp(now, timezone.utc).isoformat()))
            for transfer in facts['connections']:
                if 'ticket' not in transfer:
                    continue
                key = (transfer['ticket'], transfer['scope']['direction'], *transfer['segments'])
                _require(key not in checks, 'Conflicting transfer bindings; resolve the ticket evidence first.')
                checks[key] = dict(transfer, flight_revisions={k:data['flights'][k]['revision'] for k in transfer['segments']})
        rows.append(_sale(sale, branch, receipt, index, packets, checks, regions, resolved))
    rows.extend(_unpriced(route, index, requested, query['frozen_at']) for route in receipt['routes']
                if route['route_id'] not in seen)
    return rows, receipt['coverage']


def build(payload, now):
    quotes._fields(payload, ('intent','searches'))
    resolved = intent.resolve(payload['intent'])
    _require(not resolved['issues'], 'Resolve trip intent before ranking.')
    _require(1 <= len(quotes._list(payload['searches'])) <= 64)
    rows, coverage = {}, []
    for item in payload['searches']:
        batch, receipt = _search(item, payload['intent'], resolved, now)
        _require(not any(receipt['denominator_id'] == prior['denominator_id'] for prior in coverage),
                 'Duplicate search scope. Combine observations before comparing.')
        coverage.append(receipt)
        for row in batch:
            previous = rows.get(row['id'])
            if previous and previous != row:
                if row['state'] in ('rejected','lead') and not row['tickets'] and not previous['tickets']:
                    continue
                _require(previous['revision'] != row['revision'], 'Conflicting offer revision. Recheck seller evidence.')
                if row['revision'] < previous['revision']:
                    continue
            rows[row['id']] = row
    _require(len(rows) <= 2000, 'Too many comparison rows. Split by market or date.')
    ordered = sorted(rows.values(), key=lambda r:r['id'])
    complete = all(c['complete'] for c in coverage)
    info = {k:sum(c[k] for c in coverage) for k in ('total','closed','missing')}
    info.update(complete=complete, statement='complete within listed sources and scope' if complete else 'partial within listed sources and scope',
                known_holes=sorted({reason for c in coverage for reason in c['known_holes']}),
                denominators=[c['denominator_id'] for c in coverage],
                conditional=sum(r['state']=='conditional' for r in ordered),
                unresolved=sum(r['state'] in ('lead','conditional') for r in ordered),
                sources=sorted({source['id'] for c in coverage for source in c['sources']}),
                discovery=[item for c in coverage for item in c['discovery']],
                policy_revision=resolved['policy']['revision'], authority='supplied-only')
    horizons = ordering.order(ordered, now)
    picks = {p['id']:i for i,p in enumerate(horizons['current']['picks'])}
    historical = {p['id']:i for i,p in enumerate(horizons['as_observed']['picks'])}
    ordered.sort(key=lambda r:(picks.get(r['id'],len(rows)),historical.get(r['id'],len(rows)),r['id']))
    for row in ordered:
        for transfer in row['transfers']:
            if transfer['fallback'] != 'not_applicable':
                current = horizons['current']
                state = ('held' if current['suppressed'].get(row['id']) == 'fallback_held'
                         else 'provisional' if row['id'] in current['provisional'] or row['id'] in current['excluded']
                         else 'released')
                transfer['fallback'] = state
                transfer['disclosures'] = [d for d in transfer['disclosures'] if d['field'] != 'fallback_tier']
                transfer['disclosures'].append(dict(field='fallback_tier', code='fallback_'+state))
    return ordered, info, horizons


def _choose(snapshot, payload, now):
    quotes._fields(payload, ('snapshot_id','offer_id','offer_revision'))
    quotes._count(payload['offer_revision'], 1)
    row = next((r for r in snapshot['rows'] if r['id'] == payload['offer_id']), None)
    _require(row and row['revision'] == payload['offer_revision'], 'Unknown or revised sale. Refresh comparison.')
    _require(row['state'] in ('eligible','conditional') and row['current_until'] > now and row['path']
             and row['id'] not in snapshot['ordering']['current']['suppressed']
             and row['id'] not in snapshot['ordering']['current']['provisional'],
             'This offer needs a new comparison or a fresh airline price.')
    return dict(snapshot_id=snapshot['id'], offer_id=row['id'], offer_revision=row['revision'], path=row['path'],
                state=row['state'], reasons=row['reasons'], authority='none', reprice_required=True)


def execute(request):
    payload, op = request['payload'], request['operation']
    now = int(time.time())
    try:
        with Storage() as store:
            key = store, request['run_id'], request['revision']
            if op == 'rank':
                rows, coverage, order = build(payload, now)
                snapshot = snapshots.save(*key, request['request_id'], rows, coverage, order, now)
                result = snapshots.view(snapshot, {'snapshot_id':snapshot['id']})
            else:
                snapshot = snapshots.load(*key, payload.get('snapshot_id'), now)
                result = _choose(snapshot, payload, now) if op == 'choose' else snapshots.view(snapshot, payload)
            _require(len(json.dumps(result)) <= 240000, 'Comparison exceeds host budget. Use a smaller page or a single section.')
            return result
    except (quotes.QuoteError, inventory.InventoryError, connections.ConnectionError, intent.IntentError,
            layout.LayoutError, seats.SeatError, snapshots.SnapshotError) as exc:
        raise RankingError(str(exc)) from None
    except (TypeError, KeyError, IndexError, OverflowError):
        raise RankingError('Invalid comparison shape. Use the ranking input contract.') from None
