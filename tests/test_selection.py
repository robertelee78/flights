import io
import json
from pathlib import Path
import struct
import tempfile
import time
import unittest
from unittest.mock import patch

from flights import broker, engine, public_search, selection, snapshots
from flights.storage import Storage
from test_storage import IsolatedProtection


class SelectedHandoff(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.tmp/'research'
        self.data = self.tmp/'browser'
        self.open = lambda root=self.root: Storage(root,protection=IsolatedProtection(),clock=lambda:self.now)
        self.enterContext(patch.object(selection,'Storage',self.open))
        self.enterContext(patch.object(public_search,'_enrolled',return_value={}))
        self.enterContext(patch.object(public_search.manager,'mutation_lock'))
        self.confirm = self.enterContext(patch.object(selection.private,'dialog',return_value={}))
        self.pending = selection.PendingChoice(self.root)
        self.req = dict(schema='flights/v1',operation='qualify-access',request_id='a',run_id='synthetic',revision=1)

    def snapshot(self, seller='DL', **changes):
        row = dict(id='flight',revision=1,state='eligible',reasons=[],fit='fit-verified',party=['p'],total_minor=120000,
                   currency='USD',observed_at=self.now,current_until=self.now+900,compare_until=self.now+1800,
                   tickets=[dict(ticket='t1',seller=seller)],path=[dict(seller=seller,market='US',party_size=1,
                   offer='sample',flights=[dict(origin='AAA',destination='BBB',marketed='XX1',date='2030-01-02')])])
        row.update(changes)
        order = dict(suppressed={},provisional=[])
        with self.open() as store:
            value = snapshots.save(store,'synthetic',1,str(time.time_ns()),[row],{},dict(current=order,as_observed=order),self.now)
        return dict(snapshot_id=value['id'],offer_id=row['id'],offer_revision=1)

    def call(self,payload):
        return public_search.respond(json.dumps(dict(self.req,payload=payload)).encode(),lambda:True,None)

    def exchange(self, *commands, approve=lambda *_:{}):
        def frame(message):
            raw = json.dumps(message).encode()
            return struct.pack('=I',len(raw))+raw
        source = io.BytesIO(b''.join(map(frame,commands)))
        sink = io.BytesIO()
        self.assertEqual(0,broker.native_host(self.data,input_stream=source,output_stream=sink,
                                              approve=approve,selection=self.pending))
        sink.seek(0)
        replies=[]
        while size:=sink.read(4):
            replies.append(json.loads(sink.read(struct.unpack('=I',size)[0])))
        return replies

    def test_only_current_exact_scope_before_activation(self):
        for changes in (dict(state='conditional'),dict(seller='XX'),dict(fit='layout-capable'),dict(payment_basis='award')):
            self.assertEqual(self.call(self.snapshot(**changes))['status'],'blocked')
        data = self.snapshot()
        self.assertEqual(self.call(dict(data,approved=True))['status'],'blocked')
        self.assertEqual(self.call(dict(data,offer_revision=2))['status'],'blocked')
        self.confirm.assert_not_called()
        with self.assertRaises(engine.Invalid):
            engine.execute(dict(self.req,payload=data))
        self.assertFalse(self.call(data)['result']['granted'])
        self.assertEqual(self.pending()['site'],'delta')
        self.now += 300
        self.assertIsNone(self.pending())

    def test_exact_origin_user_control_no_page_or_secret_channel(self):
        self.call(self.snapshot(seller='VS'))
        base = dict(schema='flights-selected/v1',tab=3,origin='https://www.virginatlantic.com')
        start, back = [dict(base,operation=x) for x in ('start','return')]
        a,b,c = self.exchange(start,back,dict(schema=broker.PROTOCOL,operation='abandon'))
        self.assertEqual((a['state'],b['reason'],c['reason']),('user_control','account_confirmed_no_page_access','checkout_locked'))
        self.assertEqual(set(a),{'status','state','reason'})
        self.assertEqual(set(b),set(a))
        self.assertNotIn('flight',json.dumps([a,b]))
        self.assertEqual(self.exchange(dict(base,operation='abandon'))[0]['reason'],'abandoned')
        self.assertFalse((self.data/'controlled-checkout.lock').exists())
        self.assertIsNone(self.pending())

    def test_cancelled_or_changed_selection_never_reopens_account(self):
        self.confirm.return_value=None
        self.assertEqual(self.call(self.snapshot())['reason'],'cancelled')
        self.assertIsNone(self.pending())
        self.confirm.return_value={}
        self.call(self.snapshot())
        self.assertIsNotNone(self.pending())
        self.snapshot()
        self.assertIsNone(self.pending())
        start = dict(schema='flights-selected/v1',operation='start',tab=3,origin='https://www.delta.com')
        self.assertEqual(self.exchange(start)[0]['reason'],'selection_required')
