import re
import unittest

from flights.flightconnections import search
from flights.public_web import Stop


BASE = {'site': 'flightconnections', 'market': 'US', 'locale': 'en-US'}


class Locator:
    def __init__(self, nodes=()):
        self._nodes = nodes if callable(nodes) else list(nodes)

    @property
    def nodes(self):
        return self._nodes() if callable(self._nodes) else self._nodes

    @property
    def first(self):
        return Locator(lambda: self.nodes[:1])

    @property
    def last(self):
        return Locator(lambda: self.nodes[-1:])

    def wait_for(self):
        if not self.nodes:
            raise AssertionError('Expected a synthetic control or route')

    def filter(self, *, has_text):
        return Locator(lambda: [node for node in self.nodes
                                if (has_text.search(node.text) if hasattr(has_text, 'search') else has_text in node.text)])

    def count(self):
        return len(self.nodes)

    def all(self):
        return [Locator([node]) for node in self.nodes]

    def all_inner_texts(self):
        return [node.text for node in self.nodes]

    def inner_text(self):
        if len(self.nodes) != 1:
            raise AssertionError('Expected one synthetic element')
        return self.nodes[0].text.strip()

    def get_attribute(self, name):
        return self.nodes[0].attributes.get(name)

    def locator(self, selector):
        return self.nodes[0].locator(selector)


class Node:
    def __init__(self, text='', **attributes):
        self.text = text
        self.attributes = attributes
        self.children = {}

    def locator(self, selector):
        return Locator(lambda: self.children.get(selector, ()))


class Page(Node):
    def __init__(self, title):
        super().__init__()
        self.page_title = title

    def title(self):
        return self.page_title


class Web:
    def __init__(self, page, expansion=None):
        self.page = page
        self.expansion = expansion
        self.opened = []
        self.actions = []
        self.stop = None

    def open(self, url):
        self.opened.append(url)
        return self.check()

    def check(self):
        if self.stop:
            raise Stop(self.stop)
        return self.page

    def act(self, locator):
        self.check()
        if locator.count() != 1:
            raise AssertionError('Expected an unambiguous visible control')
        self.actions.append(locator.inner_text())
        if self.expansion:
            self.expansion(locator)
        return self.check()


ALL_LINKS = 'a[href*="flights-from-"]'
LINKS = ALL_LINKS + ':visible'
BUTTONS = '.show-all-destinations-btn:visible'
SECTION = '.route-page-airlines:visible'
LABELS = '.airline-schedule-button:visible'


def roster(kind='departures', *, advertised=2, expanded=True):
    direction = 'from' if kind == 'departures' else 'to'
    title = f'Flights {direction} Alpha (AAA)'
    page = Page(title)
    page.children['h1:visible'] = [Node(title)]
    page.children['h2:visible'] = [Node(f'Non-stop flights {direction} Alpha (AAA)')]
    count = (f'Alpha Airport has non-stop passenger flights scheduled to {advertised} destinations in 2 countries.'
             if kind == 'departures' else
             f'In total there are {advertised} airports around the world that have direct flights to Alpha, spread around 2 cities.')
    page.children['body'] = [Node(count)]
    suffix = '/ month' if kind == 'departures' else 'this month'
    pairs = [('AAA', 'BBB'), ('AAA', 'CCC')] if kind == 'departures' else [('BBB', 'AAA'), ('CCC', 'AAA')]
    nodes = [Node(f'{city} ({other})\n{flights} flights {suffix}',
                  href=f'/flights-from-{origin.lower()}-to-{destination.lower()}')
             for (origin, destination), city, other, flights in
             zip(pairs, ['Bravo', 'Charlie'], ['BBB', 'CCC'], [7, 0])]
    # An indirect airport link is visible but has no monthly-service label.
    indirect = Node('Delta (DDD)\nExample Country', href='/flights-from-aaa-to-ddd')
    page.children[LINKS] = (nodes if expanded else nodes[:1]) + [indirect]
    page.children[ALL_LINKS] = nodes + [indirect]
    expand_button = Node('\nShow all')
    page.children[BUTTONS] = [expand_button, Node('Show all')]

    def expand(locator):
        if locator.nodes[0] is expand_button:
            page.children[LINKS] = nodes + [indirect]
            page.children[BUTTONS] = [Node('Show all')]

    return Web(page, expand), dict(BASE, kind=kind, airport='AAA', city='alpha')


def carrier(*, reverse=False, labels=None, advertised=2, schedules=None):
    origin, destination = ('BBB', 'AAA') if reverse else ('AAA', 'BBB')
    departure, arrival = ('Bravo', 'Alpha') if reverse else ('Alpha', 'Bravo')
    page = Page(f'Flights from {departure} to {arrival}: {origin} to {destination} Flights + Flight Schedule')
    page.children['h1:visible'] = [Node(f'Direct flights from {departure} to {arrival}')]
    labels = ['Example Airways (X1)', 'Other Air (Q2)'] if labels is None else labels
    names = [re.sub(r' \([A-Z0-9]{2}\)$', '', label) for label in labels]
    schedules = names if schedules is None else schedules
    page.children['h2:visible'] = [Node(f'\t{name} flight schedule\nfrom {departure} to {arrival}') for name in schedules]
    section = Node(f'In total there are {advertised} airlines operating nonstop flights from '
                   f'{departure} {origin} to {arrival} {destination}.')
    section.children[LABELS] = [Node(label) for label in labels]
    page.children[SECTION] = [section]
    return Web(page), dict(BASE, kind='carriers', origin=origin, destination=destination)


class FlightConnectionsTest(unittest.TestCase):
    def test_single_country_does_not_block_domestic_roster(self):
        web, query = roster()
        body = web.page.children['body'][0]
        body.text = body.text.replace('in 2 countries.', 'in 1 country.')
        result = search(web,query)
        self.assertTrue(result['exhausted'])
        self.assertEqual([e['destination'] for e in result['results']], ['BBB','CCC'])

    def test_expands_both_directed_rosters_without_erasing_zero_month_services(self):
        for kind in ('departures', 'arrivals'):
            with self.subTest(kind=kind):
                web, query = roster(kind, expanded=False)
                result = search(web, query)
                self.assertEqual((result['state'], result['advertised'], result['exhausted']), ('observed', 2, True))
                self.assertEqual(web.actions, ['Show all'])
                self.assertEqual(len(result['results']), 2)
                expected = [('AAA', 'BBB'), ('AAA', 'CCC')] if kind == 'departures' else [('BBB', 'AAA'), ('CCC', 'AAA')]
                self.assertEqual([(edge['origin'], edge['destination']) for edge in result['results']], expected)
                self.assertTrue(all(edge['carriers'] == [] and not edge['carriers_complete'] for edge in result['results']))
                direction = 'from' if kind == 'departures' else 'to'
                self.assertEqual(web.opened, [f'https://www.flightconnections.com/flights-{direction}-alpha-aaa'])

    def test_unexpanded_and_count_mismatches_preserve_partial_edges(self):
        for kind in ('departures', 'arrivals'):
            web, query = roster(kind, expanded=False)
            web.expansion = None
            result = search(web, query)
            self.assertEqual((result['state'], result['reason'], result['exhausted']),
                             ('partial', 'roster-count-mismatch', False))
            self.assertEqual(result['advertised'], 2)
            self.assertEqual(len(result['results']), 1)

    def test_wrong_direction_or_nonstop_scope_is_never_accepted(self):
        for kind in ('departures', 'arrivals'):
            web, query = roster(kind)
            web.page.children[LINKS][0].attributes['href'] = '/flights-from-bbb-to-aaa' if kind == 'departures' else '/flights-from-aaa-to-bbb'
            with self.assertRaisesRegex(Stop, 'roster-direction'):
                search(web, query)
            web, query = roster(kind)
            web.page.children['h2:visible'] = [Node('Connecting flights from Alpha (AAA)')]
            with self.assertRaisesRegex(Stop, 'roster-scope'):
                search(web, query)

    def test_duplicate_malformed_and_external_entries_are_not_completeness(self):
        for mutate in (
                lambda nodes: nodes.append(nodes[0]),
                lambda nodes: setattr(nodes[0], 'text', 'Bravo (BBB)\nmonthly flights'),
                lambda nodes: nodes[0].attributes.update(href='https://untrusted.example/flights-from-aaa-to-bbb'),
                lambda nodes: nodes[0].attributes.update(href='javascript:/flights-from-aaa-to-bbb'),
                lambda nodes: nodes[0].attributes.update(href='/flights-from-aaa-to-bbb?indirect=1')):
            web, query = roster()
            mutate(web.page.children[LINKS])
            result = search(web, query)
            self.assertEqual((result['state'], result['exhausted']), ('partial', False))

    def test_carriers_are_explicit_codes_validated_against_each_directed_schedule(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                web, query = carrier(reverse=reverse)
                result = search(web, query)
                self.assertEqual((result['state'], result['advertised'], result['exhausted']), ('observed', 2, True))
                self.assertEqual(result['results'], [{'kind': 'edge', 'origin': query['origin'],
                                                     'destination': query['destination'], 'carriers': ['X1', 'Q2'],
                                                     'carriers_complete': True}])
                self.assertEqual(web.actions, [])

    def test_unknown_names_codes_and_missing_schedule_do_not_invent_carriers(self):
        cases = [(['Example Airways (X1)', 'Uncoded Air'], None, ['X1']),
                 (['Example Airways (X1)', 'Other Air (Q2)'], ['Example Airways'], ['X1']),
                 (['Example Airways (X1)', 'Other Air (22)'], None, ['X1']),
                 (['Example Airways (X1)', 'Other Air (X1)'], None, ['X1'])]
        for labels, schedules, codes in cases:
            with self.subTest(labels=labels, schedules=schedules):
                web, query = carrier(labels=labels, schedules=schedules)
                result = search(web, query)
                edge, = result['results']
                self.assertEqual(result['state'], 'partial')
                self.assertFalse(result['exhausted'])
                self.assertFalse(edge['carriers_complete'])
                self.assertEqual(edge['carriers'], codes)
                self.assertEqual(edge['unknown_carriers'], ['carrier-label-2'])
                self.assertNotIn(labels[1], str(result))

    def test_hidden_overflow_missing_labels_and_extra_schedules_are_partial(self):
        for labels, schedules in [(['Example Airways (X1)'], None),
                                  (['Example Airways (X1)', 'Other Air (Q2)'], ['Example Airways', 'Other Air', 'Hidden Air'])]:
            web, query = carrier(labels=labels, schedules=schedules)
            result = search(web, query)
            self.assertEqual(result['reason'], 'carrier-count-mismatch')
            self.assertFalse(result['results'][0]['carriers_complete'])
            self.assertFalse(result['exhausted'])

    def test_carrier_count_and_direction_are_independently_checked(self):
        web, query = carrier()
        section = web.page.children[SECTION][0]
        section.text = section.text.replace('Alpha AAA to Bravo BBB', 'Bravo BBB to Alpha AAA')
        with self.assertRaisesRegex(Stop, 'carrier-scope'):
            search(web, query)
        web, query = carrier(advertised=3)
        result = search(web, query)
        self.assertEqual((result['advertised'], result['state'], result['exhausted']), (3, 'partial', False))

    def test_unsupported_inputs_stop_before_open(self):
        changes = [dict(site='other'), dict(market='CA'), dict(locale='en-GB'), dict(kind='prices'),
                   dict(airport='AAA/'), dict(city='https://other.example'), dict(city='../alpha')]
        for change in changes:
            web, query = roster()
            with self.subTest(change=change), self.assertRaisesRegex(Stop, 'unsupported-scope'):
                search(web, {**query, **change})
            self.assertEqual(web.opened, [])
        for change in [dict(origin='AA'), dict(destination='AAA'), dict(destination=None)]:
            web, query = carrier()
            with self.assertRaisesRegex(Stop, 'unsupported-scope'):
                search(web, {**query, **change})
            self.assertEqual(web.opened, [])

    def test_cancel_or_challenge_during_expansion_propagates_without_retry(self):
        for reason in ('cancelled', 'authentication-or-challenge'):
            web, query = roster(expanded=False)
            web.expansion = lambda _: setattr(web, 'stop', reason)
            with self.assertRaisesRegex(Stop, reason):
                search(web, query)
            self.assertEqual(web.actions, ['Show all'])


if __name__ == '__main__':
    unittest.main()
