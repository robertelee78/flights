import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import manager, public_search, ranking, snapshots, watches
from flights.storage import Storage
from flights.watch_ledger import WatchLedger
from test_storage import IsolatedProtection
from test_ranking import research


class Watches(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.now = 1_900_000_000
        self.store = self.enterContext(Storage(self.home/'private',protection=IsolatedProtection(),clock=lambda:self.now))
        rows, coverage, order = ranking.build(research(self.now), self.now)
        snap = snapshots.save(self.store,'trip',1,'prepare',rows,coverage,order,self.now)
        row = next(r for r in rows if r['state']=='eligible')
        self.enroll = dict(action='enroll',snapshot_id=snap['id'],offer_id=row['id'],offer_revision=row['revision'],
                           scope='unbooked',events=['schedule','equipment','savings'],expires_at=self.now+86400,
                           delivery='notification')
        self.consent = self.enterContext(patch.object(watches.private,'dialog',return_value={}))
        self.launch = self.enterContext(patch.object(public_search,'_launch',side_effect=AssertionError('unexpected website')))
        self.send = self.enterContext(patch.object(watches.scheduler,'notify',side_effect=AssertionError('unexpected OS alert')))
        self.enterContext(patch.object(watches.scheduler,'is_locked',return_value=False))
        self.installation = 'installation-a'
        self.calls = 0

    def invoke(self, payload, op='watch', current=lambda:True):
        self.calls += 1
        request = dict(schema='flights/v1',operation=op,request_id=str(self.calls),run_id='trip',revision=1,payload=payload)
        return watches.run(self.store,request,current,self.installation)

    def test_attended_only_is_an_explicit_gap_not_live_monitoring(self):
        result = self.invoke(self.enroll)
        ref = result['watch_id']
        self.assertIn('NOT monitored',self.consent.call_args.args[1])
        self.assertEqual({r['access'] for r in result['access']},{'attended'})
        self.assertEqual({r['reason'] for r in result['access']},{'attended_only'})
        self.assertNotIn('adult1',json.dumps(result))
        self.assertEqual(self.invoke(dict(watch_id=ref,action='recheck'))['reads'],0)
        self.assertEqual(self.invoke(dict(target_kind='watch',target_id=ref),'stop')['state'],'paused')
        with self.assertRaisesRegex(public_search.Stop,'watch-not-active'):
            self.invoke(dict(watch_id=ref,action='recheck'))
        self.assertEqual(self.invoke(dict(watch_id=ref,action='resume'))['state'],'active')
        self.assertEqual(self.invoke(dict(watch_id=ref,action='delete'))['state'],'deleted')
        self.assertEqual(WatchLedger(self.store).status()['watches'],[])
        self.launch.assert_not_called()
        self.send.assert_not_called()

    def test_proposal_is_never_approval_and_no_remote_purchase_assertion(self):
        for change in [dict(approved=True),dict(baseline={'total':1}),dict(offer_revision=3),dict(events=['purchase'])]:
            with self.assertRaises((public_search.Stop,ranking.RankingError)):
                self.invoke({**self.enroll,**change})
        self.consent.assert_not_called()
        self.consent.return_value = None
        with self.assertRaisesRegex(public_search.Stop,'cancelled'):
            self.invoke(dict(self.enroll,scope='purchased'))
        self.assertIn('I confirm I purchased', self.consent.call_args.args[1])
        self.assertFalse(WatchLedger(self.store).status()['watches'])
        self.consent.return_value = {}
        with self.assertRaises(public_search.Stop):
            self.invoke(self.enroll,current=lambda:False)
        self.assertFalse(WatchLedger(self.store).status()['watches'])
        self.launch.assert_not_called()

    def test_operator_status_keeps_a_gap_after_same_tick_recovery(self):
        spec = watches._spec(self.store,dict(payload=dict(self.enroll,expires_at=self.now+86400*8),
                                            run_id='trip',revision=1),self.installation,None)
        spec['sources'] = [dict(spec['sources'][0],access='public')]
        ledger = WatchLedger(self.store)
        ledger.enroll(spec)
        def refresh(*_):
            return dict(state='observed',reason='timetable',observation={})
        ledger.tick(refresh,lambda _:True,False)
        self.now += 4*86400
        ledger.tick(refresh,lambda _:True,False)
        report = self.invoke(dict(action='status',watch_id=spec['watch_id']))
        self.assertEqual(report['access'][0]['last_gap']['reason'],'missed_check')
        self.assertEqual([e['state'] for e in report['recent_events']],['active','recovered'])
        self.assertEqual(report['recent_events'][-1]['delivery'],'delivered')

    def test_uninstall_reinstall_never_revives_old_grants(self):
        ref = self.invoke(self.enroll)['watch_id']
        self.installation = 'new-installation'
        with self.assertRaisesRegex(public_search.Stop,'reenrollment-required'):
            self.invoke(dict(action='resume',watch_id=ref))
        self.assertEqual(watches._tick(WatchLedger(self.store),None,self.installation)['reads'],0)
        self.assertEqual(self.invoke(dict(action='delete',watch_id=ref))['state'],'deleted')

    def test_channel_denies_unqualified_requests_and_tick_busy_during_mutation(self):
        with patch.dict('os.environ',{'XDG_STATE_HOME':str(self.home/'state')}):
            raw = json.dumps(dict(schema='flights/v1',operation='watch',run_id='trip',revision=1,request_id='x',
                                  payload=self.enroll)).encode()
            self.assertEqual(public_search.respond(raw,lambda:False,None)['reason'],'qualified-session-required')
            with manager.mutation_lock():
                with self.assertRaises(manager.Busy):
                    watches.tick()
        self.consent.assert_not_called()

    def test_expiry_and_changed_generation_stop_without_calendar_read(self):
        result = self.invoke(self.enroll)
        spec = WatchLedger(self.store).status(result['watch_id'])['spec']
        path = {'data':self.home/'browser'}
        source = dict(spec['sources'][0],access='public')
        self.assertEqual(watches._read(path,spec,source)['state'],'blocked')
        with patch.object(watches,'_qualified',return_value=True):
            self.assertEqual(watches._read(path,spec,dict(source,generation=999))['state'],'blocked')
        self.launch.assert_not_called()
        self.now += 86400
        self.assertEqual(self.invoke(dict(action='status',watch_id=result['watch_id']))['state'],'expired')
