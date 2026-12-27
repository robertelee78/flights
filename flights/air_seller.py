"""Conservative, anonymous SAS flight search; never infer a quote from a search form."""
from __future__ import annotations

from datetime import date
import re

from flights.public_web import Stop

SITES = {'sas': ('www.flysas.com',)}


def _scope(query):
    if (not isinstance(query, dict) or query.get('site') != 'sas'
            or query.get('market') != 'US' or query.get('locale') != 'en-US'
            or query.get('cabin') not in ('business', 'first')
            or type(query.get('adults')) is not int or query['adults'] != 1
            or query.get('children') != []):
        raise Stop('unsupported-scope')
    for field in ('origin', 'destination'):
        if not isinstance(query.get(field), str) or not re.fullmatch(r'[A-Z]{3}', query[field]):
            raise Stop('unsupported-scope')
    if query['origin'] == query['destination']:
        raise Stop('unsupported-scope')
    try:
        outbound = date.fromisoformat(query['outbound'])
        inbound = date.fromisoformat(query['return_date'])
        if (outbound.isoformat() != query['outbound'] or inbound.isoformat() != query['return_date']
                or inbound <= outbound):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise Stop('unsupported-scope') from None


def _airport(web, index, code):
    page = web.check()
    field = page.locator('input[type="text"]').nth(index)
    web.act(field, 'fill', code)
    page = web.check()
    options = page.get_by_role('option').filter(has_text=re.compile(re.escape(code) + r'(?:\s|$)'))
    options = options.filter(has_not_text=re.compile(r'All airports', re.I))
    options.first.wait_for(state='visible', timeout=8000)
    web.check()
    if options.count() != 1:
        raise Stop('airport-ambiguous')
    web.act(options.first)
    page = web.check()
    if not re.search(r'(?:^|\s)' + re.escape(code) + r'$', page.locator('input[type="text"]').nth(index).input_value()):
        raise Stop('airport-selection-unverified')


def search(web, query):
    """Submit the witnessed search form, returning no fares without qualified results.

    The witnessed form did not specify a cabin. A form submission is not
    evidence that the requested cabin, seats, itinerary, or price are available.
    """
    _scope(query)
    page = web.open('https://www.flysas.com/us-en/')
    cookie = page.get_by_role('button', name='Allow all', exact=True)
    web.check()
    if cookie.is_visible():
        web.consent(cookie)
    _airport(web, 0, query['origin'])
    _airport(web, 1, query['destination'])
    page = web.check()
    web.act(page.get_by_role('button', name='Press to select dates'))
    for name, value in (('Outbound', query['outbound']), ('Return', query['return_date'])):
        page = web.check()
        field = page.get_by_label(name, exact=True)
        web.act(field, 'fill', value)
        web.check()
        if field.input_value() != value:
            raise Stop('date-selection-unverified')
    page = web.check()
    web.act(page.get_by_role('button', name='Done', exact=True))
    page = web.check()
    web.act(page.get_by_role('button', name='Search', exact=True))
    page = web.check()
    # Some security pages are not identifiable by the shared generic guard.
    heading = page.get_by_text('Access Restricted', exact=True)
    web.check()
    if heading.is_visible():
        raise Stop('access-restricted')
    return {'state': 'partial', 'reason': 'seller-results-unqualified', 'results': []}
