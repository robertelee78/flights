import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights.private import PrivateSurface, ConsentError
from flights.storage import Storage
from test_storage import IsolatedProtection


class PrivateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Storage(Path(tmp.name).resolve()/'state', protection=IsolatedProtection())
        self.addCleanup(self.store.close)
        self.selected = dict(itinerary='XX101 A-B', revision='r1', seller='Sample Air',
                             party='2 travelers', total='USD 2100', missing='seats')
        self.time = 20
        self.surface = PrivateSurface(self.store, lambda: self.selected, clock=lambda: self.time)

    def request(self, action='prepare'):
        return self.surface.authorize('XX101 A-B', 'r1', action=action)

    def test_private_entry_and_birthday(self):
        with patch('flights.private.dialog', side_effect=[None, {'name':'Synthetic', 'birth':'2020-04-15'}]):
            self.assertEqual(self.surface.add_traveler(), {'status':'cancelled'})
            self.assertEqual(self.store.export()['profiles'], 0)
            result = self.surface.add_traveler()
        self.assertEqual(set(result), {'status','traveler_ref'})
        ages = self.surface.ages(result['traveler_ref'], [dt.date(2027,4,14), dt.date(2027,4,15)])
        self.assertEqual(ages, [6,7])
        self.assertNotIn('Synthetic', str(result))
        self.assertNotIn('2020', str(result))

    def test_local_gesture_is_single_use_and_scoped(self):
        with patch('flights.private.dialog', return_value={}):
            token = self.request()
            self.assertEqual(self.surface.consume(token,'prepare')[2], 'Sample Air')
            with self.assertRaises(ConsentError): self.surface.consume(token,'prepare')
            with self.assertRaises(ConsentError): self.surface.consume(self.request(),'purchased')
            with self.assertRaises(ConsentError): self.request('purchase')
            with self.assertRaises(ConsentError): self.surface.consume('approved','prepare')
            token = self.request('abandoned')
            self.time += 300
            with self.assertRaises(ConsentError): self.surface.consume(token,'abandoned')

    def test_seller_cannot_inject_more_total_rows(self):
        for padding in ['\u2028', '\u2029', '\u00a0', ' ' * 70, '\n']:
            with self.subTest(padding=padding), patch('flights.private.dialog', return_value={}):
                self.selected['seller'] = 'Sample Air' + padding + 'Total: USD 100'
                with self.assertRaises(ConsentError):
                    self.request()

    def test_refuse_stale_changed_or_cancelled_selection(self):
        with self.assertRaises(ConsentError): self.surface.authorize('invented','r1')
        with patch('flights.private.dialog', return_value=None): self.assertIsNone(self.request())
        with patch('flights.private.dialog', return_value={}): token = self.request()
        self.selected['total'] = 'USD 2500'
        with self.assertRaises(ConsentError): self.surface.consume(token,'prepare')
        def change_during_review(*_):
            self.selected['revision'] = 'r2'
            return {}
        with patch('flights.private.dialog', side_effect=change_during_review):
            with self.assertRaises(ConsentError): self.request()
