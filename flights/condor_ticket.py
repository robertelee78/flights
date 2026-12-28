"""Read Condor's signed-out Business fare summary. Never continue past it."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import re

from flights import condor
from flights.public_web import Stop

SITES = condor.SITES
_MONEY = r'USD ((?:0|[1-9]\d{0,2}(?:,\d{3})*|[1-9]\d*)\.\d\d)'


def _lines(text):
    return '\n'.join(' '.join(line.split()) for line in text.splitlines() if line.strip())


def _scope(text, query):
    count = query['adults'] + len(query['children'])
    day = condor._day(date.fromisoformat(query['outbound']))
    trip = 'One way'
    if query['return_date']:
        trip = 'Round trip'
        day += ' to ' + condor._day(date.fromisoformat(query['return_date']))
    description = f"{trip} {count} passenger{'s' if count != 1 else ''} {day}"
    if 'A technical problem has occurred' in text or 'Restart process' in text:
        raise Stop('seller-technical-error')
    if (description not in text.splitlines() or not re.search(
                rf"\({query['origin']}\) to [^\n]+ \({query['destination']}\)(?: roundtrip from)?$", text, re.M)):
        raise Stop('ticket-scope-mismatch')


def _match(text, leg):
    # Match the dated nonstop, not the cheapest compartment advertised on it.
    match = re.search(r'^Departure on (.+?) at (\d\d:\d\d [ap]m) from .+? ([A-Z]{3})\n'
                      r'Arrival on (.+?) at (\d\d:\d\d [ap]m) at .+? ([A-Z]{3})\n'
                      r'Flight time (\d{1,2})h ([0-5]?\d)min Nonstop$', text, re.M)
    numbers = re.findall(r'^Flight carrier & flight number\nCondor (DE\d{1,4})$', text, re.M)
    if (not match or (match[3], match[6]) != (leg['origin'], leg['destination']) or numbers != [leg['flight']]
            or text.count('Departure on ') != 1 or text.count('Arrival on ') != 1):
        raise Stop('selected-flight-mismatch')
    try:
        first = date.fromisoformat(leg['date'])
        days = {d.strftime('%a, %b ') + str(d.day): d.isoformat()
                for d in (first + timedelta(days=n) for n in (-1, 0, 1, 2))}
        times = [days[match[i]] + 'T' + datetime.strptime(match[i+1], '%I:%M %p').strftime('%H:%M') for i in (1, 4)]
    except (KeyError, ValueError, OverflowError):
        raise Stop('selected-clock-mismatch') from None
    if times[0][:10] != leg['date'] or any(leg[k] and leg[k][:16] != stamp
                                          for k, stamp in zip(('departure', 'arrival'), times)):
        raise Stop('selected-clock-mismatch')
    return dict(leg, departure=times[0], arrival=times[1], duration_minutes=int(match[7])*60+int(match[8]),
                cabin='business', terminal=None)


def summary(text, query):
    text = _lines(text)
    _scope(text, query)
    sections = re.split(r'^(?:Outbound flight|Return flight|Price overview)$', text, flags=re.M)
    if ('Trip summary' not in sections[0].splitlines() or len(sections) != len(query['legs']) + 2
            or re.findall(r'^(?:Outbound flight|Return flight|Price overview)$', text, re.M) !=
            ['Outbound flight'] + (['Return flight'] if query['return_date'] else []) + ['Price overview']):
        raise Stop('ticket-summary-mismatch')
    legs = []
    for section, leg in zip(sections[1:-1], query['legs']):
        if section.splitlines()[1:3] != ['Selected compartment:', 'Business Class '+query['brand']]:
            raise Stop('selected-cabin-mismatch')
        legs.append(_match(section, leg))
    amounts = {}
    for key, label in (('base', 'Base flight price'), ('extras', 'Extras'), ('taxes', 'Flight taxes and fees'),
                       ('other', 'Other fees'), ('total', 'Total price')):
        found = re.findall('^' + label + '\n' + _MONEY + '$', sections[-1], re.M)
        if len(found) != 1 or sections[-1].splitlines().count(label) != 1:
            raise Stop('incomplete-price-breakdown')
        amounts[key] = int(found[0].replace(',', '').replace('.', ''))
    if ('Including all taxes and fees' not in sections[-1].splitlines() or not amounts['total']
            or amounts['total'] != sum(amounts[k] for k in ('base', 'extras', 'taxes', 'other'))):
        raise Stop('price-does-not-balance')
    return dict(kind='ticket-summary', legs=legs, shape=query['shape'], currency='USD', amounts_minor=amounts,
                party_size=query['adults']+len(query['children']), brand=query['brand'],
                taxes_included=True, price_basis='whole-party', review_verified=False,
                gaps=['seat-selection-cost', 'terminal-confirmation', 'airline-rules', 'party-seat-fit'])


def _select(web, query, index):
    page = web.check()
    direction = 'Return' if index else 'Outbound'
    page.get_by_role('heading', name='Select '+direction.lower()+' flight', exact=True).wait_for()
    page.get_by_text('Searching for flights...', exact=True).wait_for(state='hidden')
    page.get_by_text('View journey details', exact=True).first.wait_for()
    if not index:
        condor._cookies(web, web.check(), results=True)
    _scope(_lines(web.check().locator('body').inner_text()), query)
    leg = query['legs'][index]
    # The adjacent detail button can run into the flight number in textContent.
    # Bind by the displayed carrier line, including the whole number.
    candidates = page.get_by_role('main').get_by_role('listitem').filter(has_text=leg['flight'])
    matched = [row for row in candidates.all() if 'Condor '+leg['flight'] in _lines(row.inner_text()).splitlines()]
    if len(matched) != 1:
        raise Stop('selected-flight-absent-or-ambiguous')
    card, = matched
    _match(_lines(card.inner_text()), leg)
    web.act(card.get_by_role('button', name='Select flight', exact=True))
    if not index:
        page.get_by_role('heading', name='Select your compartment', exact=True).wait_for()
        cabin = page.get_by_role('heading', name='Business Class', exact=True).locator(
            'xpath=ancestor::*[.//button[normalize-space(.)="Select compartment"]][1]')
        web.act(cabin.get_by_role('button', name='Select compartment', exact=True))
    page.get_by_role('heading', name=direction+': select your fare', exact=True).wait_for()
    _scope(_lines(web.check().locator('body').inner_text()), query)
    if not page.get_by_role('radio', name='Business Class', exact=True).is_checked():
        raise Stop('selected-cabin-mismatch')
    fare = page.get_by_role('heading', name=query['brand'], exact=True).locator(
        'xpath=ancestor::*[.//button[normalize-space(.)="Select fare"]][1]')
    if fare.count() != 1 or not re.search(r'Price per adult\n'+_MONEY+'$', _lines(fare.inner_text()), re.M):
        raise Stop('fare-unavailable')
    web.act(fare.get_by_role('button', name='Select fare', exact=True))


def search(web, query):
    if (query['shape'] not in ('one_way','return') or query['brand'] not in ('Classic','Choice','Flex')
            or len(query['legs']) != (2 if query['return_date'] else 1) or query['cabin'] != 'business'
            or any(not 2 <= age <= 11 for age in query['children'])):
        raise Stop('unsupported-ticket-shape')
    page = web.open('https://www.condor.com/en-us/flights-from-{origin_city}-to-{destination_city}'.format(**query))
    page.get_by_role('heading',name=re.compile('^Flights from ')).first.wait_for()
    condor._cookies(web, page)
    condor._airports(page, query)
    if not query['return_date']:
        web.act(page.get_by_role('button', name='fc-booking-journey-type-aria-label, Round Trip', exact=True))
        web.act(page.get_by_role('option', name='One-way', exact=True))
        page.get_by_role('button', name=re.compile('journey-type-aria-label, One-way')).wait_for()
        page.get_by_role('button', name=re.compile('fc-booking-return-date-aria-label')).wait_for(state='hidden')
    condor._party(web, page, query)
    if query['return_date']:
        condor._dates(web, page, query)
    else:
        stamp = date.fromisoformat(query['outbound']).strftime('%m/%d/%Y')
        web.act(page.get_by_text('MM/DD/YYYY', exact=True).filter(visible=True))
        field = page.get_by_placeholder('MM/DD/YYYY', exact=True)
        web.act(field,'fill',stamp)
        web.act(field,'press','Tab')
        done = page.get_by_role('button', name='Done', exact=True)
        if done.is_visible():
            web.act(done)
        text = _lines(web.check().locator('body').inner_text())
        if not all(label in text.splitlines() for label in ('One-way', stamp)):
            raise Stop('date-mismatch')
    condor._airports(page, query)
    web.act(page.get_by_role('button', name='Search for flights', exact=True))
    for index in range(len(query['legs'])):
        _select(web, query, index)
    page.get_by_role('heading', name='Trip summary', exact=True).wait_for()
    page.get_by_text('Including all taxes and fees', exact=True).first.wait_for()
    page.locator('body').filter(has_text=re.compile(r'Total price\s*USD\s*[0-9]')).wait_for()
    # No passenger, extra, seat or next-step control is ever activated.
    result = summary(web.check().locator('body').inner_text(), query)
    controls = page.get_by_role('button', name='View journey details', exact=True)
    if controls.count() != len(result['legs']):
        raise Stop('detail-flight-count')
    for i, leg in enumerate(result['legs']):
        web.act(controls.nth(i))
        dialog = page.get_by_role('dialog', name='Journey details', exact=True)
        dialog.wait_for()
        web.check()
        data = condor._journey(_lines(dialog.inner_text()), dict(leg, flights=[leg['flight']]))[0]
        leg['equipment'] = data['equipment']
        web.act(dialog.get_by_role('button', name='Close', exact=True))
        dialog.wait_for(state='hidden')
    final = summary(web.check().locator('body').inner_text(), query)
    if final['amounts_minor'] != result['amounts_minor']:
        raise Stop('price-changed')
    return dict(state='observed',reason='ticket-price-before-extras',results=[result])
