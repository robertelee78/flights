"""Pure whole-party award research. No live inventory, accounts or transactions."""
from __future__ import annotations

from datetime import datetime, timezone
import re

from flights import quotes, ticket_prices


_ROOTS = {'delta_redemption': ('delta_skymiles', 'redemption', 'airline'),
          'virgin_redemption': ('virgin_atlantic_flying_club', 'redemption', 'airline'),
          'amex_airline_transfer': ('amex_membership_rewards', 'bank_transfer', 'bank')}
_EVIDENCE = ('source_kind', 'locator', 'observed_at', 'verified_on', 'valid_until',
             'confidence', 'terms', 'status')


def _evidence(data, now, source):
    """Source labels are adapter evidence, never independently verified here."""
    for key in ('locator', 'terms'):
        quotes._token(data[key])
    observed = quotes._count(data['observed_at'])
    end = observed + 86400 if data['valid_until'] is None else quotes._count(data['valid_until'])
    day = ticket_prices._day(data['verified_on'])
    quotes._require(data['source_kind'] in ('airline', 'bank') and
                    data['confidence'] in ('confirmed', 'unknown', 'inferred', 'conflicting') and
                    data['status'] in ('current', 'changed', 'incompatible'), 'Invalid relationship evidence.')
    reasons = []
    if data['valid_until'] is None:
        reasons.append('unknown_validity')
    if data['source_kind'] != source or data['confidence'] != 'confirmed':
        reasons.append('unconfirmed_source')
    try:
        observed_day = datetime.fromtimestamp(observed, timezone.utc).date().isoformat()
    except (ValueError, OverflowError, OSError):
        raise quotes.QuoteError('Observation timestamp is outside the supported calendar.') from None
    if observed_day != day:
        reasons.append('verification_date_mismatch')
    if now < observed:
        reasons.append('future_observation')
    if now >= min(end, observed + 86400):
        reasons.append('stale')
    if data['terms'] in ('unknown', 'conflicting'):
        reasons.append('unknown_terms')
    if data['status'] != 'current':
        reasons.append(data['status'] + '_terms')
    return dict(reasons=reasons, current_until=min(end, observed + 900),
                compare_until=min(end, observed + 86400))


def _roster(data, market, now):
    quotes._fields(data, ('market', 'edges', 'coverage', 'gaps'))
    quotes._require(quotes._token(data['market']) == market, 'Roster market differs from the research market.')
    edges, coverage, gaps = {}, {}, [quotes._token(gap) for gap in quotes._list(data['gaps'])]
    for edge in quotes._list(data['edges']):
        quotes._fields(edge, ('id', 'kind', 'from', 'to', 'market', *_EVIDENCE))
        ref = quotes._token(edge['id'])
        quotes._require(ref not in edges and edge['kind'] in ('earning', 'redemption', 'bank_transfer'),
                        'Provide distinct directed relationship IDs and kinds.')
        for field in ('from', 'to', 'market'):
            quotes._token(edge[field])
        expected_source = 'bank' if edge['kind'] == 'bank_transfer' else 'airline'
        detail = _evidence(edge, now, expected_source)
        if edge['market'] != market:
            detail['reasons'].append('market_mismatch')
        edges[ref] = dict(edge, **detail)
        if detail['reasons']:
            gaps.append('edge-' + ref)
    for item in quotes._list(data['coverage']):
        quotes._fields(item, ('scope', 'members', 'complete', *_EVIDENCE))
        scope = item['scope']
        quotes._require(isinstance(scope, str) and scope in _ROOTS and scope not in coverage,
                        'Provide one coverage observation per known roster scope.')
        quotes._require(type(item['complete']) is bool, 'Coverage completeness must be explicit.')
        members = [quotes._token(member) for member in quotes._list(item['members'])]
        quotes._require(len(members) == len(set(members)), 'Roster members repeat.')
        root, kind, source = _ROOTS[scope]
        detail = _evidence(item, now, source)
        if not item['complete']:
            detail['reasons'].append('incomplete_roster')
        actual = {edge['to'] for edge in edges.values()
                  if edge['from'] == root and edge['kind'] == kind and not edge['reasons']}
        if set(members) != actual:
            detail['reasons'].append('roster_relationship_gap')
        if detail['reasons']:
            gaps.append(scope)
        coverage[scope] = dict(item, **detail)
    gaps.extend(scope for scope in _ROOTS if scope not in coverage)
    programs = {'delta_skymiles', 'virgin_atlantic_flying_club'}
    programs.update(edge['to'] for edge in edges.values()
                    if edge['from'] == 'amex_membership_rewards' and edge['kind'] == 'bank_transfer'
                    and not edge['reasons'])
    return dict(market=market, programs=sorted(programs), edges=list(edges.values()),
                coverage=list(coverage.values()), gaps=sorted(set(gaps)),
                complete_within_scope=not gaps, independently_verified=False), edges


def _award(directions, party, ticket, entry, market, now, edges, programs):
    quotes._fields(entry, ('ticket_id', 'payment', 'offer', 'program', 'inventory_program',
                           'points', 'displayed_points', 'cash_charges', 'charge_coverage',
                           'terms_changed', 'redemption_edges'))
    program = quotes._token(entry['program'])
    quotes._token(entry['inventory_program'])
    reasons = []
    if program not in programs:
        reasons.append('program_outside_current_roster')
    if entry['inventory_program'] != program:
        reasons.append('program_inventory_mismatch')
    points = entry['points']
    if points is not None:
        quotes._count(points)
    else:
        reasons.append('missing_party_points')
    if entry['displayed_points'] is None:
        reasons.append('missing_displayed_points')
    elif quotes._count(entry['displayed_points']) != points:
        reasons.append('points_changed')
    quotes._require(type(entry['terms_changed']) is bool or entry['terms_changed'] is None,
                    'Expected changed terms status or unknown.')
    if entry['terms_changed'] is not False:
        reasons.append('changed_terms' if entry['terms_changed'] else 'unknown_terms_change')
    coverage = entry['charge_coverage']
    quotes._fields(coverage, ('tax', 'carrier_surcharge', 'other'))
    for value in coverage.values():
        quotes._require(type(value) is bool or value is None, 'Expected charge coverage or unknown.')
    if any(value is not True for value in coverage.values()):
        reasons.append('missing_cash_charge_coverage')
    charges, seen, subtotals = [], {}, {}
    for charge in quotes._list(entry['cash_charges']):
        quotes._fields(charge, ('id', 'kind', 'currency', 'amount_minor'))
        ref = quotes._token(charge['id'])
        quotes._require(isinstance(charge['kind'], str) and charge['kind'] in coverage, 'Unknown award cash charge kind.')
        currency = quotes._currency(charge['currency'])
        amount = charge['amount_minor']
        if amount is not None:
            quotes._count(amount)
        else:
            reasons.append('missing_cash_charge')
        if ref in seen:
            if seen[ref] != charge:
                reasons.append('conflicting_cash_charge')
            continue
        seen[ref] = charge
        charges.append(charge)
        subtotals[currency] = None if amount is None or subtotals.get(currency, 0) is None else quotes._count(subtotals.get(currency, 0) + amount)
    row = ticket_prices.cash_ticket(directions, party, ticket, entry['offer'], market, now)
    reasons.extend(row['reasons'])
    if entry['offer'] is not None:
        offer = entry['offer']
        if offer['seller'] != program:
            reasons.append('selling_program_mismatch')
        if len(subtotals) > 1 or (subtotals and set(subtotals) != {offer['currency']}):
            reasons.append('cash_charge_currency_mismatch')
        if subtotals.get(offer['currency'], 0) != offer['base_minor']:
            reasons.append('cash_charge_total_mismatch')
    flights = {leg['id']: leg for legs in directions.values() for leg in legs}
    bindings, relationship_clocks = {}, []
    for binding in quotes._list(entry['redemption_edges']):
        quotes._fields(binding, ('segment', 'edge_id'))
        ref, edge_id = quotes._token(binding['segment']), quotes._token(binding['edge_id'])
        quotes._require(ref in ticket['segments'] and ref not in bindings,
                        'Redemption relationship must bind each ticket flight at most once.')
        bindings[ref] = edge_id
        edge = edges.get(edge_id)
        operating = flights[ref]['operating']
        # Airline destination is the exact operating designator, never an alliance,
        # marketing alias, earning edge, or another program's inventory.
        if (edge is None or edge['kind'] != 'redemption' or edge['from'] != program or
                edge['reasons'] or not re.fullmatch(r'[A-Z0-9]{2,3}', edge['to']) or
                operating is None or not re.fullmatch(re.escape(edge['to']) + r'[0-9]{1,4}[A-Z]?', operating)):
            reasons.append('missing_current_redemption_relationship')
        else:
            relationship_clocks.append(edge)
    if set(bindings) != set(ticket['segments']):
        reasons.append('missing_current_redemption_relationship')
    if relationship_clocks and row['current_until'] is not None:
        row['current_until'] = min(row['current_until'], *(edge['current_until'] for edge in relationship_clocks))
        row['compare_until'] = min(row['compare_until'], *(edge['compare_until'] for edge in relationship_clocks))
        if not reasons:
            row['state'] = 'current' if now < row['current_until'] else 'as_observed'
    reasons = sorted(set(reasons))
    row.update(payment='award', program=program, inventory_program=entry['inventory_program'],
               points=None if reasons else points, observed_points=points,
               displayed_points=entry['displayed_points'], terms_changed=entry['terms_changed'],
               cash_charges=charges, charge_coverage=coverage, redemption_edges=entry['redemption_edges'],
               reasons=reasons, research_only=True, action='user_operated_handoff')
    if reasons:
        row.update(total_minor=None, state='stale' if 'stale' in reasons else 'lead',
                   current_until=now, compare_until=now)
    return row


def _funding(data, points, edges, now):
    quotes._fields(data, ('edge_id', 'ratio', 'increment', 'minimum', 'eligible', 'promotion',
                          'delay', 'fees', *_EVIDENCE))
    edge_id = quotes._token(data['edge_id'])
    edge = edges.get(edge_id)
    detail = _evidence(data, now, 'bank')
    reasons = detail['reasons']
    if (edge is None or edge['kind'] != 'bank_transfer' or
            edge['from'] != 'amex_membership_rewards' or edge['reasons']):
        reasons.append('missing_current_transfer_relationship')
    if edge is not None:
        detail['current_until'] = min(detail['current_until'], edge['current_until'])
        detail['compare_until'] = min(detail['compare_until'], edge['compare_until'])
        if data['terms'] != edge['terms']:
            reasons.append('incompatible_terms')
    if now >= detail['current_until']:
        reasons.append('transfer_terms_not_current')
    program = edge['to'] if edge else None
    target = points.get(program)
    if target is None:
        reasons.append('missing_complete_program_points')
    quotes._require(type(data['eligible']) is bool or data['eligible'] is None, 'Expected eligibility or unknown.')
    if data['eligible'] is not True:
        reasons.append('ineligible' if data['eligible'] is False else 'unknown_eligibility')
    if data['promotion'] in (None, 'unknown', 'conflicting'):
        reasons.append('unknown_promotion')
    else:
        quotes._token(data['promotion'])
    ratio = data['ratio']
    if ratio is not None:
        quotes._fields(ratio, ('bank_units', 'program_units'))
        for value in ratio.values():
            quotes._count(value, 1)
    else:
        reasons.append('unknown_ratio')
    for key in ('increment', 'minimum'):
        if data[key] is None:
            reasons.append('unknown_' + key)
        else:
            quotes._count(data[key], 1)
    delay = data['delay']
    quotes._fields(delay, ('min_seconds', 'max_seconds'))
    for value in delay.values():
        if value is not None:
            quotes._count(value)
    if any(value is None for value in delay.values()):
        reasons.append('unknown_transfer_timing')
    else:
        quotes._require(delay['min_seconds'] <= delay['max_seconds'], 'Transfer delay range is reversed.')
    fees = quotes._list(data['fees'])
    seen = set()
    for fee in fees:
        quotes._fields(fee, ('currency', 'fixed_minor', 'per_increment_minor'))
        unit = quotes._currency(fee['currency'])
        quotes._require(unit not in seen, 'Combine transfer fees per native currency.')
        seen.add(unit)
        for value in (fee['fixed_minor'], fee['per_increment_minor']):
            if value is None:
                reasons.append('unknown_transfer_fee')
            else:
                quotes._count(value)
    bank_points = funded = None
    fee_totals = []
    if not reasons and target == 0:
        bank_points = funded = 0
    elif not reasons:
        raw = (target * ratio['bank_units'] + ratio['program_units'] - 1) // ratio['program_units']
        increment = data['increment']
        bank_points = quotes._count(((max(raw, data['minimum']) + increment - 1) // increment) * increment)
        funded = quotes._count(bank_points * ratio['program_units'] // ratio['bank_units'])
        fee_totals = [dict(currency=fee['currency'], total_minor=quotes._count(
            fee['fixed_minor'] + (bank_points // increment) * fee['per_increment_minor'])) for fee in fees]
    # A sourced zero-duration range is still not a promise of instant inventory.
    return dict(edge_id=edge_id, program=program, required_program_points=target,
                bank_points=bank_points, funded_program_points=funded, ratio=ratio,
                increment=data['increment'], minimum=data['minimum'], promotion=data['promotion'],
                delay=delay, fees=fees, fee_totals=fee_totals, eligible=data['eligible'],
                reasons=sorted(set(reasons)), current_until=detail['current_until'],
                compare_until=detail['compare_until'], evidence={key: data[key] for key in _EVIDENCE},
                indicative=True, balances_assumed=False,
                transfer_delay_risk=True, irreversible_risk=True, availability_guaranteed=False,
                action='traveler_action_outside_product')


def _totals(rows, key, amount):
    totals = {}
    for row in rows:
        unit = row.get(key)
        if unit is None:
            continue
        item = totals.setdefault(unit, dict(known_subtotal=0, complete=True, tickets=[]))
        item['tickets'].append(row['ticket'])
        if row[amount] is None:
            item['complete'] = False
        else:
            item['known_subtotal'] = quotes._count(item['known_subtotal'] + row[amount])
    return [dict(unit=unit, **item, total=item['known_subtotal'] if item['complete'] else None)
            for unit, item in sorted(totals.items())]


def evaluate(directions, party, design, payload, now):
    """Compare one trusted design on a single explicit per-ticket payment basis."""
    quotes._count(now)
    quotes._fields(payload, ('market', 'roster', 'offers'), ('transfers',))
    market = quotes._token(payload['market'])
    flights, _ = ticket_prices._context(directions, party)
    quotes._require(isinstance(design, dict) and {'id', 'tickets', 'boundaries'} <= design.keys(),
                    'Provide a retained ticket design.')
    quotes._token(design['id'])
    tickets = quotes._list(design['tickets'])
    ids, legs = set(), []
    for ticket in tickets:
        refs = ticket_prices._ticket_scope(ticket, flights)
        quotes._require(ticket['id'] not in ids, 'Ticket design IDs repeat.')
        ids.add(ticket['id'])
        legs.extend(refs)
    quotes._require(tickets and len(legs) == len(flights) and set(legs) == set(flights),
                    'Ticket design must cover every flight exactly once; never split travelers.')
    quotes._require(isinstance(design['boundaries'], dict) and set(design['boundaries']) == set(directions),
                    'Provide the ordered boundary vector for each direction.')
    for direction, vector in design['boundaries'].items():
        quotes._require(isinstance(vector, list) and len(vector) == len(directions[direction]) - 1 and
                        all(isinstance(value, str) and value in ticket_prices._BOUNDARIES for value in vector),
                        'Invalid retained boundary vector.')
    roster, edges = _roster(payload['roster'], market, now)
    offers = {}
    for entry in quotes._list(payload['offers']):
        quotes._require(isinstance(entry, dict) and {'ticket_id', 'payment', 'offer'} <= entry.keys(),
                        'Provide an explicit per-ticket payment basis.')
        ref = quotes._token(entry['ticket_id'])
        quotes._require(ref in ids and ref not in offers and entry['payment'] in ('cash', 'award'),
                        'Unknown, repeated or unsupported ticket payment basis.')
        offers[ref] = entry
    rows = []
    for ticket in tickets:
        entry = offers.get(ticket['id'])
        if entry is None:
            row = ticket_prices.cash_ticket(directions, party, ticket, None, market, now)
            row['payment'] = 'unknown'
        elif entry['payment'] == 'cash':
            quotes._fields(entry, ('ticket_id', 'payment', 'offer'))
            row = ticket_prices.cash_ticket(directions, party, ticket, entry['offer'], market, now)
            row['payment'] = 'cash'
        else:
            row = _award(directions, party, ticket, entry, market, now, edges, roster['programs'])
        rows.append(row)
    reasons = sorted({reason for row in rows for reason in row['reasons']})
    cash = _totals(rows, 'currency', 'total_minor')
    awards = _totals([row for row in rows if row['payment'] == 'award'], 'program', 'points')
    if any(row['payment'] == 'unknown' or row['currency'] is None for row in rows):
        for item in cash + awards:
            item.update(complete=False, total=None)
    points = {item['unit']: item['total'] for item in awards}
    funding, seen = [], set()
    for data in quotes._list(payload.get('transfers', [])):
        item = _funding(data, points, edges, now)
        quotes._require(item['edge_id'] not in seen, 'A funding relationship repeats.')
        seen.add(item['edge_id'])
        funding.append(item)
    payments = {row['payment'] for row in rows}
    basis = 'unknown' if 'unknown' in payments else 'mixed' if len(payments) > 1 else next(iter(payments))
    current = min((row['current_until'] for row in rows), default=None) if all(row['current_until'] is not None for row in rows) else None
    comparison = min((row['compare_until'] for row in rows), default=None) if all(row['compare_until'] is not None for row in rows) else None
    state = 'stale' if 'stale' in reasons else 'lead' if reasons else 'current' if current is not None and now < current else 'as_observed'
    payment_vector = [dict(ticket=row['ticket'], payment=row['payment'], currency=row['currency'],
                           program=row.get('program')) for row in rows]
    return dict(design_id=design['id'], market=market, party_size=len(party), tickets=rows,
                payment_basis=basis, comparison_class=dict(boundaries=design['boundaries'], payment=payment_vector),
                native_cash_totals=cash, native_points_totals=awards, roster=roster, funding=funding,
                reasons=reasons, state=state, current_until=current, compare_until=comparison,
                coverage_gaps=roster['gaps'], research_only=True, review_verified=False,
                savings_eligible=False, cross_basis_dominance=False, cross_program_sum=False,
                transaction_authority=False, account_action=False, live_verified=False,
                protection_across_purchases=False, separate_ticket_exposure=len(tickets) > 1,
                action='user_operated_handoff' if not reasons and state == 'current' else 'refresh_evidence',
                disclosures=['whole_party_only', 'program_specific_inventory', 'native_units_only',
                             'transfer_may_be_irreversible', 'transfer_delay_risk',
                             'traveler_actions_outside_product', 'no_balance_assumption'])
