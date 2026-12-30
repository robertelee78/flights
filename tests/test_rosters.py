import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import capabilities, engine, public_search, rosters
from flights.public_web import Stop
from flights.storage import Storage
from test_storage import IsolatedProtection


def request(**changes):
    data = dict(max_reads=3,max_seconds=120,max_actions=10,reads=[
        dict(site='flightconnections',kind='departures',airport='AAA',city='alpha'),
        dict(site='flightconnections',kind='arrivals',airport='BBB',city='beta'),
        dict(site='flyteam',kind='schedule',origin='AAA',destination='BBB',date='2030-05-10')])
    return dict(schema='flights/v1',operation='qualify-rosters',request_id='first',run_id='trip',revision=1,
                payload={**data,**changes})


def read(query, paths, generation, *, trial=False):
    return dict(state='observed',reason='roster',exhausted=True,advertised=41,actions=2,
                results=[dict(kind='edge',origin='AAA',destination=f'B{chr(65+n//26)}{chr(65+n%26)}',
                              carriers=[],carriers_complete=False) for n in range(41)])


class RosterTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        base = Path(tmp).resolve()
        self.store = self.enterContext(Storage(root=base/'protected',protection=IsolatedProtection()))
        self.paths = {'data':str(base/'browser')}
        self.matrix = capabilities.Matrix(self.paths['data'])
        self.launch = self.enterContext(patch.object(public_search,'_launch',side_effect=read))
        self.confirm = self.enterContext(patch.object(public_search.private,'dialog',return_value={}))

    def run_batch(self, data):
        return rosters.run(self.store,data,self.paths,lambda:True)

    def test_no_fare_authority_or_arbitrary_location(self):
        for change in [dict(site='condor'),dict(url='https://example.invalid'),dict(city='alpha/../path'),
                       dict(approved=True),dict(kind='fares'),dict(airport='Test'),dict(adults=1)]:
            req = request()
            req['payload']['reads'][0].update(change)
            with self.assertRaises(Stop):
                self.run_batch(req)
        for change in [dict(max_seconds=181),dict(max_actions=81),dict(max_reads=False),dict(reads=[])]:
            with self.assertRaises(Stop):
                self.run_batch(request(**change))
        with self.assertRaisesRegex(Stop,'qualification-required'):
            self.run_batch(dict(request(),operation='rosters'))
        self.confirm.assert_not_called()
        self.launch.assert_not_called()
        with self.assertRaises(engine.Invalid):
            engine.execute(request())

    def test_budget_receipt_and_exact_replay_no_new_reads(self):
        data = request(max_reads=1)
        result = self.run_batch(data)
        self.assertEqual(result['pending'],[1,2])
        self.assertEqual(result['entries'][0]['missing_carriers'],41)
        self.assertEqual(result['gaps'],[0,1,2])
        self.assertIn('alpha',self.confirm.call_args.args[1])
        self.assertIn('2030-05-10',self.confirm.call_args.args[1])
        self.assertTrue(self.run_batch(data)['historical'])
        self.assertEqual(self.launch.call_count,1)
        self.assertEqual(self.confirm.call_count,1)
        with self.assertRaisesRegex(Stop,'request-id-conflict'):
            self.run_batch(request())
        handle=result['entries'][0]['observation_id']
        start=rosters._page(self.store,dict(data,payload=dict(observation_id=handle)))
        last=rosters._page(self.store,dict(data,payload=dict(observation_id=handle,offset=start['next_offset'])))
        self.assertEqual(len({r['destination'] for r in start['results']+last['results']}),41)
        self.assertIsNone(last['next_offset'])
        with self.assertRaises(Stop):
            rosters.observation(self.store,'other',1,handle)
        with self.assertRaises(Stop):
            rosters.observation(self.store,'trip',2,handle)
        self.assertFalse(self.matrix.report(rosters.scope('flightconnections','arrivals'))['actions']['read']['supported'])

    def test_carrier_summary_compares_airlines_not_edges(self):
        self.launch.side_effect = [dict(state='observed', reason='directed-operating-carriers', exhausted=True,
                                        advertised=3, actions=1, results=[dict(kind='edge',origin='AAA',destination='BBB',
                                        carriers=['AA','BB','CC'],carriers_complete=True)])]
        result = self.run_batch(request(reads=[dict(site='flightconnections',kind='carriers',origin='AAA',destination='BBB')]))
        self.assertEqual((result['entries'][0]['count'],result['entries'][0]['advertised']),(3,3))

    def test_revoked_grant_does_not_resume_even_after_reenable(self):
        def revoke(*args, **kwargs):
            self.matrix.set_enabled('flightconnections',False)
            self.matrix.set_enabled('flightconnections',True)
            return read(*args, **kwargs)
        self.launch.side_effect=revoke
        result=self.run_batch(request())
        self.assertEqual(result['pending'],[0,1,2])
        self.launch.assert_called_once()

    def test_price_free_checkpoint_survives_interruption_and_scope_change(self):
        self.launch.side_effect=[read(None,None,None), Stop('authentication-or-challenge')]
        result=self.run_batch(request())
        self.assertEqual(result['pending'],[2])
        self.assertEqual(result['entries'][1]['state'],'blocked')
        self.assertEqual(result['pricing'],'not-requested')
        self.assertNotIn('https:',json.dumps(result))
        self.assertEqual(self.launch.call_count,2)
        self.assertEqual(self.launch.call_args.args[1]['remaining_actions'],8)

    def test_scope_decline_and_deadline_stop_before_interaction(self):
        self.confirm.return_value=None
        with self.assertRaisesRegex(Stop,'cancelled'):
            self.run_batch(request())
        self.confirm.return_value={}
        with patch('flights.rosters.time.monotonic',side_effect=[100,110]):
            self.assertEqual(self.run_batch(request(max_seconds=10))['pending'],[0,1,2])
        self.launch.assert_not_called()

    def test_roster_guide_does_not_require_seller_leaf(self):
        leaf='search/rosters/GUIDE.md'
        self.assertIn(leaf,engine.guide({'path':'SKILL.md'})['text'])
        self.assertIn('../GUIDE.md',engine.guide({'path':leaf,'from':'SKILL.md'})['text'])
        self.assertEqual(engine.guide({'path':'search/GUIDE.md','from':leaf})['path'],'search/GUIDE.md')
        with self.assertRaises(engine.Invalid):
            engine.guide({'path':'search/public/GUIDE.md','from':leaf})
