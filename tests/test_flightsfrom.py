"""Synthetic directed roster coverage; never open a public site from tests."""
import unittest
from unittest.mock import MagicMock

from flights.flightsfrom import search
from flights.public_web import Stop


def query(kind='departures', **changes):
    value = {'site': 'flightsfrom', 'market': 'US', 'locale': 'en-US', 'kind': kind}
    value.update({'airport': 'AAA'} if kind == 'departures' else {'origin': 'AAA', 'destination': 'BBB'})
    value.update(changes)
    return value


def collection(items):
    locator = MagicMock()
    locator.count.return_value = len(items)
    locator.all.return_value = items
    locator.all_inner_texts.return_value = items
    return locator


def logos(codes):
    images = []
    for code in codes:
        image = MagicMock()
        attributes = {'src': 'https://images.flightsfrom.com/airlines/100/' + code + '_100px.png',
                      'alt': 'Synthetic Air ' + code, 'title': 'Synthetic Air ' + code}
        image.get_attribute.side_effect = attributes.get
        images.append(image)
    return images


def roster(destinations=('BBB', 'CCC'), advertised=None, overflow=False, expanded=True):
    web, page = MagicMock(), MagicMock()
    page.url = 'https://www.flightsfrom.com/AAA'
    web.open.return_value = web.check.return_value = page
    advertised = len(destinations) if advertised is None else advertised
    body = collection([])
    body.inner_text.return_value = (
        'Alpha International (AAA) is a large airport in Example. '
        'You can fly to %s destinations with 2 airlines in scheduled passenger traffic.' % advertised)
    headings = collection(['All scheduled direct (non-stop) flights from Alpha (AAA)'])
    found = collection([None])
    found.inner_text.return_value = 'Found %s routes with direct flights from Alpha' % advertised
    control = collection([None] if expanded else [])
    links = []
    rows = []
    for destination in destinations:
        link, row = MagicMock(), MagicMock()
        link.get_attribute.return_value = '/AAA-' + destination
        link.inner_text.return_value = destination + ' Synthetic destination'
        link.locator.return_value = row
        row.locator.return_value = collection(logos(['AB']))
        row.inner_text.return_value = destination + ' Synthetic destination\n' + ('+2\n' if overflow else '')
        links.append(link)
        rows.append(row)
    def locate(selector):
        if selector == 'h1:visible':
            return headings
        if selector == 'body':
            return body
        if selector.startswith('.ff-li-list:visible .ff-row-name a'):
            return collection(links)
        raise AssertionError(selector)
    page.locator.side_effect = locate
    def text(value, **kwargs):
        result = MagicMock()
        result.filter.return_value = control if value == 'Show all destinations' else found
        return result
    page.get_by_text.side_effect = text
    return web, page, links, rows, control, found, body, headings


def carriers(codes=('AB', 'B2', 'G3'), advertised=3):
    web, page, section = MagicMock(), MagicMock(), MagicMock()
    page.url = 'https://www.flightsfrom.com/AAA-BBB'
    web.open.return_value = web.check.return_value = page
    section.count.return_value = 1
    headings = collection(['Airlines with direct flights from Alpha (AAA) to Beta (BBB)'])
    images = logos(codes)
    def locate(selector):
        if selector == 'h2:visible':
            return headings
        if selector == 'img[src*="/airlines/"]:visible':
            return collection(images)
        raise AssertionError(selector)
    section.locator.side_effect = locate
    section.inner_text.return_value = 'Synthetic Air AB\nSynthetic Air B2\nSynthetic Air G3\nBEGINS IN 2030-04-01'
    body = MagicMock()
    body.inner_text.return_value = 'All flight schedules. This route is operated by %s airlines.' % advertised
    page.locator.side_effect = lambda selector: section if selector == '#direct-airlines:visible' else body
    return web, page, section, images, headings, body


class FlightsFromTests(unittest.TestCase):
    def test_single_airline_and_destination_summary(self):
        web, _, _, rows, _, found, body, _ = roster(destinations=('BBB',))
        body.inner_text.return_value = body.inner_text.return_value.replace('destinations with 2 airlines', 'destination with 1 airline')
        found.inner_text.return_value = 'Found 1 route with direct flights from Alpha'
        rows[0].inner_text.return_value += 'NEW AIRLINE: APRIL 7, 2030'
        result = search(web, query())
        self.assertTrue(result['exhausted'])
        self.assertEqual(result['results'][0]['season_notices'], [dict(kind='new_airline',date_label='APRIL 7, 2030')])

    def test_departures_expand_before_reading_the_complete_directed_roster(self):
        web, page, links, rows, control, _, _, _ = roster()
        def expand(locator):
            self.assertIs(locator, control)
            links[0].inner_text.assert_not_called()
        web.act.side_effect = expand
        result = search(web, query())
        self.assertEqual(result, {
            'state': 'observed', 'reason': 'departure-roster-observed', 'advertised': 2, 'exhausted': True,
            'results': [{'kind': 'edge', 'origin': 'AAA', 'destination': destination,
                         'carriers': ['AB'], 'carriers_complete': True} for destination in ('BBB', 'CCC')]})
        web.open.assert_called_once_with('https://www.flightsfrom.com/AAA')
        web.consent.assert_not_called()

    def test_overflow_keeps_carrier_gap_even_when_destinations_are_exhausted(self):
        web, *_ = roster(overflow=True)
        result = search(web, query())
        self.assertEqual((result['state'], result['reason'], result['exhausted']),
                         ('partial', 'carrier-overflow', True))
        self.assertEqual(result['results'][0]['carriers'], ['AB'])
        self.assertFalse(result['results'][0]['carriers_complete'])
        web.open.assert_called_once()

    def test_unexpanded_or_short_roster_never_claims_exhaustion(self):
        web, *_ = roster(advertised=4, expanded=False)
        result = search(web, query())
        self.assertEqual((result['reason'], result['exhausted'], len(result['results'])),
                         ('roster-count-mismatch', False, 2))
        web.act.assert_not_called()

    def test_duplicate_edges_do_not_fill_the_denominator(self):
        web, *_ = roster(destinations=('BBB', 'BBB'))
        result = search(web, query())
        self.assertEqual(result['reason'], 'roster-duplicate-edge')
        self.assertFalse(result['exhausted'])
        self.assertEqual([edge['destination'] for edge in result['results']], ['BBB'])

    def test_advertised_count_conflict_stops_instead_of_reporting_a_negative(self):
        web, _, _, _, _, _, body, _ = roster()
        body.inner_text.return_value = ('Alpha (AAA) is a large airport. '
                                      'You can fly to 3 destinations with 2 airlines in scheduled passenger traffic.')
        with self.assertRaises(Stop) as raised:
            search(web, query())
        self.assertEqual(raised.exception.reason, 'roster-count-conflict')

    def test_wrong_airport_heading_or_redirect_does_not_supply_a_roster(self):
        for wrong_url in (False, True):
            web, page, _, _, _, _, _, headings = roster()
            if wrong_url:
                page.url = 'https://www.flightsfrom.com/CCC'
            else:
                headings.all_inner_texts.return_value = ['All scheduled direct (non-stop) flights from Gamma (CCC)']
            with self.subTest(redirect=wrong_url), self.assertRaises(Stop) as raised:
                search(web, query())
            self.assertEqual(raised.exception.reason, 'roster-scope')

    def test_malformed_self_reverse_and_label_mismatched_edges_are_not_accepted(self):
        for href, label in (('/BBB-AAA', 'BBB Synthetic'), ('/AAA-AAA', 'AAA Synthetic'),
                            ('/AAA-BBB?filter=1', 'BBB Synthetic'), ('/AAA-BBB', 'CCC Synthetic')):
            web, _, links, *_ = roster()
            links[0].get_attribute.return_value = href
            links[0].inner_text.return_value = label
            with self.subTest(href=href, label=label), self.assertRaises(Stop) as raised:
                search(web, query())
            self.assertEqual(raised.exception.reason, 'roster-edge-scope')

    def test_missing_or_untrusted_logo_never_invents_a_code(self):
        for source in ('https://untrusted.invalid/airlines/100/AB_100px.png',
                       'https://images.flightsfrom.com/airlines/100/NAME_100px.png', None):
            web, _, _, rows, *_ = roster()
            image = logos(['AB'])[0]
            image.get_attribute.side_effect = lambda key, src=source: src if key == 'src' else 'Synthetic Air'
            rows[0].locator.return_value = collection([image])
            result = search(web, query())
            self.assertEqual(result['reason'], 'carrier-unresolved')
            self.assertEqual(result['results'][0]['carriers'], [])
            self.assertFalse(result['results'][0]['carriers_complete'])

    def test_empty_logo_list_keeps_discovered_edge_but_not_carrier_completeness(self):
        web, _, _, rows, *_ = roster()
        rows[0].locator.return_value = collection([])
        result = search(web, query())
        self.assertEqual(result['results'][0]['destination'], 'BBB')
        self.assertFalse(result['results'][0]['carriers_complete'])
        self.assertEqual(result['state'], 'partial')

    def test_route_resolves_all_carriers_including_future_service_without_price_actions(self):
        web, *_ = carriers()
        result = search(web, query('carriers'))
        self.assertEqual(result, {'state': 'observed', 'reason': 'carrier-roster-observed',
                                 'advertised': 3, 'exhausted': True,
                                 'results': [{'kind': 'edge', 'origin': 'AAA', 'destination': 'BBB',
                                              'carriers': ['AB', 'B2', 'G3'], 'carriers_complete': True,
                                              'season_notices':[dict(kind='begins_in',date_label='2030-04-01')]}]})
        web.open.assert_called_once_with('https://www.flightsfrom.com/AAA-BBB')
        web.act.assert_not_called()
        web.consent.assert_not_called()

    def test_route_airline_count_mismatch_and_duplicate_logos_remain_partial(self):
        for codes, expected in ((('AB', 'B2'), 'carrier-count-mismatch'),
                                (('AB', 'B2', 'G3', 'AB'), 'carrier-unresolved')):
            web, *_ = carriers(codes=codes)
            result = search(web, query('carriers'))
            self.assertEqual(result['reason'], expected)
            self.assertFalse(result['exhausted'])
            self.assertFalse(result['results'][0]['carriers_complete'])

    def test_route_scope_must_match_direction_not_just_endpoint_presence(self):
        web, _, _, _, headings, _ = carriers()
        headings.all_inner_texts.return_value = ['Airlines with direct flights from Beta (BBB) to Alpha (AAA)']
        with self.assertRaises(Stop) as raised:
            search(web, query('carriers'))
        self.assertEqual(raised.exception.reason, 'carrier-scope')

    def test_count_absence_is_unknown_not_a_no_carrier_result(self):
        web, _, _, _, _, body = carriers()
        body.inner_text.return_value = 'No matching schedule template'
        with self.assertRaises(Stop) as raised:
            search(web, query('carriers'))
        self.assertEqual(raised.exception.reason, 'carrier-count-unresolved')

    def test_unsupported_scope_and_arrivals_do_not_open_a_browser(self):
        invalid = [query(kind='arrivals'), query(city='Alpha'), query(airport='AA/A'),
                   query(locale='en-GB'), query(market='GB'), query(site='other'),
                   query('carriers', destination='AAA'), query('carriers', city='Beta')]
        for value in invalid:
            web = MagicMock()
            with self.subTest(value=value), self.assertRaises(Stop) as raised:
                search(web, value)
            self.assertEqual(raised.exception.reason, 'unsupported-scope')
            web.open.assert_not_called()

    def test_cancellation_or_challenge_after_expansion_propagates(self):
        for reason in ('cancelled', 'authentication-or-challenge', 'action-budget'):
            web, *_ = roster()
            web.act.side_effect = Stop(reason)
            with self.subTest(reason=reason), self.assertRaises(Stop) as raised:
                search(web, query())
            self.assertEqual(raised.exception.reason, reason)


if __name__ == '__main__':
    unittest.main()
