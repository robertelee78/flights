from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import capabilities as caps
from flights.broker import Broker, FIXTURE_URL, PROTOCOL, VERSION
from flights.manager import Refusal
from test_broker import observation
import test_install


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve()
        self.broker = Broker(self.path, approve=lambda *_: {})
        self.scope = self.broker.context
        self.matrix = caps.Matrix(self.path)

    def request(self, op, **extra):
        return self.broker.handle(dict(schema=PROTOCOL, operation=op, **extra))

    def activate(self):
        fields = dict(tab=1, url=FIXTURE_URL)
        reply = self.request('activate', **fields, version=VERSION, snapshot=observation())
        return dict(**fields, revision='r1', grant=reply['grant'])

    def complete(self, action, result):
        grant = self.activate()
        step = self.request('action', **grant, action=action)['step']
        reply = self.request('complete', **grant, step=step, snapshot=observation(result))
        self.request('abandon')
        return reply['status']

    def test_real_observed_actions_and_scoped_regression(self):
        self.assertEqual('ok', self.complete('search','selected'))
        self.assertEqual('ok', self.complete('read','research'))
        before = self.matrix.report(self.scope)
        self.assertTrue(before['actions']['search']['supported'])
        self.assertFalse(before['actions']['seat']['supported'])
        self.assertEqual('blocked', self.complete('search','research'))
        after = self.matrix.report(self.scope)
        self.assertEqual('regressed',after['actions']['search']['state'])
        self.assertEqual('postcondition_failed',after['actions']['search']['reason'])
        self.assertEqual(before['actions']['read'],after['actions']['read'])
        for change in [{'page':'other'}, {'adapter':'other'}, {'market':'UK'}, {'locale':'fr'},
                       {'site':'unrelated'}, {'flow':'background'}]:
            fresh = self.matrix.report(replace(self.scope,**change))
            self.assertFalse(fresh['actions']['read']['supported'])
        self.assertTrue(self.matrix.report(self.scope)['actions']['read']['supported'])
        self.assertNotIn('observed',after['live'].values())

    def test_disable_then_enable_does_not_revive_grants_or_erase_history(self):
        self.complete('read','research')
        grant = self.activate()
        step = self.request('action',**grant,action='read')['step']
        self.matrix.set_enabled(caps.SITE,False)
        report = self.matrix.report(self.scope)
        self.assertFalse(report['actions']['read']['supported'])
        self.assertIsNotNone(report['actions']['read']['observed_at'])
        self.matrix.set_enabled(caps.SITE,True)
        self.assertEqual('blocked',self.request('complete',**grant,step=step,snapshot=observation())['status'])
        self.assertFalse(self.request('status')['attached'])
        with self.assertRaises(Refusal):
            self.matrix.observe(self.scope,'read','observed','postcondition_verified',generation=0)
        self.assertEqual('blocked',self.request('enable',approved=True)['status'])

    def test_only_a_current_step_can_report_a_page_refusal(self):
        self.complete('search','selected')
        grant = self.activate()
        self.request('action', **grant, action='search')
        self.assertEqual(self.request('refuse', **grant, step='not-issued')['reason'],'step_denied')
        self.assertTrue(self.matrix.report(self.scope)['actions']['search']['supported'])
        self.request('abandon')
        grant = self.activate()
        nonce = self.request('action', **grant, action='search')['step']
        self.assertEqual(self.request('refuse', **grant, step=nonce)['reason'],'page_denied')
        self.assertEqual(self.matrix.report(self.scope)['actions']['search']['state'],'regressed')
        self.assertFalse(self.request('status')['attached'])

    def test_background_consent_bound_to_exact_evidence_and_switch_generation(self):
        from flights.watches import _context
        observed = _context()
        scope = replace(observed, restrictions='background-permitted')
        with patch('flights.private.dialog',return_value={}) as approve:
            for unsupported in (observed,scope):
                with self.assertRaises(Refusal):
                    self.matrix.background(unsupported,True)
            approve.assert_not_called()
            self.matrix.observe(scope,'read','observed','postcondition_verified',generation=0)
            self.assertEqual(self.matrix.report(scope)['background'],'disabled')
            self.assertTrue(self.matrix.background(scope,True))
            self.assertEqual(self.matrix.report(scope)['background'],'enabled')
            self.assertEqual(self.matrix.report(replace(scope,page='other'))['background'],'disabled')
            self.matrix.set_enabled(scope.site,False)
            self.matrix.set_enabled(scope.site,True)
            self.assertEqual(self.matrix.report(scope)['background'],'disabled')
            self.assertTrue(self.matrix.background(scope,True))
            self.matrix.observe(scope,'read','blocked','postcondition_failed',generation=2)
            self.assertEqual(self.matrix.report(scope)['background'],'disabled')

    def test_changed_page_revokes_before_action(self):
        grant = self.activate()
        with patch('flights.broker.fixture_context',return_value=replace(self.scope,page='next')):
            self.assertEqual('blocked',self.request('action',**grant,action='seat')['status'])
        self.assertIsNone(self.broker.grant)


class InstalledCapabilities(unittest.TestCase):
    setUp = test_install.Install.setUp
    cmd = test_install.Install.cmd
    origin = test_install.Install.origin
    publish = test_install.Install.publish
    bootstrap = test_install.Install.bootstrap

    def test_unenrolled_status_and_refusals(self):
        self.origin()
        self.bootstrap()
        report = json.loads(self.cmd(self.bin,'capabilities','--json'))
        self.assertFalse(report['enabled'])
        self.assertEqual(report['live']['review_handoff'],'unsupported')
        self.assertFalse(report['actions'])
        self.cmd(self.bin,'capabilities','enable',code=2)
        self.cmd(self.bin,'capabilities','observe',code=2)
