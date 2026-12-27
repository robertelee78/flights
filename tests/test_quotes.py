from copy import deepcopy
import json
from pathlib import Path
import subprocess
import time
import unittest

from flights.quotes import QuoteError, evaluate


CLI = Path(__file__).resolve().parents[1] / 'bin/flights'


def fare(now):
    party = ['p1','p2','p3','p4']
    segments = [dict(id='seg', flight='XX100', date='2028-02-11', cabin='business', brand='flex')]
    bag = dict(id='bag1', kind='bag', currency='USD', amount_minor=4500, quantity=1,
               applies_to=['p1'], included=True, locator='line1')
    seats = dict(id='seats', kind='seat', currency='USD', amount_minor=8500, quantity=2,
                 applies_to=['p1','p2','seg'], included=False, locator='line2')
    ticket = dict(id='t1', segments=['seg'], seller='XX', kind='airline', confidence='confirmed',
                  party=party, available=4, currency='USD', observed_at=now, taxes_included=True,
                  base_minor=900000, displayed_minor=917000, required=['bag1','seats'],
                  fees=[bag,seats,dict(seats)], locator='obs1', path='route1',
                  terms=dict(change='permitted',refund='full',bags='one',seats='paid',boarding='priority',restrictions='none'))
    return dict(market='US',party=party,directions={'outbound':segments},tickets=[ticket])


class QuoteTests(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.value = fare(self.now)
        self.ticket = self.value['tickets'][0]

    def cli(self, expected=0):
        request = dict(schema='flights/v1',operation='quote',run_id='local',request_id='test',revision=1,payload=self.value)
        p = subprocess.run([CLI,'local'], input=json.dumps(request), text=True,capture_output=True)
        self.assertEqual(p.returncode,expected,p.stdout+p.stderr)
        return json.loads(p.stdout)

    def test_party_and_duplicate_inclusions(self):
        result = self.cli()['result']
        self.assertEqual(result['total_minor'],917000)
        self.assertEqual([v['subtotal_minor'] for v in result['tickets'][0]['lines']],[0,17000])
        self.assertFalse(result['review_verified'])
        self.ticket['fees'][-1]['amount_minor']=7000
        self.assertIn('conflicting_charge', self.cli()['result']['reasons'])

    def test_two_clocks_and_shorter_seller_expiry(self):
        for age,state in [(899,'current'),(900,'as_observed'),(86399,'as_observed'),(86400,'stale')]:
            self.assertEqual(evaluate(self.value,now=self.now+age)['state'],state)
        self.ticket['valid_until']=self.now+4
        self.assertEqual(evaluate(self.value,now=self.now+4)['state'],'stale')
        self.ticket['invalidated']=True
        self.assertIsNone(self.cli()['result']['total_minor'])

    def test_unpriced_components_and_wrong_inventory(self):
        for changes,why in [({'available':1},'insufficient_party_inventory'),({'kind':'agency'},'not_confirmed_airline_evidence'),
                            ({'taxes_included':False},'tax_or_mandatory_charge_missing'),({'required':['missing']},'missing_supplement'),
                            ({'displayed_minor':1},'seller_total_changed'),({'path':None},'no_exact_booking_path'),
                            ({'requires_login':True},'requires_login')]:
            with self.subTest(changes=changes):
                value=deepcopy(self.value)
                value['tickets'][0].update(changes)
                result=evaluate(value)
                self.assertIsNone(result['total_minor'])
                self.assertIn(why,result['reasons'])
        self.ticket['fees'][1:] = [dict(self.ticket['fees'][1],amount_minor=None)]
        self.assertIn('unknown_supplement',self.cli()['result']['reasons'])

    def test_separate_directions_keep_their_conditions_and_currency(self):
        outbound=self.value['directions']['outbound'][0]
        self.value['directions']['return']=[dict(outbound,id='back',date='2028-02-14')]
        self.ticket['segments'].append('back')
        self.assertEqual(self.cli()['result']['total_minor'],917000)
        self.ticket['segments'].pop()
        inbound=dict(self.ticket,id='other',segments=['back'],base_minor=400000,fees=[],required=[],displayed_minor=400000,terms=dict(self.ticket['terms'],refund='none'))
        self.value['tickets'].append(inbound)
        result=self.cli()['result']
        self.assertEqual(result['total_minor'],1317000)
        self.assertEqual([p['terms']['refund'] for p in result['tickets']],['full','none'])
        inbound['currency']='EUR'
        self.assertIn('mixed_currencies',self.cli()['result']['reasons'])
        self.value['directions']['outbound'] += self.value['directions'].pop('return')
        self.assertEqual(self.cli(2)['status'],'blocked')

    def test_unchecked_terms_and_foreign_fees_are_not_zero(self):
        self.ticket['terms']['bags']='unknown'
        self.ticket['fees'][1]['currency']='EUR'
        result = self.cli()['result']
        self.assertIsNone(result['total_minor'])
        self.assertTrue({'currency_mismatch','incomplete_terms'} <= set(result['reasons']))

    def test_reject_malformed_amounts_and_sensitive_locators(self):
        for change in [{'base_minor':True},{'base_minor':10.2},{'base_minor':-1},{'locator':'https://example.invalid/token'}]:
            with self.subTest(change=change), self.assertRaises(QuoteError):
                evaluate(dict(self.value,tickets=[dict(self.ticket,**change)]))
