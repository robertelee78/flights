"""Condor US public round trip. Read the outbound list, never select a fare."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import re

from flights.public_web import Stop

SITES = {'condor': ('www.condor.com',)}


def _cookies(web, page, *, results=False):
    dialog = page.get_by_role('dialog', name='Privacy Information', exact=True)
    # In a fresh US context the notice hydrates after the search controls.
    if results and not dialog.is_visible():
        return
    dialog.wait_for(state='visible')
    web.check()
    if 'technologies like cookies' not in dialog.inner_text():
        raise Stop('privacy-choice-required')
    button = dialog.get_by_role('button', name='OK' if results else 'OK, Agree to CCPA', exact=True)
    web.consent(button, privacy_notice=True)
    dialog.wait_for(state='hidden')
    web.check()


def _airports(page, query):
    for name in ('origin', 'destination'):
        value = page.get_by_role('combobox', name=f'fc-booking-{name}-aria-label', exact=True).input_value()
        if not re.fullmatch(r'.+, ' + query[name] + r', [A-Z]{2}', value):
            raise Stop('airport-mismatch')


def _party(web, page, query):
    web.act(page.get_by_role('button', name=re.compile(r'^,? ?1 Passenger, Economy$')))
    dialog = page.get_by_role('dialog', name='Passengers', exact=True)
    web.act(dialog.get_by_role('button', name='fc-booking-travel-class-aria-label, Economy', exact=True))
    business = page.get_by_role('option', name='Business', exact=True)
    business.wait_for()
    web.act(business)
    if not dialog.get_by_role('button', name='fc-booking-travel-class-aria-label, Business', exact=True).is_visible():
        raise Stop('unverified-search-cabin')
    for label, initial, count in [('Adults Over 12 years on day of outbound trip', 1, query['adults']),
                                  ('Children 2-11 years on day of outbound trip', 0, len(query['children'])),
                                  ('Infants under 2 years on day of inbound trip', 0, 0)]:
        group = dialog.get_by_role('group', name=label, exact=True)
        for expected in range(initial, count+1):
            if group.inner_text().strip().splitlines()[1:2] != [str(expected)]:
                raise Stop('party-mismatch')
            if expected < count:
                web.act(group.get_by_role('button', name='add', exact=True))
    web.act(dialog.get_by_role('button', name='Done', exact=True))
    dialog.wait_for(state='hidden')


def _dates(web, page, query):
    requested = [date.fromisoformat(query[k]).strftime('%m/%d/%Y') for k in ('outbound', 'return_date')]
    blanks = page.get_by_text('MM/DD/YYYY', exact=True).filter(visible=True)
    if blanks.count() != 2:
        raise Stop('calendar-mismatch')
    web.act(blanks.first)
    fields = page.get_by_placeholder('MM/DD/YYYY', exact=True)
    if fields.count() != 2:
        raise Stop('calendar-mismatch')
    for index, value in enumerate(requested):
        field = fields.nth(index)
        web.act(field, 'fill', value)
        web.act(field, 'press', 'Tab')
        if field.input_value() != value:
            raise Stop('date-mismatch')
    web.act(page.get_by_role('button', name='Done', exact=True))
    count = query['adults'] + len(query['children'])
    text = ' '.join(web.check().locator('body').inner_text().split())
    if (f"{count} Passenger{'s' if count != 1 else ''}, Business" not in text or 'Round Trip' not in text
            or f'fc-booking-departure-date-aria-label {requested[0]}' not in text
            or f'fc-booking-return-date-aria-label {requested[1]}' not in text):
        raise Stop('search-scope-changed')


def _day(day):
    return f'{day:%b} {day.day}, {day.year}'


def parse(text, query):
    text = '\n'.join(' '.join(line.split()) for line in text.splitlines() if line.strip())
    origin, destination = query['origin'], query['destination']
    outbound, inbound = (date.fromisoformat(query[k]) for k in ('outbound', 'return_date'))
    party = query['adults'] + len(query['children'])
    scope = f"Round trip {party} passenger{'s' if party != 1 else ''} {_day(outbound)} to {_day(inbound)}"
    if ('Select outbound flight' not in text or scope not in text.splitlines()
            or not re.search(rf'\({origin}\) to [^\n]+ \({destination}\) roundtrip from\n', text)):
        raise Stop('results-scope-mismatch')
    cards = text.split('Departure on ')[1:]
    if not cards or len(cards) != text.splitlines().count('View journey details'):
        raise Stop('unrecognized-seller-results')
    results = []
    for card in cards:
        match = re.match(r'([A-Za-z]{3}, [A-Za-z]{3} \d{1,2}) at (\d\d:\d\d [ap]m) from [^\n]+ ([A-Z]{3})\n'
                         r'Arrival on ([A-Za-z]{3}, [A-Za-z]{3} \d{1,2}) at (\d\d:\d\d [ap]m) at [^\n]+ ([A-Z]{3})\n'
                         r'Flight time (\d{1,2})h (\d{1,2})min (\d) stops?\n', card)
        if not match or match[3] != origin or match[6] != destination:
            raise Stop('itinerary-mismatch')
        try:
            days = [outbound + timedelta(days=i) for i in range(3)]
            arrival = next(d for d in days if d.strftime('%a, %b ') + str(d.day) == match[4])
            if outbound.strftime('%a, %b ') + str(outbound.day) != match[1]:
                raise Stop('itinerary-date-mismatch')
            departure_time, arrival_time = (datetime.strptime(match[i], '%I:%M %p').strftime('%H:%M') for i in (2, 5))
        except (ValueError, StopIteration):
            raise Stop('itinerary-time-mismatch') from None
        carriers = card.partition('Flight carrier & flight number\n')[2].partition('\nView journey details')[0].splitlines()
        flights = [line.rpartition(' ')[2] for line in carriers]
        if len(flights) != int(match[9])+1 or not all(re.fullmatch('[A-Z0-9]{2}[0-9]{1,4}', n) for n in flights):
            raise Stop('flight-list-mismatch')
        prices = re.findall(r'^(Economy|Premium Economy|Business) Class (Classic|Flex|Light)\n'
                            r'Price per adult\nUSD ([1-9]\d{0,2}(?:,\d{3})*|[1-9]\d*)\.(\d\d)\nSelect flight$', card, re.M)
        if len(prices) != 1 or card.splitlines().count('Price per adult') != 1:
            raise Stop('unverified-fare-basis')
        cabin, brand, dollars, cents = prices[0]
        results.append(dict(kind='airline-lead', scope='outbound-only', origin=origin, destination=destination,
                            flights=flights, departure=f'{outbound}T{departure_time}', arrival=f'{arrival}T{arrival_time}',
                            stops=int(match[9]), displayed_cabin=cabin, brand=brand, currency='USD',
                            price_basis='per-adult', price_minor=int(dollars.replace(',', ''))*100 + int(cents),
                            exclusions=(['extra-connection'] if int(match[9]) > 2 else []) +
                                       (['cabin-mismatch'] if cabin != 'Business' else []),
                            party_total=None, segment_cabins=None, return_flight=None))
    return {'state': 'partial', 'reason': 'outbound-per-adult-only', 'results': results}


def _journey(text, card):
    """Read only positively matched leg details, not a second headline price."""
    sections = text.split('Journey details\n')
    if len(sections) != 2:
        raise Stop('detail-template')
    details = sections[1].split('\nSelect flight')[0]
    blocks = details.split('Departure on ')[1:]
    if len(blocks) != len(card['flights']):
        raise Stop('detail-flight-count')
    start = date.fromisoformat(card['departure'][:10])
    end = date.fromisoformat(card['arrival'][:10])
    dates = {day.strftime('%a, %b ') + str(day.day): str(day)
             for day in (start + timedelta(days=n) for n in range((end-start).days+1))}
    legs = []
    origin = card['origin']
    for number, block in zip(card['flights'], blocks):
        part = ' '.join(block.split())
        header = re.match(r'(\w{3}, \w{3} \d{1,2}) at (\d\d:\d\d [ap]m) from .+? ([A-Z]{3}) '
                          r'Arrival on (\w{3}, \w{3} \d{1,2}) at (\d\d:\d\d [ap]m) at .+? ([A-Z]{3}) '
                          r'Flight time (\d{1,2})h ([0-5]?\d)min ', part)
        label = part.partition('Flight carrier & flight number ')[2]
        if (not header or header[3] != origin or header[1] not in dates or header[4] not in dates
                or not re.match(r'[^,]+? ' + re.escape(number) + r'(?: |,|$)', label)):
            raise Stop('detail-scope-mismatch')
        try:
            dep, arr = [dates[header[i]] + 'T' + datetime.strptime(header[i+1], '%I:%M %p').strftime('%H:%M')
                        for i in (1,4)]
        except ValueError:
            raise Stop('detail-time-mismatch') from None
        aircraft = re.search(r', Aircraft ((?:Airbus|Boeing|Embraer) [A-Z0-9][a-zA-Z0-9-]{1,20})(?: |$)', label)
        transfer = re.search(r'Transfer in .+?, (\d{1,2})h ([0-5]?\d)min', label)
        legs.append(dict(flight=number, origin=origin, destination=header[6], departure=dep, arrival=arr,
                         duration_minutes=int(header[7])*60+int(header[8]), equipment=aircraft[1] if aircraft else None,
                         onward_minutes=int(transfer[1])*60+int(transfer[2]) if transfer else None,
                         terminal=None, cabin=None))
        origin = header[6]
    if (origin != card['destination'] or legs[0]['departure'] != card['departure']
            or legs[-1]['arrival'] != card['arrival']):
        raise Stop('detail-endpoint-mismatch')
    return legs


def search(web, query):
    if query['cabin'] != 'business' or any(age > 11 for age in query['children']):
        raise Stop('unsupported-scope')
    page = web.open('https://www.condor.com/en-us/flights-from-{origin_city}-to-{destination_city}'.format(**query))
    page.get_by_role('heading', name=re.compile('^Flights from ')).first.wait_for()
    _cookies(web, web.check())
    _airports(page, query)
    _party(web, page, query)
    _dates(web, page, query)
    _airports(page, query)
    web.act(page.get_by_role('button', name='Search for flights', exact=True))
    page.get_by_text('Select outbound flight', exact=True).first.wait_for()
    web.check()
    page.get_by_text('View journey details', exact=True).first.wait_for()
    page.get_by_text('Searching for flights...', exact=True).wait_for(state='hidden')
    _cookies(web, web.check(), results=True)
    result = parse(web.check().locator('body').inner_text(), query)
    controls = page.get_by_text('View journey details', exact=True).filter(visible=True)
    if len(result['results']) == 1 and controls.count() == 1:
        web.act(controls)
        page.get_by_text('Journey details', exact=True).first.wait_for()
        card = result['results'][0]
        card['legs'] = _journey(web.check().locator('body').inner_text(), card)
    else:
        result['reason'] = 'multiple-cards-detail-unverified'
    return result
