import unittest

from flights import condor, public_search
from flights.public_web import Stop


QUERY = dict(site='condor', market='US', locale='en-US', cabin='business', adults=2, children=[5, 10],
             origin='AAA', destination='BBB', origin_city='alpha', destination_city='beta',
             outbound='2028-05-01', return_date='2028-05-14')
CARD = '''USD 0.00
Select outbound flight
Alpha (AAA) to Beta (BBB) roundtrip from
Round trip 4 passengers May 1, 2028 to May 14, 2028
Departure on Mon, May 1 at 10:25 pm from Alpha AAA
Arrival on Tue, May 2 at 04:11 pm at Beta BBB
Flight time 15h 46min 2 stops
Flight carrier & flight number
Company XX11
Partner YY234
Other ZZ54
View journey details
Cheapest price
4 seats left at this price
Economy Class Classic
Price per adult
USD 1,234.09
Select flight
'''


class Seller(unittest.TestCase):
    def test_cabin_downgrade_party_and_extra_stop(self):
        result = condor.parse(CARD, QUERY)
        self.assertEqual(result['state'], 'partial')
        card, = result['results']
        self.assertEqual(card['price_minor'], 123409)
        self.assertEqual(card['price_basis'], 'per-adult')
        self.assertEqual(card['flights'], ['XX11', 'YY234', 'ZZ54'])
        self.assertEqual(card['arrival'], '2028-05-02T16:11')
        self.assertEqual(card['exclusions'], ['extra-connection', 'cabin-mismatch'])
        for key in ('party_total', 'segment_cabins', 'return_flight'):
            self.assertIsNone(card[key])

    def test_no_quote_on_wrong_scope_partial_or_new_format(self):
        for before, after in [('4 passengers', '1 passenger'), ('May 14, 2028', 'May 15, 2028'),
                              ('Beta BBB', 'Beta CCC'), ('2 stops', '1 stop'), ('USD 1,234.09', 'USD 123.4'),
                              ('YY234', 'link'), ('May 1 at', 'May 3 at'), ('Price per adult', 'Price per group')]:
            with self.subTest(before=before), self.assertRaises(Stop):
                condor.parse(CARD.replace(before, after), QUERY)
        for page in ('Security check', 'No matching results', 'USD 0.00', 'Searching for flights...'):
            with self.assertRaises(Stop):
                condor.parse(page, QUERY)
        with self.assertRaises(Stop):
            public_search.validate(dict(QUERY, origin_city='alpha/../login'))
