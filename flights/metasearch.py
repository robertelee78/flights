"""Conservative, signed-out public discovery; route leads are not fares."""
from __future__ import annotations

from datetime import date
import re
from urllib.parse import quote

from .public_web import Stop

SITES = {
    'google-flights': ('www.google.com',),
    'kayak': ('www.kayak.com',),
    'flightroutes': ('www.flightroutes.com',),
}

_AIRLINES = frozenset({
    'Lufthansa', 'British Airways', 'Croatia Airlines', 'Air France',
    'Condor', 'ITA Airways', 'Finnair', 'Turkish Airlines',
    'United Airlines', 'American Airlines', 'Aer Lingus', 'Delta Air Lines',
})


def _scope(query):
    if (query.get('site') not in SITES
            or any(not isinstance(query.get(key), str)
                   or not re.fullmatch(r'[A-Z]{3}', query[key])
                   for key in ('origin', 'destination'))
            or query['origin'] == query['destination']
            or query.get('cabin') not in (('business', 'first') if query['site'] == 'flightroutes' else ('business',))
            or query.get('market') != 'US' or query.get('locale') != 'en-US'):
        raise Stop('unsupported-scope')
    try:
        outbound = date.fromisoformat(query['outbound'])
        returning = date.fromisoformat(query['return_date'])
        if (outbound.isoformat() != query['outbound']
                or returning.isoformat() != query['return_date'] or returning < outbound):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise Stop('unsupported-scope') from None
    children = query.get('children')
    if not isinstance(children, list) or any(type(age) is not int or age < 2 or age > 17 for age in children):
        raise Stop('unsupported-party')
    if type(query.get('adults')) is not int or not 1 <= query['adults'] <= 9-len(children):
        raise Stop('unsupported-party')
    if query['site'] != 'flightroutes' and (query['adults'] != 1 or children):
        raise Stop('unsupported-party')


def _body(web):
    page = web.check()
    text = page.locator('body').inner_text(timeout=10000)
    if ('Before you continue to Google' in text or 'consent to cookies' in text.lower()):
        button = page.get_by_role('button', name='Accept all', exact=True)
        if button.count() != 1 or not button.is_visible():
            raise Stop('consent-gate')
        web.consent(button)
        text = web.check().locator('body').inner_text(timeout=10000)
    return text


def _route_leads(text, origin, destination):
    if not re.search(r'(?m)^Flights from .+ to .+ [–-] Airlines & connecting routes$', text):
        raise Stop('unsupported-page')
    if not re.search(r'(?m)^' + origin + r' to ' + destination + r' [–-] All flight route options\b', text):
        raise Stop('scope-mismatch')
    start = text.find('1 stop route options with the same airline:')
    end = text.find('Find the best prices on hotels', start)
    if start < 0 or end < 0:
        raise Stop('unsupported-page')
    cards = text[start:end]
    pattern = re.compile(r'(?m)^Via ([^\n]+)\n([^\n]*)')
    results = []
    for match in pattern.finditer(cards):
        hub = re.search(r'(?:^| )([A-Z]{3})\s*$', match.group(1))
        line = match.group(2)
        single = re.match(r'1 stop with ([A-Za-z][A-Za-z .-]+?)\.', line)
        pair = re.match(r'With ([A-Za-z][A-Za-z .-]+?) & ([A-Za-z][A-Za-z .-]+?)(?=\s+\d|$)', line)
        names = list(single.groups() if single else pair.groups() if pair else ())
        airlines = [name.strip() for name in names]
        resolved = bool(airlines) and all(name in _AIRLINES for name in airlines)
        results.append({'kind': 'route-lead', 'origin': origin, 'destination': destination,
                        'connection': hub.group(1) if hub else None,
                        'connection_status': 'observed' if hub else 'unresolved',
                        'airlines': airlines if resolved else [],
                        'airlines_status': 'observed' if resolved else 'unresolved',
                        'scope': 'undated'})
    if not results:
        raise Stop('unsupported-page')
    # The approximate-duration table includes hubs omitted by the cards.
    # Its timings are not evidence that the service operates on this date.
    seen = {item['connection'] for item in results}
    header = 'Via\tTotal flight time\tLayover time\tDistance\n'
    if header in text:
        for line in text.partition(header)[2].splitlines():
            if '\t' not in line:
                break
            match = re.fullmatch(r'([A-Z]{3}) [^\t]+\t[^\t]+\t[^\t]+\t[^\t]+', line)
            if not match:
                raise Stop('unexpected-hub-table')
            hub = match[1]
            if hub not in seen:
                seen.add(hub)
                results.append(dict(kind='route-lead', origin=origin, destination=destination,
                                    connection=hub, connection_status='observed', airlines=[],
                                    airlines_status='unresolved', scope='undated', source='duration-table'))
    return results


def _google_error_scope(web, text, query):
    if query['children']:
        raise Stop('unsupported-party')
    if not all(label in text for label in ('Round trip', 'Business', 'English (United States)', 'CurrencyUSD')):
        raise Stop('scope-mismatch')
    page = web.check()
    for selector, code in (('input[aria-label^="Where from?"]', query['origin']),
                           ('input[aria-label^="Where to?"]', query['destination'])):
        inputs = page.locator(selector)
        if inputs.count() != 1 or not re.search(r'\b' + code + r'\b', inputs.first.get_attribute('aria-label') or ''):
            raise Stop('scope-mismatch')
    for selector, key in (('input[aria-label="Departure"]', 'outbound'),
                          ('input[aria-label="Return"]', 'return_date')):
        inputs = web.check().locator(selector)
        day = date.fromisoformat(query[key])
        visible = day.strftime('%a, %b ') + str(day.day)
        if inputs.count() < 1 or inputs.first.input_value() != visible:
            raise Stop('scope-mismatch')
    passenger = web.check().get_by_role('button', name='1 passenger, change number of passengers.', exact=True)
    if passenger.count() != 1 or not passenger.is_visible():
        raise Stop('scope-mismatch')


def search(web, query):
    _scope(query)
    site = query['site']
    if site == 'flightroutes':
        web.open('https://www.flightroutes.com/%s-%s' % (query['origin'], query['destination']))
        results = _route_leads(_body(web), query['origin'], query['destination'])
        return {'state': 'partial', 'reason': 'undated-route-leads', 'results': results}
    if site == 'kayak':
        if query['children']:
            raise Stop('unsupported-party')
        web.open('https://www.kayak.com/flights/%s-%s/%s/%s?sort=bestflight_a&fs=cabin%%3Dbusiness'
                 % (query['origin'], query['destination'], query['outbound'], query['return_date']))
        _body(web)
        # A different results template must be qualified before extracting it.
        raise Stop('unsupported-page')
    party = '1 adult'
    phrase = 'Flights from %s to %s %s to %s business class %s' % (
        query['origin'], query['destination'], query['outbound'], query['return_date'], party)
    web.open('https://www.google.com/travel/flights?hl=en&curr=USD&q=' + quote(phrase))
    text = _body(web)
    if 'Oops, something went wrong.' in text:
        _google_error_scope(web, text, query)
        return {'state': 'partial', 'reason': 'search-error', 'results': []}
    raise Stop('unsupported-page')
