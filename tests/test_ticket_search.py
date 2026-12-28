import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import condor_ticket, engine, network, partitions, public_search, ticket_search
from flights.public_web import Stop
from flights.storage import Storage
from test_routes import leg
from test_storage import IsolatedProtection


SUMMARY = '''Trip summary
Alpha (AAA) to Beta (BBB)
One way 2 passengers May 1, 2028
Outbound flight
Selected compartment:
Business Class Classic
Departure on Mon, May 1 at 10:00 am from Alpha AAA
Arrival on Mon, May 1 at 12:00 pm at Beta BBB
Flight time 2h 0min Nonstop
Flight carrier & flight number
Condor DE10
View journey details
Price overview
Payment details
Base flight price
USD 1,000.00
,
Extras
USD 0.00
,
Flight taxes and fees
USD 201.01
,
Other fees
USD 1.50
,
Total price
USD 1,202.51
,
Including all taxes and fees
Go to next step'''


def req(operation, **payload):
    return dict(schema='flights/v1',operation=operation,run_id='case',revision=2,request_id='inquiry',payload=payload)


class TicketRead(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.enterContext(Storage(root=base/'private', protection=IsolatedProtection()))
        self.paths = {'data': str(base/'browser')}
        day = '2028-05-01'
        pair = dict(origin='AAA',destination='BBB',outbound=day,return_date=None)
        segment = leg('1','AAA','BBB',day+'T10:00+01:00',day+'T12:00+01:00',operating='DE10',marketed=['DE10'])
        net = network.run(self.store,req('network',action='open',trip=pair,segments=[segment]))
        path, = network.run(self.store,req('network',action='page',section='paths',network_id=net['network_id']))['rows']
        party = [dict(traveler_ref='adult',kind='adult',ages={day:None}),
                 dict(traveler_ref='child',kind='child',ages={day:5})]
        plan = partitions.run(self.store,req('partitions',action='plan',network_id=net['network_id'],party=party,
                                             paths={'outbound':path['id']},nights={'outbound':[]},include_reserve=False))
        row, = partitions.run(self.store,req('partitions',action='page',plan_id=plan['plan_id']))['rows']
        self.request = req('qualify-ticket',plan_id=plan['plan_id'],design_id=row['id'],ticket_id=row['tickets'][0]['id'],
                           site='condor',brand='Classic',origin_city='alpha',destination_city='beta')
        self.query = ticket_search._query(self.store,self.request)

    def test_trip_summary_matches_whole_party_and_balances(self):
        result = condor_ticket.summary(SUMMARY,self.query)
        self.assertEqual((result['party_size'], result['amounts_minor']['total']), (2,120251))
        self.assertEqual(result['legs'][0]['departure'],'2028-05-01T10:00')
        with self.assertRaisesRegex(Stop,'seller-technical-error'):
            condor_ticket.summary('A technical problem has occurred\n'+SUMMARY,self.query)
        for text in [SUMMARY.replace('Nonstop','1 stop'),
                     SUMMARY.replace('2 passengers','1 passenger'), SUMMARY.replace('DE10','DE12'),
                     SUMMARY.replace('10:00 am','10:15 am'), SUMMARY.replace('1,202.51','1,202.50'),
                     SUMMARY.replace('Including all taxes and fees',''), SUMMARY.replace('Business','Economy'),
                     SUMMARY.replace('1,000.00','1,000.00\nBase flight price\nUSD 1,000.00')]:
            with self.assertRaises(Stop):
                condor_ticket.summary(text,self.query)

    def test_both_flights_must_be_the_selected_business_fare(self):
        arrival = dict(self.query['legs'][0], origin='BBB',destination='AAA',flight='DE11',date='2028-05-03',
                       departure='2028-05-03T10:00+01:00',arrival='2028-05-03T12:00+01:00')
        query = dict(self.query,return_date='2028-05-03',shape='return',legs=self.query['legs']+[arrival])
        back = '''Return flight
Selected compartment:
Business Class Classic
Departure on Wed, May 3 at 10:00 am from Beta BBB
Arrival on Wed, May 3 at 12:00 pm at Alpha AAA
Flight time 2h 0min Nonstop
Flight carrier & flight number
Condor DE11
View journey details
'''
        text = SUMMARY.replace('One way','Round trip').replace('2028\nOutbound','2028 to May 3, 2028\nOutbound')
        full = text.replace('Price overview',back+'Price overview')
        self.assertEqual([leg['flight'] for leg in condor_ticket.summary(full, query)['legs']],['DE10','DE11'])
        for changed in (text,full.replace('DE11','DE12'),full.replace('Classic\nDeparture on Wed','Flex\nDeparture on Wed')):
            with self.assertRaises(Stop):
                condor_ticket.summary(changed,query)

    def test_qualified_ticket_replays_without_permission_or_another_read(self):
        with patch.object(public_search,'_enrolled',return_value=self.paths), \
                patch.object(public_search.private,'dialog',return_value={}) as consent, \
                patch.object(public_search,'_launch') as launch:
            for change in (dict(ticket_id='other'),dict(origin_city='a/../b'),dict(adults=1),dict(approved=True)):
                with self.assertRaises(Stop):
                    ticket_search.run(self.store,dict(self.request,payload={**self.request['payload'],**change}),lambda:True)
            consent.assert_not_called()
            launch.assert_not_called()
            launch.return_value = dict(state='observed',reason='ticket-price-before-extras',
                                       results=[condor_ticket.summary(SUMMARY,self.query)])
            result = ticket_search.run(self.store,self.request,lambda:True)
            self.assertEqual(result['query']['children'],[5])
            self.assertEqual(result['results'][0]['amounts_minor']['total'],120251)
            self.assertIn('DE10',consent.call_args.args[1])
            self.assertTrue(ticket_search.run(self.store,self.request,lambda:True)['historical'])
            launch.assert_called_once()
            consent.assert_called_once()
            with self.assertRaisesRegex(Stop,'request-id-conflict'):
                ticket_search.run(self.store,dict(self.request,operation='ticket-search'),lambda:True)
            self.assertNotEqual(ticket_search.scope('condor','return').key,ticket_search.scope('condor','one_way').key)
            matrix = ticket_search.capabilities.Matrix(self.paths['data'])
            family = ticket_search.scope('condor','one_way','family')
            self.assertTrue(matrix.report(family)['actions']['read']['supported'])
            for party in ('solo','group'):
                self.assertFalse(matrix.report(ticket_search.scope('condor','one_way',party))['actions']['read']['supported'])
            launch.side_effect = Stop('browser-failed')
            failed = dict(self.request,request_id='new-read',operation='ticket-search')
            self.assertEqual(ticket_search.run(self.store,failed,lambda:True)['reason'],'browser-failed')
            self.assertTrue(matrix.report(family)['actions']['read']['supported'])

    def test_qualified_traveler_review_is_local_only_and_rejects_identity_inputs(self):
        with patch.object(public_search.manager,'mutation_lock'),patch.object(public_search,'_launch') as launch:
            call = req('travelers',dates=['2028-05-01'],children=0)
            response = public_search.respond(json.dumps(call).encode(),lambda:True,None)
            self.assertEqual((response['authority'],response['status']),('local-only','ok'))
            self.assertEqual(public_search.respond(json.dumps(call).encode(),lambda:False,None)['status'],'blocked')
            call['payload']['birth'] = 'private-value'
            blocked = public_search.respond(json.dumps(call).encode(),lambda:True,None)
            self.assertEqual(blocked['status'],'blocked')
            self.assertNotIn('private-value',json.dumps(blocked))
            launch.assert_not_called()
            with self.assertRaises(engine.Invalid):
                engine.execute(call)

    def test_unpriced_design_cannot_be_presented_as_payable(self):
        data = self.request['payload']
        with patch.object(engine,'Storage',return_value=self.store):
            result = engine.execute(req('ticket-prices', plan_id=data['plan_id'], design_id=data['design_id'],
                                        market='US', tickets=[]))
        self.assertIsNone(result['total_minor'])
        self.assertIn('missing_ticket_offer', result['reasons'])
