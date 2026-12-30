from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import capabilities, public_search as public, references, timetable
from flights.public_web import allowed, Stop


class PublicSearch(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.paths = {'data': str(Path(home.name).resolve())}
        self.query = dict(site='flightroutes', market='US', locale='en-US', origin='BOS', destination='VIE',
                          outbound='2028-04-10', return_date='2028-04-15', cabin='first', adults=1, children=[])
        self.request = dict(operation='qualify-public', payload=self.query)
        self.matrix = capabilities.Matrix(self.paths['data'])

    def test_excludes_private_fields_and_unapproved_scopes_before_dialog(self):
        with patch.object(public.private, 'dialog') as dialog, patch.object(public, '_launch') as launch:
            for changes in [dict(site='made-up'), dict(market='CA'), dict(adults=True), dict(children=[1]),
                            dict(children=[False]), dict(children=[8]*9), dict(origin='BOS/'), dict(destination='BOS'),
                            dict(approved=True), dict(url='https://example.org'), dict(return_date='2028-04-10'),
                            dict(cabin='economy'), dict(site='delta'), dict(outbound='2028-02-31')]:
                with self.subTest(changes=changes), self.assertRaises(Stop):
                    public.run(dict(self.request, payload={**self.query, **changes}), self.paths)
            with self.assertRaisesRegex(Stop, 'qualification-required'):
                public.run(dict(self.request, operation='public'), self.paths)
            dialog.assert_not_called()
            launch.assert_not_called()

    def test_qualification_trials_auto_confirm_cookie_consent(self):
        lead = dict(kind='route-lead', origin='BOS', destination='VIE', connection='AAA', scope='undated')
        result = dict(state='partial', results=[lead], reason='undated-route-leads')
        with patch.object(public.private, 'dialog', return_value={}), \
                patch.object(public, '_launch', side_effect=[result, result]) as launch:
            public.run(self.request, self.paths)
            self.assertTrue(launch.call_args.kwargs['trial'])
            public.run(dict(self.request, operation='public'), self.paths)
            self.assertFalse(launch.call_args.kwargs['trial'])

    def test_cookie_confirmation_resolves_the_current_local_dialog(self):
        from unittest.mock import MagicMock
        from flights import private, public_web
        page = MagicMock()
        with patch.object(private, 'dialog', new=lambda *args, **kwargs: {'ok': True}):
            web = public_web.Web(page, ('example.test',), lambda: True)
            self.assertEqual(web.confirm('Accept?', 'detail'), {'ok': True})

    def test_revoke_between_dialog_and_read_and_refuse_forged_observation(self):
        def revoke(*_):
            self.matrix.set_enabled('flightroutes', False)
            self.matrix.set_enabled('flightroutes', True)
            return {}
        with patch.object(public.private, 'dialog', side_effect=revoke), patch.object(public, '_launch') as launch:
            with self.assertRaisesRegex(Stop, 'revoked'):
                public.run(self.request, self.paths)
            launch.assert_not_called()
        with self.assertRaises(public.manager.Refusal):
            self.matrix.observe(public.scope('flightroutes'), 'review', 'observed', 'postcondition_verified', generation=2)

    def test_only_partial_lead_and_subsequent_block_withdraws_support(self):
        lead = dict(kind='route-lead', origin='BOS', destination='VIE', connection='AAA', scope='undated')
        responses = [dict(state='partial', results=[lead], reason='undated-route-leads'),
                     dict(state='partial', results=[], reason='search-error')]
        with patch.object(public.private, 'dialog', return_value={}), patch.object(public, '_launch', side_effect=responses):
            first = public.run(self.request, self.paths)
            self.assertEqual(first['coverage'], 'partial')
            self.assertEqual(first['results'], [lead])
            self.assertNotIn('price', json.dumps(first['results']))
            self.assertFalse(first['purchase_authority'])
            self.assertEqual(public.run(dict(self.request, operation='public'), self.paths)['results'], [])
        read = self.matrix.report(public.scope('flightroutes'))['actions']['read']
        self.assertEqual(read['state'], 'regressed')
        self.assertFalse(read['supported'])
        self.assertEqual(self.matrix.report(public.scope('delta'))['actions']['read']['state'], 'unverified')

    def test_authentication_navigation_and_origin_boundaries(self):
        hosts = ('public.example',)
        for url in ('http://public.example/', 'https://public.example:90/', 'https://x@public.example/',
                    'https://public.example.evil.example/', 'https://public.example/checkout',
                    'https://public.example/booking/login/', 'https://public.example/payment'):
            self.assertFalse(allowed(url, hosts))
        self.assertTrue(allowed('https://public.example/flights', hosts))

    def test_day_schedule_rejects_wrong_operating_day_and_preserves_rollover(self):
        query = dict(site='flyteam', origin='BOS', destination='VIE', date='2028-01-02', market='US', locale='en-US')
        cells = ['XX124\nExample', '19:40 (T2)', '09:30(+1)', '7h50m', '------S (Jan 2)', 'A330-300', 'Agency']
        segment = timetable.flight(cells, query)
        self.assertEqual(segment['arrival']['local'], '2028-01-03T09:30')
        self.assertEqual(segment['departure']['terminal_lead'], 'T2')
        self.assertEqual(segment['duration_minutes'], 470)
        short = list(cells)
        short[3:6] = ['55分', '------S (Jan 2)', '737-800 (WL)']
        result = timetable.flight(short, query)
        self.assertEqual((result['duration_minutes'], result['equipment']), (55, '737-800 (WL)'))
        self.assertNotIn('Agency', json.dumps(segment))
        with self.assertRaises(Stop):
            timetable.flight(cells, dict(query, date='2028-01-03'))
        # Live rows print a bare terminal letter, "(E)", instead of the T-prefixed form.
        lettered = list(cells)
        lettered[1] = '19:20 (E)'
        prefixed = list(cells)
        prefixed[1] = '19:20 (T2)'
        self.assertEqual(timetable.flight(lettered, query)['departure']['terminal_lead'], 'TE')
        self.assertEqual(timetable.flight(prefixed, query)['departure']['terminal_lead'], 'T2')
        with self.assertRaises(Stop):
            public.validate(dict(query, origin='BOS/'))

    def test_board_preserves_actual_and_estimate_rejects_other_day_or_terminal(self):
        board = ('XX045 from Boston Depart: Boston (BOS) Date Sat, 1 Jan Departure time Estimated Time 20:30 '
                 'Terminal - Arrive: London (LHR) Date Sun, 2 Jan Arrival time actual Time 09:25 '
                 'Estimated Time 09:40 Terminal 3 Baggage -')
        query = dict(site='heathrow', direction='arrivals', flight='XX045', date='2028-01-02', terminal='3')
        today = date(2028, 1, 2)
        result, = references.parse(board, query, today)
        self.assertEqual(result['arrival']['times'], [{'basis': 'actual', 'local': '09:25'},
                                                       {'basis': 'estimated', 'local': '09:40'}])
        self.assertIsNone(result['departure']['terminal'])
        for change in [dict(flight='AB012'), dict(date='2028-01-03'), dict(date='2033-01-02'),
                       dict(direction='departures'), dict(terminal='5')]:
            with self.assertRaises(Stop):
                references.parse(board, {**query, **change}, today)

    def test_fleet_plan_is_not_a_dated_map_and_counts_must_balance(self):
        page = ('Airbus A350-900 Delta One® Delta Premium Select Delta Comfort Delta Main '
                'ACCOMMODATION (300 SEATS) 35 Seats 45 Seats 20 Seats 200 Seats '
                'SEAT WIDTH/PITCH 20 in / 75-76 in layflat bed')
        result, = references.parse(page, {'site':'delta'}, date.today())
        self.assertFalse(result['dated_map'])
        self.assertEqual(result['seats']['delta-one'], 35)
        with self.assertRaises(Stop):
            references.parse(page.replace('300', '301'), {'site':'delta'}, date.today())

    def test_ground_rate_is_per_car_and_room_from_price_has_no_occupancy(self):
        rate = ('Heathrow to London taxi cost is per car. MPV 8 Up to 8 people, '
                '7 large suitcases and 4 small bags £198 £24.75')
        vehicle, = references.parse(rate, {'site':'fastlane'}, date.today())
        self.assertEqual((vehicle['per_car_minor'], vehicle['large_bags']), (19800, 7))
        self.assertIsNone(vehicle['dated_total'])
        room, = references.parse('Rooms From £76 Family Room with 1 Double and Single Bed Room Facilities',
                                 {'site':'heathrow-lodge'}, date.today())
        self.assertEqual(room['from_minor'], 7600)
        self.assertIsNone(room['occupancy'])
        self.assertIsNone(room['availability'])
