"""Qualified, like-for-like watch savings; never authority to exchange a ticket."""
from __future__ import annotations

from datetime import date

from flights import quotes


_COMPARISON = ('party_key', 'policy_revision', 'market', 'restrictions', 'cabins',
               'extras', 'protection', 'ticket_shape', 'fit', 'nights', 'dates', 'route', 'endpoints', 'flexible')
_QUOTE = ('id', 'total_minor', 'currency', 'observed_at', 'current_until',
          'payment_basis', 'comparison', 'state')
_UNKNOWN = {'unknown', 'conflicting', 'unverified', 'unresolved', 'conditional'}


def _amount(value):
    if value is not None:
        quotes._count(value)


def validate_refund(refund):
    """Validate a privately bound refund, without treating its assertions as consent.

    ``net_minor`` is after ``fees_minor``; gross and net, when both supplied,
    must reconcile. ``lost_extras_minor`` is an incremental cost not already in
    either net recovery or replacement price. An accepted credit value is the
    traveler's cash-equivalent valuation of the net credit, not its face value.
    Null amounts and unverified rules are valid evidence gaps, never zero costs.
    """
    quotes._fields(refund, ('currency', 'observed_at', 'current_until', 'rules_verified',
                           'mode', 'gross_minor', 'net_minor', 'fees_minor',
                           'lost_extras_minor', 'credit_accepted', 'credit_value_minor'))
    quotes._currency(refund['currency'])
    for key in ('observed_at', 'current_until'):
        quotes._count(refund[key])
    quotes._require(refund['current_until'] > refund['observed_at'], 'Invalid refund evidence deadline.')
    for key in ('rules_verified', 'credit_accepted'):
        quotes._require(type(refund[key]) is bool, 'Invalid refund evidence flag.')
    quotes._require(refund['mode'] in ('cash', 'credit'), 'Invalid recoverable value kind.')
    for key in ('gross_minor', 'net_minor', 'fees_minor', 'lost_extras_minor', 'credit_value_minor'):
        _amount(refund[key])
    gross, net, fees = (refund[k] for k in ('gross_minor', 'net_minor', 'fees_minor'))
    if gross is not None and fees is not None:
        quotes._require(gross >= fees and (net is None or net == gross-fees), 'Refund amounts do not reconcile.')
    if refund['mode'] == 'cash':
        quotes._require(not refund['credit_accepted'] and refund['credit_value_minor'] is None,
                        'A cash refund cannot carry a credit valuation.')
    else:
        value = refund['credit_value_minor']
        quotes._require(value is None or refund['credit_accepted'], 'Credit valuation requires explicit acceptance.')
        known_net = net if net is not None else gross-fees if gross is not None and fees is not None else None
        quotes._require(value is None or known_net is None or value <= known_net,
                        'Credit valuation exceeds recoverable credit.')


def _comparison(value):
    quotes._fields(value, _COMPARISON)
    for key in ('party_key', 'policy_revision', 'market', 'restrictions', 'protection', 'ticket_shape', 'fit'):
        quotes._token(value[key])
    for key in ('cabins', 'extras'):
        items = quotes._list(value[key])
        for item in items:
            quotes._token(item)
        quotes._require(key != 'cabins' or bool(items), 'Cabin comparison is empty.')
        quotes._require(key != 'extras' or len(items) == len(set(items)), 'Duplicate extra comparison basis.')
    quotes._require(type(value['flexible']) is bool, 'Invalid flexibility basis.')
    _amount(value['nights'])
    dates = quotes._list(value['dates'])
    quotes._require(1 <= len(dates) <= 2, 'Expected one or two journey anchor dates.')
    parsed = []
    for item in dates:
        try:
            quotes._require(isinstance(item, str) and date.fromisoformat(item).isoformat() == item,
                            'Invalid comparison date.')
            parsed.append(date.fromisoformat(item))
        except (TypeError, ValueError):
            raise quotes.QuoteError('Invalid comparison date.') from None
    quotes._require(parsed == sorted(parsed), 'Journey dates are reversed.')
    route = quotes._list(value['route'])
    quotes._require(bool(route), 'Comparison route is empty.')
    for leg in route:
        quotes._require(isinstance(leg, list) and len(leg) == 3, 'Invalid comparison route leg.')
        for item in leg:
            quotes._token(item)
        quotes._require(leg[0] != leg[1], 'A flight must change airports.')
    quotes._require(all(a[1] == b[0] for a, b in zip(route, route[1:])),
                    'Comparison route is not continuous.')
    quotes._require(len(value['endpoints']) == len(dates)
                    if isinstance(value['endpoints'], list) else False, 'Missing direction endpoints.')
    quotes._require(_endpoints(route, value['endpoints']), 'Route does not match direction endpoints.')


def _quote(value):
    quotes._require(isinstance(value, dict) and set(_QUOTE) <= value.keys(), 'Missing normalized savings quote fields.')
    quotes._token(value['id'])
    quotes._currency(value['currency'])
    _amount(value['total_minor'])
    for key in ('observed_at', 'current_until'):
        quotes._count(value[key])
    quotes._require(value['current_until'] > value['observed_at'], 'Invalid quote evidence deadline.')
    quotes._require(value['state'] in ('eligible', 'rejected', 'conditional'), 'Invalid normalized quote state.')
    quotes._token(value['payment_basis'])
    _comparison(value['comparison'])


def _known(value):
    if value is None:
        return False
    if isinstance(value, str):
        return value.lower() not in _UNKNOWN
    if isinstance(value, list):
        return all(_known(item) for item in value)
    return True


def _current(value, now):
    return value['observed_at'] <= now < min(value['current_until'], value['observed_at']+900)


def _endpoints(route, endpoints):
    """Verify explicit direction endpoints without guessing a round-trip midpoint."""
    quotes._require(isinstance(endpoints, list) and 1 <= len(endpoints) <= 2, 'Invalid journey endpoints.')
    index = 0
    for pair in endpoints:
        quotes._require(isinstance(pair, list) and len(pair) == 2, 'Invalid direction endpoints.')
        for item in pair:
            quotes._token(item)
        quotes._require(pair[0] != pair[1], 'Invalid direction endpoints.')
        if index >= len(route) or route[index][0] != pair[0]:
            return False
        visited = {pair[0]}
        while index < len(route):
            destination = route[index][1]
            index += 1
            if destination in visited:
                return False
            visited.add(destination)
            if destination == pair[1]:
                break
        else:
            return False
    return index == len(route)


def _result(reason, savings=None, event=None):
    return dict(reason=reason, eligible=event == 'active', savings_minor=savings,
                events=[] if event is None else [dict(kind='savings', state=event,
                    detail=dict(reason=reason, confidence='confirmed', savings_minor=savings))])


def evaluate(spec, new, now, refund=None):
    """Evaluate normalized evidence bound and attested by the private watch broker.

    The pinned baseline never rolls forward. The broker supplies an optional
    ``savings_observed_at`` high-water mark after accepted updates. Both quote
    comparisons carry explicit per-direction ``endpoints``.
    Indeterminate evidence never emits a recovery transition.
    """
    quotes._count(now)
    quotes._require(isinstance(spec, dict) and 'baseline' in spec and 'scope' in spec, 'Invalid savings watch.')
    quotes._require(spec['scope'] in ('unbooked', 'purchased'), 'Invalid savings scope.')
    old = spec['baseline']
    _quote(old)
    quotes._fields(new, _QUOTE)
    _quote(new)
    if refund is not None:
        validate_refund(refund)
    if old['state'] != 'eligible' or new['state'] != 'eligible':
        return _result('unverified-quote')
    if old['payment_basis'] != 'cash' or new['payment_basis'] != 'cash':
        return _result('unsupported-payment-basis')
    if old['observed_at'] > now or not _current(new, now):
        return _result('stale-quote')
    last = spec.get('savings_observed_at', old['observed_at'])
    quotes._count(last)
    if new['observed_at'] <= max(last, old['observed_at']):
        return _result('non-newer-observation')
    baseline, replacement = old['total_minor'], new['total_minor']
    if baseline is None or baseline == 0:
        return _result('no-positive-baseline')
    if replacement is None:
        return _result('unknown-replacement-total')
    if old['currency'] != new['currency']:
        return _result('currency-mismatch')
    before, after = old['comparison'], new['comparison']
    for value in (before, after):
        if not all(_known(value[k]) for k in _COMPARISON if k != 'nights'):
            return _result('unknown-comparison-basis')
        if value['protection'] != 'protected' or value['fit'] != 'fit-verified':
            return _result('unsupported-comparison-basis')
    for key in ('party_key', 'policy_revision', 'market', 'restrictions', 'cabins',
                'protection', 'ticket_shape', 'fit', 'nights', 'endpoints'):
        if before[key] != after[key]:
            return _result('comparison-mismatch')
    if set(before['extras']) != set(after['extras']):
        return _result('comparison-mismatch')
    different = before['route'] != after['route'] or before['dates'] != after['dates']
    if different:
        if not before['flexible'] or not after['flexible']:
            return _result('fixed-itinerary')
        if len(before['dates']) != len(after['dates']):
            return _result('different-duration')
        duration = lambda value: (date.fromisoformat(value['dates'][-1])-date.fromisoformat(value['dates'][0])).days
        if duration(before) != duration(after) or before['nights'] is None or after['nights'] is None:
            return _result('different-duration')
    recovered = baseline
    if spec['scope'] == 'purchased':
        if refund is None or not refund['rules_verified']:
            return _result('unverified-refund')
        if not _current(refund, now):
            return _result('stale-refund')
        if refund['currency'] != old['currency']:
            return _result('currency-mismatch')
        gross, net, fees, lost = (refund[k] for k in ('gross_minor', 'net_minor', 'fees_minor', 'lost_extras_minor'))
        if fees is None or lost is None or (gross is None and net is None):
            return _result('unknown-refund-cost')
        net = net if net is not None else gross-fees
        quotes._require((gross if gross is not None else net+fees) <= baseline,
                        'Recoverable amount exceeds the paid baseline.')
        if refund['mode'] == 'credit':
            if not refund['credit_accepted'] or refund['credit_value_minor'] is None:
                return _result('unvalued-credit')
            net = refund['credit_value_minor']
        recovered = net-lost
    savings = recovered-replacement
    meets_threshold = 100*savings >= 25*baseline
    result = _result('threshold-met' if meets_threshold else 'below-threshold', savings,
                     'active' if meets_threshold else 'recovered')
    result['events'][0]['detail'].update(baseline_minor=baseline, replacement_minor=replacement,
                                      currency=old['currency'], different_itinerary=different)
    return result
