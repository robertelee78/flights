"""Pure reconciliation of complete airline offers for one retained ticket design."""
from __future__ import annotations

from datetime import date

from flights import quotes


_OFFER = ('id', 'segments', 'seller', 'kind', 'locator', 'observed_at', 'currency',
          'party', 'available', 'base_minor', 'taxes_included', 'fees', 'required',
          'path', 'terms', 'displayed_minor', 'flight_evidence', 'party_ages',
          'protection', 'inventory_changed', 'mandatory_costs_complete')
_OPTIONAL = ('valid_until', 'confidence', 'requires_login', 'invalidated')
_EXTRA = {'flight_evidence', 'party_ages', 'protection', 'inventory_changed',
          'mandatory_costs_complete'}
_BOUNDARIES = {'protected', 'same_day_independent', 'overnight_protected',
               'overnight_independent'}


def _day(value):
    try:
        quotes._require(isinstance(value, str) and date.fromisoformat(value).isoformat() == value,
                        'Expected an ISO local flight date.')
    except (ValueError, TypeError):
        raise quotes.QuoteError('Expected an ISO local flight date.') from None
    return value


def _context(directions, party):
    quotes._require(isinstance(directions, dict) and set(directions) in
                    ({'outbound'}, {'outbound', 'return'}), 'Provide the retained directions.')
    flights = {}
    for direction in ('outbound', 'return'):
        if direction not in directions:
            continue
        values = quotes._list(directions[direction])
        quotes._require(values, 'An empty direction cannot be priced.')
        for leg in values:
            quotes._require(isinstance(leg, dict) and {'id', 'date', 'operating', 'marketed'} <= leg.keys(),
                            'Provide canonical physical flights.')
            ref = quotes._token(leg['id'])
            quotes._require(ref not in flights, 'A flight occurs twice.')
            _day(leg['date'])
            if leg['operating'] is not None:
                quotes._token(leg['operating'])
            for alias in quotes._list(leg['marketed']):
                quotes._token(alias)
            flights[ref] = direction, leg
    travelers = {}
    for traveler in quotes._list(party):
        quotes._fields(traveler, ('traveler_ref', 'ages', 'kind'))
        ref = quotes._token(traveler['traveler_ref'])
        quotes._require(ref not in travelers and traveler['kind'] in ('adult', 'child'),
                        'Provide distinct adult or child traveler references.')
        quotes._require(isinstance(traveler['ages'], dict), 'Provide ages by local flight date.')
        for day, age in traveler['ages'].items():
            _day(day)
            if age is not None:
                quotes._count(age)
        travelers[ref] = traveler
    quotes._require(travelers, 'The complete party is required.')
    return flights, travelers


def _ticket_scope(ticket, flights):
    quotes._require(isinstance(ticket, dict) and {'id', 'segments', 'shape', 'slices'} <= ticket.keys(),
                    'Provide a retained ticket partition.')
    quotes._token(ticket['id'])
    refs = quotes._ids(ticket['segments'])
    quotes._require(set(refs) <= flights.keys(), 'Ticket contains an unknown physical flight.')
    quotes._require(ticket['shape'] in ('one_way', 'return', 'multi_city'), 'Unknown seller search shape.')
    slices = quotes._list(ticket['slices'])
    quotes._require(slices, 'Provide the exact seller search slices.')
    flattened = [ref for chunk in slices for ref in quotes._ids(chunk)]
    quotes._require(flattened == list(refs), 'Seller search slices differ from ticket order.')
    ordered = [ref for ref in flights if ref in refs]
    quotes._require(ordered == list(refs), 'Ticket flight order differs from the retained itinerary.')
    return refs


def _cash_ticket(flights, travelers, ticket, offer, market, now):
    refs = _ticket_scope(ticket, flights)
    if offer is None:
        return dict(ticket=ticket['id'], segments=list(refs), shape=ticket['shape'],
                    slices=ticket['slices'], currency=None, total_minor=None,
                    reasons=['missing_ticket_offer'], current_until=None, compare_until=None,
                    protection='unknown', state='lead')
    quotes._fields(offer, _OFFER, _OPTIONAL)
    quotes._require(offer['id'] == ticket['id'] and list(quotes._ids(offer['segments'])) == list(refs),
                    'Offer must cover the exact selected ticket in order.')
    quoted_party = tuple(sorted(quotes._ids(offer['party'])))
    days = {flights[ref][1]['date'] for ref in refs}
    reasons = []
    ages = offer['party_ages']
    quotes._require(isinstance(ages, dict), 'Provide quoted ages by traveler and local flight date.')
    for ref, dated in ages.items():
        quotes._token(ref)
        quotes._require(isinstance(dated, dict), 'Provide quoted ages by local flight date.')
        for day, age in dated.items():
            _day(day)
            if age is not None:
                quotes._count(age)
    expected = {ref: {day: traveler['ages'].get(day) for day in sorted(days)}
                for ref, traveler in travelers.items()}
    if ages != expected or set(ages) != set(quoted_party):
        reasons.append('party_age_mismatch')
    if any(day not in traveler['ages'] or
           (traveler['kind'] == 'child' and traveler['ages'][day] is None)
           for traveler in travelers.values() for day in days):
        reasons.append('unknown_party_age')

    evidence = quotes._list(offer['flight_evidence'])
    quotes._require(len(evidence) == len(refs), 'Provide one identity and product observation per ticket flight.')
    quoted_flights = {}
    for ref, item in zip(refs, evidence):
        quotes._fields(item, ('id', 'date', 'operating', 'marketed', 'cabin', 'brand', 'equipment'))
        quotes._require(item['id'] == ref, 'Flight evidence must follow the selected ticket order.')
        _day(item['date'])
        actual = flights[ref][1]
        for field in ('operating', 'marketed'):
            if item[field] is not None:
                quotes._token(item[field])
        if actual['operating'] is None or item['operating'] is None:
            reasons.append('missing_operating_identity')
        if item['marketed'] is None or not actual['marketed']:
            reasons.append('missing_marketed_identity')
        if (item['date'] != actual['date'] or
                (item['operating'] is not None and item['operating'] != actual['operating']) or
                (item['marketed'] is not None and item['marketed'] not in actual['marketed'])):
            reasons.append('flight_identity_changed')
        quotes._require(item['equipment'] in ('confirmed', 'unknown', 'conflicting'),
                        'Provide the equipment evidence status.')
        if item['equipment'] != 'confirmed':
            reasons.append('equipment_gap')
        quotes._token(item['cabin'])
        quotes._token(item['brand'])
        quoted_flights[ref] = flights[ref][0], dict(id=ref, date=actual['date'],
                                                 flight=item['marketed'] or 'unknown',
                                                 cabin=item['cabin'], brand=item['brand'])

    quotes._require(offer['protection'] in ('protected', 'unprotected', 'unknown'),
                    'Provide explicit ticket protection evidence.')
    # Nonstop out and back is not a connection. Protection is tested only
    # where a single ticket carries an onward leg in the same direction.
    has_connection = len({flights[ref][0] for ref in refs}) < len(refs)
    if has_connection and offer['protection'] != 'protected':
        reasons.append('unknown_protection' if offer['protection'] == 'unknown' else 'unprotected_ticket')
    for flag in ('inventory_changed', 'mandatory_costs_complete'):
        quotes._require(type(offer[flag]) is bool or offer[flag] is None,
                        'Expected a boolean or unknown status.')
    if offer['inventory_changed'] is not False:
        reasons.append('inventory_changed' if offer['inventory_changed'] else 'unknown_inventory_change')
    if offer['mandatory_costs_complete'] is not True:
        reasons.append('incomplete_mandatory_costs')
    base = {key: value for key, value in offer.items() if key not in _EXTRA}
    if base['available'] is None:
        reasons.append('unknown_inventory')
        base['available'] = 0
    if base['displayed_minor'] is None:
        reasons.append('missing_displayed_total')
        del base['displayed_minor']
    row = quotes._ticket(base, tuple(sorted(travelers)), market, quoted_flights, now)
    reasons = sorted(set(reasons) | set(row['reasons']))
    if reasons:
        row['total_minor'] = None
        # A mismatch, incomplete fact or failed refresh cannot retain usable clocks.
        row['current_until'] = min(now, row['current_until'])
        row['compare_until'] = min(now, row['compare_until'])
    row.update(segments=list(refs), shape=ticket['shape'], slices=ticket['slices'],
               flight_evidence=evidence, party_ages=ages, protection=offer['protection'],
               inventory_changed=offer['inventory_changed'],
               mandatory_costs_complete=offer['mandatory_costs_complete'], reasons=reasons,
               state='stale' if 'stale' in reasons else 'lead' if reasons else
               'current' if now < row['current_until'] else 'as_observed')
    return row


def cash_ticket(directions, party, ticket, offer, market, now):
    """Reconcile one whole-party cash ticket, also usable in a mixed award design.

    ``offer=None`` retains an explicitly unpriced component. No network, account,
    reservation, cross-ticket protection, or award inference occurs here.
    """
    flights, travelers = _context(directions, party)
    return _cash_ticket(flights, travelers, ticket, offer, quotes._token(market), quotes._count(now))


def _conversion(data, subtotals, complete, now):
    quotes._fields(data, ('currency', 'rates'))
    target = quotes._currency(data['currency'])
    rates = {}
    details = []
    reasons = []
    for rate in quotes._list(data['rates']):
        quotes._fields(rate, ('from_currency', 'to_currency', 'numerator', 'denominator',
                             'kind', 'locator', 'observed_at', 'confidence'), ('valid_until',))
        source = quotes._currency(rate['from_currency'])
        quotes._require(quotes._currency(rate['to_currency']) == target and source != target,
                        'FX rates must convert a foreign native subtotal to the declared target.')
        quotes._require(source not in rates, 'Provide one FX observation per native currency.')
        numerator = quotes._count(rate['numerator'], 1)
        denominator = quotes._count(rate['denominator'], 1)
        fact = quotes.Fact(numerator, target, rate['kind'], rate['locator'], rate['observed_at'],
                           quotes.Scope('fx', (), (), 'reference', 'public', 'reference'),
                           rate['confidence'], rate.get('valid_until'))
        _, deadline = fact.deadlines()
        if fact.source_kind != 'central_bank' or fact.confidence != 'confirmed':
            reasons.append('unconfirmed_fx_source')
        if now < fact.observed_at or now >= deadline:
            reasons.append('stale_or_future_fx')
        rates[source] = numerator, denominator
        details.append(dict(rate))
    native = {row['currency'] for row in subtotals}
    quotes._require(set(rates) <= native - {target}, 'FX observation is outside the native payment basis.')
    total = 0
    if not complete:
        reasons.append('incomplete_native_totals')
    for row in subtotals:
        amount = row['total_minor']
        if row['currency'] == target:
            if amount is not None:
                total += amount
        elif row['currency'] not in rates:
            reasons.append('missing_fx_rate')
        elif amount is not None:
            numerator, denominator = rates[row['currency']]
            # Round half up once per native-currency subtotal, not per ticket.
            total += (amount * numerator * 2 + denominator) // (2 * denominator)
    return dict(currency=target, total_minor=None if reasons else quotes._count(total),
                label='indicative_not_payable', payable=False, rates=details,
                reasons=sorted(set(reasons)), lowest_total_eligible=False, savings_eligible=False)


def evaluate(directions, party, design, payload, now):
    """Price the actual complete tickets of one trusted retained design."""
    now = quotes._count(now)
    flights, travelers = _context(directions, party)
    quotes._fields(payload, ('market', 'tickets'), ('fx',))
    market = quotes._token(payload['market'])
    quotes._require(isinstance(design, dict) and {'id', 'tickets', 'boundaries'} <= design.keys(),
                    'Provide a selected retained ticket design.')
    design_id = quotes._token(design['id'])
    planned = quotes._list(design['tickets'])
    quotes._require(planned, 'A design needs at least one complete ticket.')
    covered, ticket_ids = [], set()
    for ticket in planned:
        covered.extend(_ticket_scope(ticket, flights))
        quotes._require(ticket['id'] not in ticket_ids, 'Ticket identifiers must be distinct.')
        ticket_ids.add(ticket['id'])
    quotes._require(len(covered) == len(flights) and set(covered) == flights.keys(),
                    'The design must cover every physical flight exactly once.')
    boundaries = design['boundaries']
    quotes._require(isinstance(boundaries, dict) and set(boundaries) == set(directions),
                    'Provide a boundary vector for each retained direction.')
    for direction, vector in boundaries.items():
        quotes._require(isinstance(vector, list) and len(vector) == len(directions[direction]) - 1,
                        'Boundary vectors must cover each connection in order.')
        for value in vector:
            quotes._require(isinstance(value, str) and value in _BOUNDARIES, 'Unknown connection class.')
    offers = {}
    for offer in quotes._list(payload['tickets']):
        quotes._require(isinstance(offer, dict) and 'id' in offer, 'Offer must identify its selected ticket.')
        ref = quotes._token(offer['id'])
        quotes._require(ref in ticket_ids and ref not in offers, 'Unknown or duplicate ticket offer.')
        offers[ref] = offer
    rows = [_cash_ticket(flights, travelers, ticket, offers.get(ticket['id']), market, now)
            for ticket in planned]
    reasons = {reason for row in rows for reason in row['reasons']}
    currencies = sorted({row['currency'] for row in rows if row['currency'] is not None})
    subtotals = []
    for currency in currencies:
        components = [row for row in rows if row['currency'] == currency]
        known = quotes._count(sum(row['total_minor'] for row in components if row['total_minor'] is not None))
        complete = (all(row['total_minor'] is not None for row in components) and
                    all(row['currency'] is not None for row in rows))
        subtotals.append(dict(currency=currency, total_minor=known if complete else None,
                              known_subtotal_minor=known, complete=complete,
                              tickets=[row['ticket'] for row in components]))
    complete = not reasons
    if len(currencies) > 1:
        reasons.add('mixed_currencies')
    clocks_known = all(row['current_until'] is not None for row in rows)
    current_until = min(row['current_until'] for row in rows) if clocks_known else None
    compare_until = min(row['compare_until'] for row in rows) if clocks_known else None
    state = ('stale' if 'stale' in reasons else 'lead' if not complete else
             'current' if now < current_until else 'as_observed')
    one_currency = len(currencies) == 1 and complete
    result = dict(design_id=design_id, state=state, reasons=sorted(reasons), market=market,
                  party_size=len(travelers), tickets=rows, boundaries=boundaries,
                  native_subtotals=subtotals, payment_basis=[dict(ticket=row['ticket'], kind='cash',
                                                                 currency=row['currency']) for row in rows],
                  currency=currencies[0] if one_currency else None,
                  total_minor=subtotals[0]['total_minor'] if one_currency else None,
                  current_until=current_until, compare_until=compare_until,
                  separate_ticket_exposure=len(rows) > 1, protection_across_purchases=False,
                  review_verified=False, action='compare' if complete and state == 'current' else 'reprice',
                  lowest_total_eligible=one_currency and state == 'current',
                  savings_eligible=one_currency and state == 'current')
    if 'fx' in payload:
        result['indicative_conversion'] = _conversion(payload['fx'], subtotals, complete, now)
    return result
