"""Rendered single-day schedules. Never follow the site's agency links."""
from __future__ import annotations

from datetime import date, timedelta
import re

from flights.public_web import Stop

SITES = {'flyteam': ('flyteam.jp',)}
HEADER = ['Flight Number / Airline', 'Departure Time', 'Arrival Time', 'Flight Duration',
          'Operating Days', 'Aircraft Type', 'Airfare / Tickets']
NUMBER = re.compile(r'[A-Z0-9]{2}\d{1,4}')
CLOCK = re.compile(r'([01]\d|2[0-3]):([0-5]\d)(?:\(([+-][12])\))?(?: \((T?[A-Z0-9]{1,3})\))?')


def _clock(value, day):
    match = CLOCK.fullmatch(value)
    if not match:
        raise Stop('schedule-clock')
    hour, minute, offset, terminal = match.groups()
    # The live page prints a bare terminal letter, "(E)", where older rows used
    # the "T2" form. Both name the same terminal lead.
    if terminal is not None and not terminal.startswith('T'):
        terminal = 'T' + terminal
    actual = day + timedelta(days=int(offset or 0))
    return {'local': f'{actual}T{hour}:{minute}', 'terminal_lead': terminal}


def flight(cells, query):
    day = date.fromisoformat(query['date'])
    if len(cells) != len(HEADER):
        raise Stop('schedule-columns')
    number = cells[0].partition('\n')[0].strip()
    expected = '-' * day.weekday() + day.strftime('%a')[0] + '-' * (6-day.weekday())
    if not NUMBER.fullmatch(number) or cells[4] != f'{expected} ({day:%b} {day.day})':
        raise Stop('schedule-day-or-flight')
    duration = re.fullmatch(r'(?:(\d{1,2})h([0-5]?\d)m|([1-9]\d?)(?:分|min))', cells[3])
    if not duration:
        raise Stop('schedule-duration')
    minutes = int(duration[3]) if duration[3] else int(duration[1])*60 + int(duration[2])
    dep = _clock(cells[1], day)
    if not dep['local'].startswith(query['date']):
        raise Stop('departure-day')
    arrival = _clock(cells[2], day)
    equipment = cells[5] if re.fullmatch(r'[A-Z0-9][A-Za-z0-9 .-]{1,22}(?: \((?:Sharklets|WL)\))?', cells[5]) else None
    return {'kind': 'schedule-lead', 'origin': query['origin'], 'destination': query['destination'],
            'flight': number, 'departure': dep, 'arrival': arrival, 'aliases': [], 'equipment': equipment,
            'duration_minutes': minutes, 'technical_stops': None}


def search(web, query):
    origin, destination = query['origin'], query['destination']
    day = date.fromisoformat(query['date'])
    path = f'/en/airline_route/{origin.lower()}_{destination.lower()}/flight_schedule/{day:%Y/%m/%d}'
    page = web.open('https://flyteam.jp' + path)
    title = page.locator('h1').inner_text()
    if not re.fullmatch(rf'.+ \({origin}\) to .+ \({destination}\) {day:%B} {day.day}, {day.year} Flight Schedule', title):
        raise Stop('schedule-scope')
    table = web.check().locator('table:visible').filter(has_text='Flight Number / Airline')
    if not table.count():
        message = f'{day:%B} {day.day}, {day.year}, there are no scheduled flights on this route.'
        if page.get_by_text(message, exact=True).filter(visible=True).count() == 1:
            return {'state': 'partial', 'reason': 'no-scheduled-flights', 'results': []}
    if table.count() != 1:
        raise Stop('schedule-template')
    # A collapsing empty ad row must not shift the live row indices after
    # expanding a codeshare. Keep document order and select visible cells.
    rows = table.locator('tr').all()
    if not rows or rows[0].locator('th:visible').all_inner_texts() != HEADER:
        raise Stop('schedule-header')
    results = []
    for row in rows[1:]:
        web.check()
        cells = row.locator('td:visible').all_inner_texts()
        if not cells and not row.is_visible():
            continue
        if (len(cells) <= 1 and row.locator('td[colspan="7"]').count() == 1
                and not row.locator('a[href*="/flightnumber/"]').count()
                and not re.search(r'\d\d:\d\d', row.inner_text())):
            # An interleaved full-width ad slot can hydrate while codeshares
            # are expanded. Never count it as a service or an empty timetable.
            continue
        if cells == ['Codeshare flight ▼'] and results and not results[-1]['aliases']:
            web.act(row.get_by_role('link', name='▼', exact=True))
            row.get_by_role('link', name='▲', exact=True).wait_for()
            web.check()
            aliases = [line.partition(' / ')[0] for line in row.inner_text().strip().splitlines()[1:]]
            if not aliases or not all(NUMBER.fullmatch(alias) for alias in aliases):
                raise Stop('codeshare-template')
            results[-1]['aliases'] = aliases
        else:
            results.append(flight(cells, query))
    if not results:
        raise Stop('schedule-unresolved')
    return {'state': 'partial', 'reason': 'third-party-schedule', 'results': results}
