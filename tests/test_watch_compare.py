from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import public_search, ranking, snapshots, watches
from flights.storage import Storage
from test_ranking import research
from test_storage import IsolatedProtection


class WatchCompare(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.now = 1_900_000_000
        self.store = self.enterContext(Storage(root/'private',protection=IsolatedProtection(),clock=lambda:self.now))
        self.enterContext(patch.object(watches,'_enrolled',return_value=('test-install',None)))
        self.enterContext(patch.object(watches,'Storage',side_effect=lambda:nullcontext(self.store)))
        self.enterContext(patch.object(watches.scheduler,'is_locked',return_value=False))
        self.enterContext(patch.object(watches.manager,'mutation_lock',return_value=nullcontext()))
        self.notify = self.enterContext(patch.object(watches.scheduler,'notify',return_value=True))
        self.confirm = self.enterContext(patch.object(watches.private,'dialog',return_value={}))
        self.launch = self.enterContext(patch.object(public_search,'_launch',side_effect=AssertionError('live access')))
        self.n = 0

    def send(self,data,blocked=False):
        self.n += 1
        envelope = dict(schema='flights/v1',operation='watch',request_id=str(self.n),run_id='sample',revision=1,payload=data)
        response = public_search.respond(json.dumps(envelope).encode(),lambda:True,None)
        if blocked:
            self.assertEqual(response['status'],'blocked')
            return response
        self.assertEqual(response['status'],'ok',response)
        self.assertEqual(response['authority'],'local-only')
        return response['result']['watch']

    def choice(self,total,**changes):
        rows,coverage,order = ranking.build(research(self.now),self.now)
        row = next(r for r in rows if r['state']=='eligible')
        row.update(total_minor=total,**changes)
        row['tickets'][0]['total_minor'] = total
        shot = snapshots.save(self.store,'sample',1,'price-'+str(self.now),rows,coverage,order,self.now)
        return dict(snapshot_id=shot['id'],offer_id=row['id'],offer_revision=row['revision'])

    def enroll(self,scope='unbooked'):
        data = dict(self.choice(10000),action='enroll',events=['savings','cancellation','schedule','equipment'],
                    scope=scope,expires_at=self.now+86400,delivery='notification')
        self.ref = self.send(data)['watch_id']

    def refresh(self,total,**changes):
        self.now += 30
        data = dict(self.choice(total,**changes),watch_id=self.ref,action='compare')
        return self.send(data)

    def test_threshold_dedup_recovery_and_opaque_notifications(self):
        self.enroll()
        def history(amount):
            result = self.refresh(amount)
            self.assertFalse(result['exchange_authority'])
            return [event['state'] for event in result['recent_events'] if event['kind']=='savings']
        self.assertEqual(history(7501),[])
        self.assertEqual(history(7500),['active'])
        self.assertEqual(history(7000),['active'])
        self.assertEqual(history(7501),['active','recovered'])
        self.assertEqual(history(7500),['active','recovered','active'])
        self.send(dict(action='recheck',watch_id=self.ref))
        self.assertEqual(self.notify.call_count,3)
        for call in self.notify.call_args_list:
            self.assertRegex(call.args[0],r'^[a-f0-9]{32}$')
        self.launch.assert_not_called()

    def test_another_itinerary_cannot_clear_the_original_alert(self):
        self.enroll()
        ledger = watches.WatchLedger(self.store)
        status = ledger.status(self.ref)
        leg = status['spec']['legs'][0]['id']
        def update(key, state):
            self.now += 1
            changes = [(leg,dict(kind='savings',state=state,detail={'different_itinerary':bool(key)}))]
            report = ledger.record_attended(self.ref,status['revision'],self.now,changes,
                                            scope=key or 'comparison',savings_key=key)
            return [e['state'] for e in report['events'] if e['kind']=='savings']
        self.assertEqual(update(None,'active'),['active'])
        self.assertEqual(update('other','recovered'),['active'])
        self.assertEqual(update(None,'active'),['active'])
        self.assertEqual(update('other','active'),['active','active'])
        self.assertEqual(update('other','recovered'),['active','active','recovered'])
        self.assertEqual(update(None,'active'),['active','active','recovered'])

    def test_no_price_event_after_cancel_mismatch_or_stale_observation(self):
        self.enroll()
        self.now += 30
        candidate = dict(self.choice(5000),action='compare',watch_id=self.ref)
        self.confirm.return_value=None
        self.send(candidate,blocked=True)
        self.confirm.return_value={}
        changed = self.refresh(1000,restrictions='changed')
        self.assertFalse(any(e['kind']=='savings' for e in changed['recent_events']))
        self.now += 30
        old = self.choice(1000)
        self.now += 901
        self.send(dict(old,action='compare',watch_id=self.ref),blocked=True)
        self.send(dict(action='compare',watch_id=self.ref,eligible=True,**old),blocked=True)
        self.notify.assert_not_called()

    def test_changed_clock_and_same_type_refit_survive_canonical_id_change(self):
        self.enroll()
        self.now += 30
        rows,coverage,order = ranking.build(research(self.now),self.now)
        row = next(r for r in rows if r['state']=='eligible')
        leg, = row['segments']
        leg.update(id='different-physical-id',topology_key='changed-configuration')
        from datetime import datetime,timedelta
        leg['departure'] = (datetime.fromisoformat(leg['departure'])+timedelta(minutes=10)).isoformat()
        snap = snapshots.save(self.store,'sample',1,'updated-layout',rows,coverage,order,self.now)
        report = self.send(dict(action='compare',watch_id=self.ref,snapshot_id=snap['id'],
                                offer_id=row['id'],offer_revision=row['revision']))
        active = {e['kind'] for e in report['recent_events'] if e['state']=='active'}
        self.assertTrue({'schedule','equipment'} <= active)
        self.assertNotIn('savings',active)

    def test_official_status_requires_local_confirmation_and_new_evidence(self):
        self.enroll()
        self.now += 30
        def report(cancelled):
            return dict(action='service',watch_id=self.ref,leg_index=0,source_kind='airline',
                        cancelled=cancelled,observed_at=self.now,valid_until=self.now+120)
        self.send(dict(report(True),source_kind='search'),blocked=True)
        self.confirm.return_value=None
        self.send(report(True),blocked=True)
        self.confirm.return_value={}
        self.send(report(True))
        self.send(report(False),blocked=True)
        self.now += 30
        result = self.send(report(False))
        self.assertEqual([e['state'] for e in result['recent_events'] if e['kind']=='cancellation'],
                         ['active','recovered'])
        self.assertFalse(any(e['kind']=='savings' for e in result['recent_events']))

    def test_purchase_recoverable_net_is_not_charged_twice(self):
        self.enroll('purchased')
        self.now += 30
        refund = dict(currency='USD',observed_at=self.now-2,current_until=self.now+600,rules_verified=True,
                      mode='cash',gross_minor=10000,net_minor=9000,fees_minor=1000,lost_extras_minor=0,
                      credit_accepted=False,credit_value_minor=None)
        result = self.send(dict(self.choice(6500),action='compare',watch_id=self.ref,refund=refund))
        self.assertIn('net_minor',self.confirm.call_args.args[1])
        self.assertEqual([e['state'] for e in result['recent_events'] if e['kind']=='savings'],['active'])
        self.assertFalse(result['exchange_authority'])
        self.launch.assert_not_called()
