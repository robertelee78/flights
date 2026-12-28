import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import capabilities, engine, network, partner_reads, partitions, public_search
from flights.public_web import Stop
from flights.storage import Storage
from test_program_sources import fixture, card, query
from test_routes import leg
from test_storage import IsolatedProtection


def req(op, key, **data):
    return dict(schema='flights/v1',operation=op,run_id='sample',revision=1,request_id=key,payload=data)


class PartnerRead(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = self.enterContext(Storage(root=home/'protected', protection=IsolatedProtection()))
        self.matrix = capabilities.Matrix(home/'matrix')
        self.enterContext(patch.object(public_search,'_enrolled',return_value={'data':str(home/'matrix')}))
        self.dialog = self.enterContext(patch.object(public_search.private,'dialog',return_value={}))
        self.launch = self.enterContext(patch.object(public_search,'_launch'))
        self.day = '2028-01-01'
        self.trip = dict(origin='AAA',destination='BBB',outbound=self.day,return_date=None)
        self.site = 'virgin-atlantic'

    def read(self, key, handle, op='qualify-partners', **extra):
        return partner_reads.run(self.store,req(op,key,network_id=handle,site=self.site,**extra),lambda:True)

    def open(self):
        row = leg('1','AAA','BBB',self.day+'T10:00Z',self.day+'T12:00Z')
        return network.run(self.store,req('network','open',action='open',trip=self.trip,segments=[row]))['network_id']

    def test_requires_dated_inventory_and_separate_qualification(self):
        with self.assertRaisesRegex(Stop,'route-inventory-required'):
            self.read('a','unknown')
        handle = network.run(self.store,req('network','start',action='open',trip=self.trip))['network_id']
        with self.assertRaisesRegex(Stop,'route-inventory-required'):
            self.read('a',handle)
        self.dialog.assert_not_called()
        self.launch.assert_not_called()

    def test_directory_not_inventory_never_discloses_trip_or_inherits_other_read_scope(self):
        handle = self.open()
        self.matrix.observe(public_search.scope(self.site),'read','observed','postcondition_verified',generation=0)
        with self.assertRaisesRegex(Stop,'qualification-required'):
            self.read('a',handle,'partners')
        for extras in (dict(approved=True), dict(account='personal'), dict(url='https://example.org')):
            with self.assertRaises(Stop):
                self.read('a',handle,**extras)
        self.dialog.assert_not_called()
        web,_,_ = fixture(cards=[card()])
        self.launch.return_value = partner_reads.program_sources.search(web,query())
        result = self.read('a',handle)
        self.assertEqual(self.launch.call_args.args[0], query())
        self.assertEqual(result['inventory'],'unverified')
        self.assertTrue(self.read('a',handle)['historical'])
        self.dialog.assert_called_once()
        self.launch.assert_called_once()
        self.assertTrue(self.matrix.report(partner_reads.scope(self.site))['actions']['read']['supported'])
        self.launch.side_effect = Stop('verification-frame-visible')
        self.assertEqual(self.read('b',handle,'partners')['reason'],'verification-frame-visible')
        self.assertFalse(self.matrix.report(partner_reads.scope(self.site))['actions']['read']['supported'])
        self.assertTrue(self.matrix.report(public_search.scope(self.site))['actions']['read']['supported'])
        row = result['results'][0]
        path, = network.run(self.store,req('network','paths',action='page',network_id=handle,section='paths'))['rows']
        plan = partitions.run(self.store,req('partitions','plan',action='plan',network_id=handle,paths={'outbound':path['id']},
                                             party=[dict(kind='adult',traveler_ref='p',ages={self.day:None})],
                                             nights={'outbound':[]},include_reserve=False))
        design, = partitions.run(self.store,req('partitions','list',action='page',plan_id=plan['plan_id']))['rows']
        with patch.object(engine,'Storage',return_value=self.store):
            report = engine.execute(req('awards','compare',plan_id=plan['plan_id'],design_id=design['id'],market='US',
                                        offers=[],roster={k:row[k] for k in ('market','edges','coverage','gaps')}))
        self.assertEqual(report['payment_basis'],'unknown')
        self.assertEqual(report['state'],'lead')
        self.assertFalse(report['transaction_authority'])
        self.assertIn('amex_airline_transfer',report['coverage_gaps'])

    def test_private_channel_rejects_missing_activation_and_no_direct_amex_or_login(self):
        with patch.object(public_search.manager,'mutation_lock'):
            raw = json.dumps(req('qualify-partners','a',network_id='net-unknown',site='amex')).encode()
            self.assertEqual(public_search.respond(raw,lambda:False,None)['reason'],'qualified-session-required')
        with self.assertRaisesRegex(Stop,'use-partner-read'):
            public_search.validate(dict(site='amex',locale='en-US',market='US'))
        self.dialog.assert_not_called()
        self.launch.assert_not_called()
