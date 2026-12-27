"""Visible, directed FlightsFrom rosters; never follow its price controls."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from flights.public_web import Stop

SITES = {'flightsfrom': ('www.flightsfrom.com',)}
_IATA = re.compile(r'[A-Z]{3}')
_LOGO = re.compile(r'https://images\.flightsfrom\.com/airlines/100/([A-Z0-9]{2})_100px\.png')
_ROW = 'xpath=ancestor::*[contains(concat(" ", normalize-space(@class), " "), " ff-li-list ")][1]'


def _scope(query):
    common = {'site', 'market', 'locale', 'kind'}
    kind = query.get('kind')
    fields = {'airport'} if kind == 'departures' else {'origin', 'destination'}
    if (kind not in ('departures', 'carriers') or set(query) != common | fields
            or query.get('site') != 'flightsfrom' or query.get('market') != 'US'
            or query.get('locale') != 'en-US'
            or any(not isinstance(query.get(field), str)
                   or not _IATA.fullmatch(query[field]) for field in fields)
            or kind == 'carriers' and query['origin'] == query['destination']):
        raise Stop('unsupported-scope')


def _codes(container):
    codes = []
    complete = True
    for image in container.locator('img[src*="/airlines/"]:visible').all():
        match = _LOGO.fullmatch(image.get_attribute('src') or '')
        name = image.get_attribute('alt')
        title = image.get_attribute('title')
        if not match or not name or name != title:
            complete = False
            continue
        code = match[1]
        if code in codes:
            complete = False
        else:
            codes.append(code)
    overflow = bool(re.search(r'(?m)^\+\d+\s*$', container.inner_text()))
    return codes, bool(codes) and complete and not overflow, overflow


def _edge(origin, destination, carriers, complete):
    return {'kind': 'edge', 'origin': origin, 'destination': destination,
            'carriers': carriers, 'carriers_complete': complete}


def _season(edge, text):
    # Notices scope to the displayed edge, not necessarily every operator.
    notices = re.findall(r'^(BEGINS IN|ENDING AT|NEW AIRLINE:)\s+([A-Z]{3,9} \d{1,2}, \d{4}|\d{4}-\d\d-\d\d|\d\d/\d\d)$',
                         text.upper(), re.M)
    if notices:
        edge['season_notices'] = [{'kind': kind.rstrip(':').lower().replace(' ', '_'), 'date_label': stamp}
                                  for kind, stamp in notices]
    return edge


def _departures(web, page, airport):
    headings = page.locator('h1:visible').all_inner_texts()
    if (len(headings) != 1 or not re.fullmatch(
            rf'All scheduled direct \(non-stop\) flights from .+ \({airport}\)', headings[0])):
        raise Stop('roster-scope')
    counts = page.get_by_text(re.compile(r'^Found \d+ routes? with direct flights? from .+$')).filter(visible=True)
    if counts.count() != 1:
        raise Stop('roster-count-unresolved')
    advertised = int(re.fullmatch(r'Found (\d+) routes? with direct flights? from .+', counts.inner_text())[1])
    summaries = re.findall(
        rf'\({airport}\) is [^\n]+?You can fly to (\d+) destinations? with \d+ airlines? in scheduled passenger traffic\.',
        page.locator('body').inner_text())
    if not summaries or any(int(count) != advertised for count in summaries):
        raise Stop('roster-count-conflict')
    control = page.get_by_text('Show all destinations', exact=True).filter(visible=True)
    if control.count():
        web.act(control)
    page = web.check()
    all_links = page.locator('.ff-li-list:visible .ff-row-name a:visible')
    links = page.locator(f'.ff-li-list:visible .ff-row-name a[href^="/{airport}-"]:visible')
    if all_links.count() != links.count():
        raise Stop('roster-scope')
    results = []
    destinations = set()
    duplicate = overflow = unresolved = False
    for link in links.all():
        web.check()
        match = re.fullmatch(rf'/{airport}-([A-Z]{{3}})', link.get_attribute('href') or '')
        if (not match or match[1] == airport
                or not re.fullmatch(rf'{match[1]} .+', link.inner_text().strip())):
            raise Stop('roster-edge-scope')
        destination = match[1]
        if destination in destinations:
            duplicate = True
            continue
        destinations.add(destination)
        row = link.locator(_ROW)
        codes, complete, hidden = _codes(row)
        overflow = overflow or hidden
        unresolved = unresolved or not complete and not hidden
        results.append(_season(_edge(airport, destination, codes, complete), row.inner_text()))
    exhausted = len(results) == advertised and not duplicate
    reason = ('roster-duplicate-edge' if duplicate else 'roster-count-mismatch' if not exhausted
              else 'carrier-overflow' if overflow else 'carrier-unresolved' if unresolved
              else 'departure-roster-observed')
    return {'state': 'observed' if exhausted and not overflow and not unresolved else 'partial',
            'reason': reason, 'results': results, 'advertised': advertised, 'exhausted': exhausted}


def _carriers(web, page, origin, destination):
    section = page.locator('#direct-airlines:visible')
    if section.count() != 1:
        raise Stop('carrier-template')
    headings = section.locator('h2:visible').all_inner_texts()
    if (len(headings) != 1 or not re.fullmatch(
            rf'Airlines with direct flights from .+ \({origin}\) to .+ \({destination}\)', headings[0])):
        raise Stop('carrier-scope')
    counts = re.findall(r'\bThis route is operated by ([1-9]\d*) airlines?\b', page.locator('body').inner_text())
    if len(counts) != 1:
        raise Stop('carrier-count-unresolved')
    advertised = int(counts[0])
    web.check()
    codes, complete, overflow = _codes(section)
    exhausted = complete and len(codes) == advertised
    reason = ('carrier-overflow' if overflow else 'carrier-count-mismatch' if len(codes) != advertised
              else 'carrier-unresolved' if not complete else 'carrier-roster-observed')
    return {'state': 'observed' if exhausted else 'partial', 'reason': reason,
            'results': [_season(_edge(origin, destination, codes, exhausted), section.inner_text())],
            'advertised': advertised, 'exhausted': exhausted}


def search(web, query):
    _scope(query)
    path = '/' + (query['airport'] if query['kind'] == 'departures'
                  else query['origin'] + '-' + query['destination'])
    page = web.open('https://www.flightsfrom.com' + path)
    if urlsplit(page.url).path != path or urlsplit(page.url).query:
        raise Stop('roster-scope')
    if query['kind'] == 'departures':
        return _departures(web, page, query['airport'])
    return _carriers(web, page, query['origin'], query['destination'])
