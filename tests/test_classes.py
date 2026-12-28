from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import board_view, classes, engine, network, partitions, ranking, snapshots
from flights.storage import Storage
from test_class_evidence import verified_case, NOW
from test_storage import IsolatedProtection
from test_ticket_prices import offer


def options(call, now):
    """Drive normal network and ticket selection, binding evidence to returned IDs."""
    directions, party, old, _, intent, evidence, _ = verified_case()
    leg, = directions['outbound']
    trip = dict(origin=leg['origin'],destination=leg['destination'],outbound=leg['date'],return_date=None)
    handle = call('network',dict(action='open',trip=trip,segments=[leg]))['network_id']
    path, = call('network',dict(action='page',section='paths',network_id=handle))['rows']
    plan = call('partitions',dict(action='plan',network_id=handle,paths={'outbound':path['id']},party=party,
                                include_reserve=False,nights={'outbound':[]}))['plan_id']
    design, = call('partitions',dict(action='page',plan_id=plan))['rows']
    ticket, = design['tickets']
    ref, = ticket['segments']
    def bind(value):
        if isinstance(value,dict):
            return {bind(k):bind(v) for k,v in value.items()}
        if isinstance(value,list):
            return [bind(v) for v in value]
        if isinstance(value,str):
            return {old['tickets'][0]['id']:ticket['id'],leg['id']:ref}.get(value,value)
        if type(value) is int and abs(value-NOW) < 100000:
            return value-NOW+now
        return value
    seller = offer(bind(directions),party,ticket,100000)
    seller.update(seller='YY',observed_at=now,valid_until=now+3000)
    return handle,dict(action='stage',collection='family',intent=intent,plan_id=plan,design_id=design['id'],
                       basis='cash',price=dict(market='US',tickets=[seller]),evidence=bind(evidence))


class FamilyComparison(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()/'store'
        self.now = NOW
        self.open = lambda:Storage(root=base,protection=IsolatedProtection(),clock=lambda:self.now)
        for module in (network,partitions,classes,ranking):
            self.enterContext(patch.object(module,'Storage',self.open))
        self.enterContext(patch('flights.ranking.time.time', side_effect=lambda:self.now))
        self.counter = 0
        self.handle, self.data = options(self.call,self.now)

    def call(self,operation,data,key=None):
        self.counter += 1
        return engine.execute(dict(schema='flights/v1',operation=operation,request_id=key or str(self.counter),
                                   run_id='family-run',revision=1,payload=data))

    def publish(self):
        return self.call('classes',dict(action='publish',collection='family'))

    def test_scoped_design_prices_and_verified_family_access_reach_both_views(self):
        selected = self.call('classes',self.data,'stage')
        self.assertEqual(selected['state'],'eligible')
        self.assertTrue(self.call('classes',self.data,'stage')['historical'])
        competitor = deepcopy(self.data)
        competitor['price']['tickets'][0].update(path='unconfirmed',base_minor=50000,displayed_minor=50000)
        competitor['evidence']['seats'] = []
        self.assertEqual(self.call('classes',competitor)['state'],'conditional')
        result = self.publish()
        first, other = result['rows']
        self.assertEqual(first['id'],selected['offer_id'])
        self.assertEqual(first['adult_access'],'verified')
        self.assertIn('family_comfort',first['labels']['current'])
        self.assertFalse(other['labels']['current'])
        self.assertEqual(first['cash_totals'][0]['total'],100000)
        with self.open() as store:
            snap = snapshots.load(store,'family-run',1,result['snapshot_id'],self.now)
        html = board_view.render(snap)
        self.assertIn(first['id'],html)
        self.assertNotIn('child1',html)
        selection = dict(snapshot_id=result['snapshot_id'],offer_id=first['id'],offer_revision=first['revision'])
        self.assertEqual(self.call('choose',selection)['authority'],'none')
        self.now += 901
        aged = self.publish()
        self.assertEqual(aged['rows'][0]['id'],selected['offer_id'])
        self.assertIn('family_comfort',aged['rows'][0]['labels']['as_observed'])
        selection['snapshot_id'] = aged['snapshot_id']
        self.call('network',dict(action='extend',network_id=self.handle,zones={'BOS':'America/New_York'}))
        with self.assertRaises(engine.Invalid):
            self.call('choose',selection)
        with self.assertRaises(engine.Invalid):
            self.publish()

    def test_missing_ticket_never_prices_or_promotes_partial_party(self):
        self.data['price']['tickets'] = []
        self.data['evidence']['seats'] = []
        self.call('classes',self.data)
        result = self.publish()
        self.assertFalse(result['ordering']['current']['picks'])
        self.assertIsNone(result['rows'][0]['total_minor'])
        self.assertIn('missing_ticket_offer',result['rows'][0]['reasons'])

    def test_changed_price_needs_higher_revision_and_old_snapshot_cannot_win(self):
        self.call('classes',self.data)
        original = self.publish()
        self.data['price']['tickets'][0].update(base_minor=110000,displayed_minor=110000)
        with self.assertRaises(engine.Invalid):
            self.call('classes',self.data)
        self.data['evidence']['revision'] = 2
        self.call('classes',self.data)
        with self.assertRaises(engine.Invalid):
            self.call('results',dict(snapshot_id=original['snapshot_id']))
        self.assertEqual(self.publish()['rows'][0]['total_minor'],110000)
        self.now += 901
        result = self.publish()
        self.assertFalse(result['ordering']['current']['picks'])
        self.assertTrue(result['ordering']['as_observed']['picks'])
