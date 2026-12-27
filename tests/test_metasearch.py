import unittest

from flights.metasearch import search
from flights.public_web import Stop


QUERY = {
    'site': 'flightroutes', 'origin': 'AAA', 'destination': 'BBB',
    'outbound': '2030-01-06', 'return_date': '2030-01-27',
    'cabin': 'business', 'adults': 1, 'children': [], 'market': 'US',
    'locale': 'en-US',
}

ROUTES = '''Flights from Alpha to Beta – Airlines & connecting routes
AAA to BBB – All flight route options from Alpha to Beta.
1 stop route options with the same airline:
Via Munich MUC
1 stop with Lufthansa. 1 flight per day.
SHOW SCHEDULE
Via Paris CDG
With Air France & Croatia Airlines 1 flight per day.
SHOW SCHEDULE
Via London LHR
1 stop with Untrusted Carrier. 1 flight per day.
SHOW SCHEDULE
Via Unknown
Schedule unavailable.
SHOW SCHEDULE
Find the best prices on hotels
'''


class Locator:
    def __init__(self, text, value=None):
        self.text = text
        self.value = value
        self.first = self

    def inner_text(self, timeout):
        return self.text

    def count(self):
        return int(self.value is not None)

    def get_attribute(self, name):
        return self.value

    def input_value(self):
        return self.value

    def is_visible(self):
        return self.value is not None


class Page:
    def __init__(self, text):
        self.text = text

    def locator(self, selector):
        if selector == 'body':
            return Locator(self.text)
        values = {
            'input[aria-label^="Where from?"]': 'Where from? Alpha AAA',
            'input[aria-label^="Where to?"]': 'Where to? Beta BBB',
            'input[aria-label="Departure"]': 'Sun, Jan 6',
            'input[aria-label="Return"]': 'Sun, Jan 27',
        }
        return Locator('', values.get(selector))

    def get_by_role(self, role, name, exact):
        return Locator('', 'passenger')


class Web:
    def __init__(self, text):
        self.page = Page(text)
        self.opened = []

    def open(self, url):
        self.opened.append(url)
        return self.page

    def check(self):
        return self.page


class DiscoveryTest(unittest.TestCase):
    def test_undated_leads_never_become_fares(self):
        result = search(Web(ROUTES), QUERY)
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['reason'], 'undated-route-leads')
        self.assertEqual(result['results'][0]['connection'], 'MUC')
        self.assertEqual(result['results'][0]['airlines'], ['Lufthansa'])
        self.assertEqual(result['results'][1]['airlines'], ['Air France', 'Croatia Airlines'])
        self.assertEqual(result['results'][2]['airlines_status'], 'unresolved')
        self.assertEqual(result['results'][2]['airlines'], [])
        self.assertIsNone(result['results'][3]['connection'])
        self.assertEqual(result['results'][3]['connection_status'], 'unresolved')
        for lead in result['results']:
            self.assertEqual(lead['scope'], 'undated')
            self.assertNotIn('price', lead)
            self.assertNotIn('outbound', lead)
            self.assertNotIn('party', lead)

    def test_undated_discovery_does_not_assume_a_specific_party(self):
        result = search(Web(ROUTES), dict(QUERY, adults=2, children=[4], cabin='first'))
        self.assertEqual(result['results'][0]['scope'], 'undated')
        self.assertNotIn('party', result['results'][0])

    def test_duration_table_adds_only_unrepresented_hubs_without_promising_service(self):
        table = ('Via\tTotal flight time\tLayover time\tDistance\n'
                 'MUC Munich\t10h 20m\t2h 20m\t5000 miles\n'
                 'DDD Delta City\t11h 10m\t35m\t5500 miles\n'
                 'DDD Delta City\t14h 10m\t45m\t5500 miles\n')
        result = search(Web(ROUTES+table), QUERY)
        self.assertEqual([r['connection'] for r in result['results']], ['MUC','CDG','LHR',None,'DDD'])
        lead = result['results'][-1]
        self.assertEqual((lead['scope'],lead['airlines_status']), ('undated','unresolved'))
        self.assertNotIn('35m',str(lead))

    def test_wrong_route_postcondition_stops(self):
        with self.assertRaises(Stop):
            search(Web(ROUTES.replace('AAA to BBB –', 'AAA to CCC –')), QUERY)

    def test_unsupported_page_stops(self):
        with self.assertRaises(Stop):
            search(Web('A changed page'), QUERY)

    def test_unapproved_scope_does_not_open_browser(self):
        web = Web(ROUTES)
        with self.assertRaises(Stop):
            search(web, dict(QUERY, outbound='not-a-date'))
        self.assertEqual(web.opened, [])

    def test_google_error_is_not_no_match(self):
        result = search(Web('Round trip\nBusiness\nEnglish (United States)\nCurrencyUSD\n'
                            'No results returned.\nOops, something went wrong.'),
                        dict(QUERY, site='google-flights'))
        self.assertEqual(result, {'state': 'partial', 'reason': 'search-error', 'results': []})

    def test_google_error_with_wrong_route_stops(self):
        web = Web('Round trip\nBusiness\nEnglish (United States)\nCurrencyUSD\n'
                  'Oops, something went wrong.')
        with self.assertRaises(Stop):
            search(web, dict(QUERY, site='google-flights', destination='CCC'))

    def test_unknown_google_template_stops(self):
        with self.assertRaises(Stop):
            search(Web('Search results'), dict(QUERY, site='google-flights'))


if __name__ == '__main__':
    unittest.main()
