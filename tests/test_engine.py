import json
import shutil
import sys
import unittest

import test_install


@unittest.skipUnless(sys.version_info >= (3,12), 'local engine requires 3.12')
class Engine(unittest.TestCase):
    cmd = test_install.Install.cmd
    origin = test_install.Install.origin
    publish = test_install.Install.publish
    bootstrap = test_install.Install.bootstrap

    def setUp(self):
        test_install.Install.setUp(self)
        self.origin()
        self.bootstrap('--presets', 'agents', '--no-guidance')

    def invoke(self, operation, request_id, payload, *, code=0, revision=1):
        message = {'schema':'flights/v1','operation':operation,'request_id':request_id,
                   'run_id':'research-1','revision':revision,'payload':payload}
        response = json.loads(self.cmd(self.bin,'local',stdin=json.dumps(message),code=code))
        if code:
            self.assertEqual(response['status'],'blocked')
            self.assertNotIn('result',response)
            return response
        self.assertEqual(response['authority'],'local-only')
        return response['result']

    @unittest.skipUnless(sys.platform=='darwin', 'encrypted macOS volume required')
    def test_intent_resolution_and_immutable_plan_binding(self):
        from test_intent import request
        brief = request()
        snapshot = self.invoke('intent','resolve',{'request':brief})
        self.assertEqual(snapshot['effective_policy']['outbound']['long_haul_preference'],'first')
        partial = self.invoke('intent','incomplete',{'request':{'origin':'AAA'}})
        self.assertEqual(partial['status'],'needs_input')
        task = dict(source='manual',market='US',date_pair=['2027-04-10','2027-04-20'],
                    journey_shape='round_trip',party=['traveler-a'],cabin='business',query_variant='base')
        plan = dict(request={'origin':'AAA','destination':'BBB'},policy_revision='builtin-v1',
                    tasks=[task],resolved_intent=snapshot)
        self.assertEqual(self.invoke('plan','saved',plan)['task_count'],1)
        task['party']=['other']
        self.invoke('plan','wrong',plan,code=2,revision=2)
        task['party']=['traveler-a']
        snapshot['effective_policy']['outbound']['self_transfer'] = True
        self.invoke('plan','forged',plan,code=2,revision=2)
        self.invoke('preferences','no',{'approved':True},code=2)

    @unittest.skipUnless(sys.platform=='darwin', 'encrypted macOS volume required')
    def test_unapproved_and_revoked_policy_cannot_start_new_plans(self):
        from test_intent import request, rule
        rules = [rule('ranking', 'fastest')]
        proposal = {'request':request(),'policy':{'revision':'preferences-declined','rules':rules}}
        unapproved = self.invoke('intent','proposed',proposal)
        self.assertEqual(unapproved['policy']['rules'][0]['source'],'supplied')
        def plan(snapshot):
            return dict(request={'origin':'AAA','destination':'BBB'},policy_revision=snapshot['policy']['revision'],
                        tasks=[],resolved_intent=snapshot)
        self.invoke('plan','declined',plan(unapproved),code=2)
        script = """import sys
sys.path.insert(0,sys.argv[1])
from flights import intent
intent.private.dialog = lambda *_: {}
raise SystemExit(intent.preferences(sys.argv[2:]))
"""
        def operator(verb, payload=None):
            return json.loads(self.cmd(sys.executable,'-IB','-c',script,self.managed,verb,stdin=json.dumps(payload)))
        operator('correct',{'rules':rules})
        snapshot = operator('apply',{'request':request()})
        started = self.invoke('plan','accepted',plan(snapshot))
        for verb in ('revoke','forget'):
            operator(verb)
            self.assertEqual(started,self.invoke('plan','accepted',plan(snapshot)))
            self.invoke('plan',verb,plan(snapshot),code=2,revision=2)

    @unittest.skipUnless(sys.platform=='darwin', 'encrypted macOS volume required')
    def test_mixed_plan_and_schedule_resume_in_intent_bound_ledger(self):
        from test_inventory import scope
        from test_intent import request
        data = scope()
        data['party'] = ['traveler-a']
        data['cabin_plans'] = [{'id':'preferred','outbound':'first_business','return':'business'}]
        graph = data['graph']
        snapshot = self.invoke('intent','intent',{'request':request(origin=graph['origin'], destination=graph['destination'],
            outbound_date=graph['outbound'],return_date=graph['return_date'])})
        inventory = self.invoke('inventory','search',data)
        tasks = [r['identity'] for r in inventory['resume']]
        self.assertEqual({t['cabin'] for t in tasks}, {'schedule','first_business'})
        plan = dict(request={k:graph[k] for k in ('origin','destination')}, tasks=tasks,
                    resolved_intent=snapshot, policy_revision=snapshot['policy']['revision'])
        created = self.invoke('plan','resume', plan)
        self.assertEqual(created['task_count'], inventory['coverage']['missing'])
        next(t for t in tasks if t['journey_shape']=='schedule')['cabin'] = 'business'
        self.invoke('plan','bad-resume',plan,code=2,revision=2)

    def test_guide_graph_and_no_authority(self):
        leaf = 'plan/research/GUIDE.md'
        self.assertEqual(self.invoke('guide','a',{'path':'SKILL.md'})['path'], 'SKILL.md')
        self.assertEqual(self.invoke('guide','b',{'path':leaf,'from':'SKILL.md'})['path'], leaf)
        self.assertEqual(self.invoke('guide','c',{'path':'plan/GUIDE.md','from':leaf})['path'], 'plan/GUIDE.md')
        for path in ('../../README.md','plan/research/GUIDE.md#absent','/etc/passwd','plan/research/../GUIDE.md'):
            self.invoke('guide','fail',{'path':path,'from':'SKILL.md'},code=2)
        self.invoke('guide','fail',{'path':'access/setup/GUIDE.md','from':leaf},code=2)
        for op in ('bash','read','eval','browser','purchase','login','prepare','authorize','profile'):
            self.invoke(op,'no',{'approved':True},code=2)
        self.invoke('plan','bad',{'request':{'birth':'synthetic'}},code=2)

    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('omp'), 'macOS with OMP required')
    def test_update_requalifies_only_enrolled_host(self):
        # Only substitute the human click; run actual enrollment, OMP, update and doctor.
        operator = """import sys
sys.path.insert(0,sys.argv[1])
from flights import lifecycle, manager
lifecycle._confirm = lambda title, detail: True
raise SystemExit(manager.main(['setup','host']))
"""
        self.cmd(sys.executable,'-IB','-c',operator,self.managed)
        old = json.loads(self.cmd(self.bin,'session','--qualify'))['identity']
        guide = self.remote/'skills/flights/plan/research/GUIDE.md'
        guide.write_text(guide.read_text() + '\nResearch prices are not tickets.\n')
        self.publish()
        self.cmd(self.bin,'update')
        current = json.loads(self.cmd(self.bin,'session','--qualify'))['identity']
        self.assertNotEqual(old['digest'], current['digest'])
        self.assertEqual(current['revision'], self.cmd('git','-C',self.remote,'rev-parse','HEAD').strip())
        status = json.loads(self.cmd(self.bin,'doctor','--json'))
        capabilities = {c['capability']: c['ok'] for c in status['checks']}
        self.assertTrue(capabilities['host'])
        self.assertFalse(capabilities['browser'])
        self.assertFalse(capabilities['scheduler'])

    @unittest.skipUnless(sys.platform=='darwin', 'encrypted macOS volume required')
    def test_real_process_resume_repeat_compare_and_select(self):
        task = dict(source='manual',market='US',date_pair=['2028-06-01'],journey_shape='oneway',party=['p1'],cabin='business')
        plan = dict(request=dict(origin='BOS',destination='AMS'),policy_revision='p1',
                    tasks=[dict(task,query_variant=v) for v in ('fast','early')])
        first = self.invoke('plan','create',plan)
        self.assertEqual(first['task_count'],2)
        self.assertEqual(first,self.invoke('plan','create',plan))
        leases = self.invoke('next','lease',{'limit':2})['tasks']
        self.assertEqual(sorted(first['task_ids']),sorted(t['task_id'] for t in leases))
        for i,t in enumerate(reversed(leases)):
            data = dict(task_id=t['task_id'],lease_id=t['lease_id'],observation_revision=1,
                        observation=dict(outcome='ok',offers=[dict(offer_key='fare'+str(i),seller='Example',currency='USD',total_minor=50000+i)]))
            written = self.invoke('observe','add'+str(i),data)
            self.assertEqual(written,self.invoke('observe','add'+str(i),data))
        compare = self.invoke('compare','summary',{})
        self.assertEqual(compare['coverage']['completed'],2)
        self.assertEqual(sorted(row['total_minor'] for row in compare['rows']),[50000,50001])
        row = compare['rows'][0]
        selection = dict(snapshot_id=compare['snapshot_id'],offer_id=row['offer_id'],offer_revision=row['offer_revision'])
        self.assertEqual(self.invoke('select','pick',selection)['authority'],'none')
        self.invoke('plan','changed',plan,revision=2)
        self.invoke('select','stale',selection,code=2)
