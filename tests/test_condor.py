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
    def test_cabin_downgrade_party_and_reserve_stop(self):
        result = condor.parse(CARD, QUERY)
        self.assertEqual(result['state'], 'partial')
        card, = result['results']
        self.assertEqual(card['price_minor'], 123409)
        self.assertEqual(card['price_basis'], 'per-adult')
        self.assertEqual(card['flights'], ['XX11', 'YY234', 'ZZ54'])
        self.assertEqual(card['arrival'], '2028-05-02T16:11')
        self.assertEqual(card['exclusions'], ['cabin-mismatch'])
        longer = CARD.replace('2 stops','3 stops').replace('Other ZZ54','Other ZZ54\nFourth AB45')
        self.assertIn('extra-connection', condor.parse(longer,QUERY)['results'][0]['exclusions'])
        for key in ('party_total', 'segment_cabins', 'return_flight'):
            self.assertIsNone(card[key])

    def test_expanded_details_match_every_leg_or_stop(self):
        card = condor.parse(CARD, QUERY)['results'][0]
        details = '''Journey details
Departure on Mon, May 1 at 10:25 pm from Alpha AAA
Arrival on Tue, May 2 at 12:35 am at Mid CCC
Flight time 2h 10min
Flight carrier & flight number
Company XX11
Transfer in Mid, 1h 40min
Departure on Tue, May 2 at 02:15 am from Mid CCC
Arrival on Tue, May 2 at 11:00 am at Hub DDD
Flight time 8h 45min
Flight carrier & flight number
Partner YY234
, Aircraft
Airbus A330-900NEO
Transfer in Hub, 2h 10min
Departure on Tue, May 2 at 01:10 pm from Hub DDD
Arrival on Tue, May 2 at 04:11 pm at Beta BBB
Flight time 3h 01min
Flight carrier & flight number
Other ZZ54
Select flight'''
        legs = condor._journey(details, card)
        self.assertEqual([s['onward_minutes'] for s in legs], [100,130,None])
        self.assertEqual([s['equipment'] for s in legs], [None,'Airbus A330-900NEO',None])
        self.assertTrue(all(s['cabin'] is None and s['terminal'] is None for s in legs))
        for before, after in [('YY234','YY246'), ('from Mid CCC','from Mid EEE'),
                              ('04:11 pm','04:12 pm'),('May 2 at','May 3 at')]:
            with self.assertRaises(Stop):
                condor._journey(details.replace(before, after), card)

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
