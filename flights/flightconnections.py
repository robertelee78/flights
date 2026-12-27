"""Visible, directed non-stop route rosters; never dated availability or prices."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from flights.public_web import Stop

SITES = {'flightconnections': ('www.flightconnections.com',)}
_IATA = re.compile(r'[A-Z]{3}')
_SERVICE = re.compile(r'flights? (?:/ month|this month)')
_ROUTE = re.compile(r'/flights-from-([a-z]{3})-to-([a-z]{3})')
_LABEL = re.compile(r'(.+?) \(([A-Z0-9]{2})\)')


def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _scope(query):
    if (query.get('site') != 'flightconnections' or query.get('market') != 'US'
            or query.get('locale') != 'en-US'):
        raise Stop('unsupported-scope')
    if query.get('kind') in ('departures', 'arrivals'):
        if not (_matches(_IATA, query.get('airport'))
                and _matches(r'[a-z]+(?:-[a-z]+)*', query.get('city'))):
            raise Stop('unsupported-scope')
    elif query.get('kind') == 'carriers':
        if (not _matches(_IATA, query.get('origin'))
                or not _matches(_IATA, query.get('destination'))
                or query['origin'] == query['destination']):
            raise Stop('unsupported-scope')
    else:
        raise Stop('unsupported-scope')


def _heading(page, tag, text):
    if page.locator(tag + ':visible').filter(has_text=re.compile('^' + re.escape(text) + '$')).count() != 1:
        raise Stop('roster-scope')


def _edge(origin, destination, carriers=None, complete=False):
    return {'kind': 'edge', 'origin': origin, 'destination': destination,
            'carriers': [] if carriers is None else carriers, 'carriers_complete': complete}


def _roster(web, query):
    departing = query['kind'] == 'departures'
    direction = 'from' if departing else 'to'
    airport = query['airport']
    page = web.open(f"https://www.flightconnections.com/flights-{direction}-{query['city']}-{airport.lower()}")
    title = re.fullmatch(rf'Flights {direction} (.+) \({airport}\)', page.title())
    if not title:
        raise Stop('roster-scope')
    city = title[1]
    _heading(page, 'h1', title[0])
    _heading(page, 'h2', f'Non-stop flights {direction} {city} ({airport})')
    text = web.check().locator('body').inner_text()
    if departing:
        pattern = r'has non-stop passenger flights scheduled to (\d+) destinations? in \d+ countr(?:y|ies)\.'
    else:
        pattern = (r'In total there (?:is|are) (\d+) airports? around the world that (?:has|have) direct flights to '
                   + re.escape(city) + r',')
    counts = re.findall(pattern, text)
    if len(counts) != 1:
        raise Stop('roster-count')
    advertised = int(counts[0])
    control = page.locator('.show-all-destinations-btn:visible').filter(has_text=re.compile(r'^\s*Show all\s*$'))
    links = page.locator('a[href*="flights-from-"]:visible').filter(has_text=_SERVICE)
    all_links = page.locator('a[href*="flights-from-"]').filter(has_text=_SERVICE)
    # Show all has leading whitespace in the first control's text content.
    # Other controls expand indirect routes or distance bands. Wait for the
    # first control and animated roster, never snapshot just its initial subset.
    if all_links.count() > links.count():
        control.first.wait_for()
        web.act(control.first)
        all_links.last.wait_for()
    web.check()
    results, seen = [], set()
    unresolved = False
    for link in links.all():
        web.check()
        label = re.fullmatch(r'.+ \(([A-Z]{3})\)\s+\d+ flights? (?:/ month|this month)',
                             link.inner_text().strip())
        href = link.get_attribute('href') or ''
        parsed = urlsplit(href)
        route = _ROUTE.fullmatch(parsed.path)
        if (not label or not route or parsed.query or parsed.fragment
                or ((parsed.scheme or parsed.netloc)
                    and (parsed.scheme != 'https' or parsed.netloc not in SITES['flightconnections']))):
            unresolved = True
            continue
        origin, destination = route[1].upper(), route[2].upper()
        if (origin if departing else destination) != airport or (destination if departing else origin) != label[1]:
            raise Stop('roster-direction')
        if origin == destination or (origin, destination) in seen:
            unresolved = True
            continue
        seen.add((origin, destination))
        results.append(_edge(origin, destination))
    exhausted = not unresolved and len(results) == advertised == all_links.count()
    reason = ('directed-airport-roster' if exhausted else
              'roster-unresolved-entries' if unresolved else 'roster-count-mismatch')
    return {'state': 'observed' if exhausted else 'partial', 'reason': reason,
            'results': results, 'advertised': advertised, 'exhausted': exhausted}


def _carriers(web, query):
    origin, destination = query['origin'], query['destination']
    page = web.open(f'https://www.flightconnections.com/flights-from-{origin.lower()}-to-{destination.lower()}')
    title = re.fullmatch(rf'Flights from (.+) to (.+): {origin} to {destination} Flights \+ Flight Schedule',
                         page.title())
    if not title:
        raise Stop('roster-scope')
    departure, arrival = title.groups()
    _heading(page, 'h1', f'Direct flights from {departure} to {arrival}')
    section = web.check().locator('.route-page-airlines:visible')
    if section.count() != 1:
        raise Stop('carrier-template')
    counts = re.findall(r'In total there (?:are|is) (\d+) airlines? operating nonstop flights from '
                        + re.escape(f'{departure} {origin} to {arrival} {destination}') + r'\.',
                        section.inner_text())
    if len(counts) != 1:
        raise Stop('carrier-scope')
    advertised = int(counts[0])
    labels = section.locator('.airline-schedule-button:visible').all_inner_texts()
    headings = [' '.join(text.split()) for text in web.check().locator('h2:visible').all_inner_texts()]
    schedules = [text for text in headings if ' flight schedule from ' in text]
    carriers, unknown, names = [], [], set()
    for index, raw in enumerate(labels, 1):
        label = ' '.join(raw.split())
        match = _LABEL.fullmatch(label)
        name = match[1] if match else label
        schedule = f'{name} flight schedule from {departure} to {arrival}'
        if (not name or len(name) > 100 or schedule not in schedules or name in names
                or (match and not re.search('[A-Z]', match[2]))):
            unknown.append(f'carrier-label-{index}')
            continue
        names.add(name)
        if match and match[2] not in carriers:
            carriers.append(match[2])
        else:
            unknown.append(f'carrier-label-{index}')
    complete = (not unknown and len(carriers) == advertised == len(labels) == len(schedules))
    result = _edge(origin, destination, carriers, complete)
    if unknown:
        result['unknown_carriers'] = unknown
    reason = ('directed-operating-carriers' if complete else
              'carrier-labels-unresolved' if unknown else 'carrier-count-mismatch')
    return {'state': 'observed' if complete else 'partial', 'reason': reason,
            'results': [result], 'advertised': advertised, 'exhausted': complete}


def search(web, query):
    _scope(query)
    return _carriers(web, query) if query['kind'] == 'carriers' else _roster(web, query)
