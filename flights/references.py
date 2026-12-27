"""Read published reference facts, never convert a tariff or fleet plan to inventory."""
from __future__ import annotations

from datetime import date, datetime, timezone
import re
from urllib.parse import urlsplit

from flights.public_web import Stop


PAGES = {
    'delta': 'https://www.delta.com/us/en/aircraft/airbus/a350',
    'virgin-atlantic': 'https://flywith.virginatlantic.com/gb/en/meet-our-fleet/airbus-a350.html',
    'british-airways': 'https://www.britishairways.com/content/information/baggage-essentials',
    'heathrow': 'https://www.heathrow.com/{direction}/terminal-{terminal}/flight-details/{flight}',
    'heathrow-lodge': 'https://www.heathrowlodgehotel.co.uk/our-rooms/',
    'fastlane': 'https://www.fastlanetransfers.co.uk/heathrow-to-london-taxi',
}
SITES = {name: (urlsplit(url).hostname,) for name, url in PAGES.items()}


def _airport(text, query, today):
    # This board shows a weekday and month/day, not the year. Only resolve a
    # unique match within the short live-board window around observation.
    flight = query['flight']
    heading = flight + (' from ' if query['direction'] == 'arrivals' else ' to ')
    if text.count(heading) != 1:
        raise Stop('flight-mismatch')
    details = text.split(heading)[1]
    parts = re.findall(r'(Depart|Arrive): [^()]+\(([A-Z]{3})\) Date ([A-Z][a-z]{2}, \d{1,2} [A-Z][a-z]{2}) '
                       r'(?:Arrival|Departure) time ((?:(?:(?:Estimated|actual|Scheduled) Time )?(?:[01]\d|2[0-3]):[0-5]\d )+)Terminal ([2-5-])(?= |$)', details)
    if len(parts) != 2 or [p[0] for p in parts] != ['Depart', 'Arrive']:
        raise Stop('board-template')
    facts = []
    for label, airport, day, times, terminal in parts:
        try:
            target = date.fromisoformat(query['date'])
        except (TypeError, ValueError):
            raise Stop('invalid-date') from None
        if airport == 'LHR':
            if ((label == 'Arrive') != (query['direction'] == 'arrivals')
                    or abs((target - today).days) > 2
                    or target.strftime('%a, %d %b').replace(', 0', ', ') != day.replace(', 0', ', ')
                    or terminal != query['terminal']):
                raise Stop('board-scope-mismatch')
        clocks = re.findall(r'(?:(Estimated|actual|Scheduled) Time )?(\d{2}:\d{2})', times)
        facts.append({'airport': airport, 'terminal': terminal if terminal != '-' else None,
                      'day': day, 'times': [{'basis': kind.lower() or 'unspecified', 'local': clock}
                                            for kind, clock in clocks]})
    if sum(item['airport'] == 'LHR' for item in facts) != 1:
        raise Stop('board-scope-mismatch')
    return [{'kind': 'airport-board', 'marketed': flight, 'airport_date': query['date'],
             'departure': facts[0], 'arrival': facts[1], 'operating': None}]


def parse(text, query, today):
    site = query['site']
    text = ' '.join(text.split())
    if site == 'heathrow':
        return _airport(text, query, today)
    if site == 'delta' and 'Airbus A350-900' in text:
        table = re.findall(r'Delta One®? Delta Premium Select Delta Comfort\+? Delta Main '
                           r'ACCOMMODATION \((\d{2,3}) SEATS\) (\d+) Seats (\d+) Seats (\d+) Seats (\d+) Seats '
                           r'SEAT WIDTH/PITCH (\d+(?:\.\d+)?) in / (\d+-\d+) in layflat bed', text)
        if len(table) == 1:
            total, one, premium, comfort, main, width, length = table[0]
            counts = dict(zip(('delta-one', 'premium-select', 'comfort', 'main'),
                              map(int, (one, premium, comfort, main))))
            if sum(counts.values()) == int(total):
                return [{'kind': 'fleet-reference', 'type': 'A350-900', 'seats': counts,
                         'delta_one_width_in': width, 'delta_one_bed_in': length, 'dated_map': False}]
    if (site == 'virgin-atlantic' and 'Airbus A350-1000' in text
            and 'Virtual tours' in text and 'Upper Class Premium Economy' in text):
        return [{'kind': 'fleet-reference', 'type': 'A350-1000', 'dated_map': False,
                 'tour_cabins': ['upper-class', 'premium', 'economy'], 'seats': None}]
    if (site == 'british-airways' and 'Your baggage essentials' in text
            and re.search(r'If a journey with connecting flights includes .BA. and other airline codes, '
                          r'such as .AA. or .IB., your baggage allowance is generally determined by '
                          r'the airline that operates the longest flight in your itinerary\.', text)):
        return [{'kind': 'baggage-policy', 'scope': 'ba-and-other-codes',
                 'allowance_rule': 'generally-longest-flight-operator', 'through_check': None}]
    if site == 'heathrow-lodge' and 'Rooms' in text:
        rates = re.findall(r'From £([1-9]\d{0,4}) Family room (\(with garden access\)|with) '
                           r'1 Double and Single bed Room Facilities', text, re.I)
        if rates:
            return [{'kind': 'hotel-lead', 'currency': 'GBP', 'from_minor': int(rate) * 100,
                     'room': 'family-garden' if access.startswith('(') else 'family',
                     'occupancy': None, 'dates': None, 'availability': None} for rate, access in rates]
    if site == 'fastlane' and 'Heathrow to London' in text and 'taxi cost is per car' in text:
        vehicles = re.findall(r'(MPV [68]) Up to (\d) people, (\d+) large suitcases and (\d+) small bags '
                              r'£([1-9]\d{0,4}) £', text)
        if vehicles and len({v[0] for v in vehicles}) == len(vehicles):
            return [{'kind': 'ground-tariff', 'route': 'LHR-central-London', 'vehicle': vehicle,
                     'people': int(people), 'large_bags': int(large), 'small_bags': int(small),
                     'currency': 'GBP', 'per_car_minor': int(rate)*100, 'dated_total': None}
                    for vehicle, people, large, small, rate in vehicles]
    raise Stop('reference-template')


def search(web, query):
    site = query['site']
    url = PAGES[site].format(**query)
    page = web.open(url)
    if site == 'heathrow-lodge':
        page.get_by_text(re.compile('^Family room', re.I)).first.wait_for()
    else:
        page.locator('h1').first.wait_for()
    if site == 'heathrow':
        page.get_by_role('heading', name=re.compile('^' + query['flight'] + ' ')).first.wait_for()
    if urlsplit(web.check().url).path.rstrip('/') != urlsplit(url).path.rstrip('/'):
        raise Stop('reference-redirect')
    text = page.locator('body').inner_text()
    results = parse(text, query, datetime.now(timezone.utc).date())
    return {'state': 'observed', 'reason': 'reference-only', 'results': results}
