"""Rendered single-day schedules. Never follow the site's agency links."""
from __future__ import annotations

from datetime import date, timedelta
import re

from flights.public_web import Stop

SITES = {'flyteam': ('flyteam.jp',)}
HEADER = ['Flight Number / Airline', 'Departure Time', 'Arrival Time', 'Flight Duration',
          'Operating Days', 'Aircraft Type', 'Airfare / Tickets']
NUMBER = re.compile(r'[A-Z0-9]{2}\d{1,4}')
CLOCK = re.compile(r'([01]\d|2[0-3]):([0-5]\d)(?:\(([+-][12])\))?(?: \((T[A-Z0-9]{1,3})\))?')


def _clock(value, day):
    match = CLOCK.fullmatch(value)
    if not match:
        raise Stop('schedule-clock')
    hour, minute, offset, terminal = match.groups()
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
    duration = re.fullmatch(r'(\d{1,2})h([0-5]?\d)m', cells[3])
    if not duration:
        raise Stop('schedule-duration')
    dep = _clock(cells[1], day)
    if not dep['local'].startswith(query['date']):
        raise Stop('departure-day')
    arrival = _clock(cells[2], day)
    equipment = cells[5] if re.fullmatch(r'[A-Z0-9][A-Za-z0-9 .-]{1,22}(?: \(Sharklets\))?', cells[5]) else None
    return {'kind': 'schedule-lead', 'origin': query['origin'], 'destination': query['destination'],
            'flight': number, 'departure': dep, 'arrival': arrival, 'aliases': [], 'equipment': equipment,
            'duration_minutes': int(duration[1])*60 + int(duration[2]), 'technical_stops': None}


def search(web, query):
    origin, destination = query['origin'], query['destination']
    day = date.fromisoformat(query['date'])
    path = f'/en/airline_route/{origin.lower()}_{destination.lower()}/flight_schedule/{day:%Y/%m/%d}'
    page = web.open('https://flyteam.jp' + path)
    title = page.locator('h1').inner_text()
    if not re.fullmatch(rf'.+ \({origin}\) to .+ \({destination}\) {day:%B} {day.day}, {day.year} Flight Schedule', title):
        raise Stop('schedule-scope')
    table = web.check().locator('table:visible').filter(has_text='Flight Number / Airline')
    if table.count() != 1:
        raise Stop('schedule-template')
    rows = table.locator('tr:visible').all()
    if not rows or rows[0].locator('th:visible').all_inner_texts() != HEADER:
        raise Stop('schedule-header')
    results = []
    for row in rows[1:]:
        web.check()
        cells = row.locator('td:visible').all_inner_texts()
        if cells == ['Codeshare flight ▼'] and results and not results[-1]['aliases']:
            web.act(row.get_by_role('link', name='▼', exact=True))
            row.get_by_role('link', name='▲', exact=True).wait_for()
            web.check()
            aliases = [line.partition(' / ')[0] for line in row.inner_text().strip().splitlines()[1:]]
            if not aliases or not all(NUMBER.fullmatch(alias) for alias in aliases):
                raise Stop('codeshare-template')
            results[-1]['aliases'] = aliases
        elif len(cells) == 1 and ('Hot deals on hotels' in cells[0] or not cells[0].strip()):
            continue
        else:
            results.append(flight(cells, query))
    if not results:
        raise Stop('schedule-unresolved')
    return {'state': 'partial', 'reason': 'third-party-schedule', 'results': results}
