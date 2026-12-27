"""Operator acceptance on an isolated managed installation, never a live account."""
from __future__ import annotations

import datetime as dt
import json
import shutil
import sys
import time
import unittest

import test_install
from test_dates import age_window, payload, request
from test_quotes import fare
from test_transfer import sample


@unittest.skipUnless(sys.platform == 'darwin' and sys.version_info >= (3,12), 'Mac pilot requires CPython 3.12+')
class Foundation(unittest.TestCase):
    setUp = test_install.Install.setUp
    cmd = test_install.Install.cmd
    origin = test_install.Install.origin
    publish = test_install.Install.publish
    bootstrap = test_install.Install.bootstrap

    def local(self, operation, data, *, run='family', code=0, request_id=None):
        self.sequence += 1
        envelope = dict(schema='flights/v1', operation=operation, run_id=run, revision=1,
                        request_id=request_id or f'op-{self.sequence}', payload=data)
        raw = self.cmd(self.bin, 'local', stdin=json.dumps(envelope), code=code)
        result = json.loads(raw)
        if code:
            self.assertEqual(result['status'], 'blocked')
            return result
        self.assertEqual(result['authority'], 'local-only')
        self.assertEqual(result['status'], 'ok', result.get('reason'))
        return result['result']

    def test_installed_fixed_and_family_journeys(self):
        self.sequence = 0
        self.origin()
        self.bootstrap()
        # A fixed-date solo request must not acquire the vacation window.
        fixed = payload(request=request(travel_mode='work', date_mode='exact'))
        dates = self.local('dates', fixed, run='solo')
        self.assertEqual([(s['outbound_anchor'],s['return_anchor']) for s in dates['seeds']],
                         [('2027-04-10','2027-04-17')])
        connection = sample()
        self.assertEqual(self.local('transfer', connection, run='solo')['decision'], 'compliant')
        connection['evidence']['mandatory_reclaim']['value'] = True
        denied = self.local('transfer', connection, run='solo')
        self.assertEqual(denied['decision'], 'rejected')
        self.assertIn('mandatory_reclaim', {reason['code'] for reason in denied['reasons']})

        travelers = [dict(traveler_ref=f'p{i}', age_outbound=age, age_return=age,
                          individually_ticketed=True) for i,age in enumerate((39,38,8,5),1)]
        relationships = [dict(adult='p1',child='p3',relationship='adjacent'),
                         dict(adult='p2',child='p4',relationship='adjacent')]
        family = payload(request=request(party=travelers, seating_relationships=relationships),
                         age_boundaries=[age_window(p['traveler_ref'],p['age_outbound']) for p in travelers])
        calendar = self.local('dates', family)
        expected = [(dt.date(2027,4,10)+dt.timedelta(days=n),dt.date(2027,4,17)+dt.timedelta(days=n))
                    for n in range(-10,11)]
        pairs = [[str(a),str(b)] for a,b in expected]
        self.assertEqual([[r['outbound_date'],r['return_date']] for r in calendar['candidates']], pairs)
        snapshot = calendar['resolved_intent']
        quote = fare(int(time.time()))
        first_leg = quote['directions']['outbound'][0]
        first_leg['date'] = '2027-04-10'
        quote['directions']['return'] = [dict(first_leg,id='back',date='2027-04-17',flight='XX110')]
        quote['tickets'][0]['segments'].append('back')
        price = self.local('quote',quote)
        self.assertEqual(price['total_minor'],917000)
        self.assertFalse(price['review_verified'])
        tasks = [dict(source='manual',market='US',date_pair=pair,journey_shape='round_trip',
                      party=quote['party'],cabin='business',query_variant='sample') for pair in pairs]
        plan = dict(request={'origin':'AAA','destination':'BBB'},policy_revision=snapshot['policy']['revision'],
                    resolved_intent=snapshot, tasks=tasks)
        created = self.local('plan', plan)
        self.assertEqual(len(set(created['task_ids'])),21)
        # The reader terminates without submitting its leased observation. A new
        # invocation retrieves the remaining independent work, then reclaims it.
        abandoned = self.local('next',{'lease_seconds':1})['tasks'][0]
        batches = self.local('next',{'limit':20,'lease_seconds':300})['tasks']
        # Wait only for the lease deadline issued by the installed engine.
        remaining = abandoned['lease_expires_at'] - time.time()
        if remaining > 0:
            time.sleep(remaining)
        batches.extend(self.local('next',{'limit':20,'lease_seconds':300})['tasks'])
        self.assertCountEqual([t['task_id'] for t in batches],created['task_ids'])
        self.assertCountEqual([t['identity']['date_pair'] for t in batches],pairs)
        recovered = next(t for t in batches if t['task_id']==abandoned['task_id'])
        self.assertNotEqual(recovered['lease_id'],abandoned['lease_id'])
        # Only one seed receives a supplied quote, specific to its actual dates.
        first_leg['date'], quote['directions']['return'][0]['date'] = recovered['identity']['date_pair']
        price = self.local('quote',quote)
        self.assertEqual(price['total_minor'],917000)
        def observation(t):
            return dict(task_id=t['task_id'],lease_id=t['lease_id'],observation_revision=1,
                        observation=dict(outcome='ok',offers=[dict(offer_key='airfare',seller='Sample',
                                         currency='USD',total_minor=price['total_minor'])]))
        self.local('observe', observation(abandoned), code=2)
        first = self.local('observe', observation(recovered), request_id='completed')
        self.assertEqual(first,self.local('observe',observation(recovered),request_id='completed'))
        compared = self.local('compare',{})
        self.assertEqual(compared['coverage']['completed'],1)
        self.assertEqual(compared['coverage']['unresolved'],20)
        self.assertEqual([row['total_minor'] for row in compared['rows']],[917000])
        self.assertEqual(self.local('compare',{}),compared)
        for operation in ('read','bash','eval','browser','prepare','purchase','approve'):
            self.local(operation,{'approved':True},code=2)
        self.assertFalse(json.loads(self.cmd(self.bin,'capabilities','--json'))['enabled'])

    @unittest.skipUnless(shutil.which('omp'), 'OMP required for discovery')
    def test_one_discovered_skill_and_revision_bound_guide_path(self):
        self.sequence = 0
        self.origin()
        self.bootstrap()
        rendered = self.cmd('omp','render-system','--no-project','--no-rules','-p')
        self.assertEqual(1,sum(line.startswith('- flights:') for line in rendered.splitlines()))
        trace = []
        def read_guide(path, parent=None):
            data = {'path':path}
            if parent:
                data['from'] = parent
            result = self.local('guide',data)
            trace.append(result['path'])
            return result['text']
        root = read_guide('SKILL.md')
        self.assertIn('search/fares/GUIDE.md',root)
        read_guide('search/fares/GUIDE.md','SKILL.md')
        read_guide('search/GUIDE.md','search/fares/GUIDE.md')
        self.assertEqual(trace,['SKILL.md','search/fares/GUIDE.md','search/GUIDE.md'])
        self.local('guide', {'path':'access/setup/GUIDE.md','from':trace[1]},code=2)
        self.assertEqual(self.local('quote',fare(int(time.time())))['total_minor'],917000)
        self.assertFalse((self.home/'Library/Application Support/flights').exists())
