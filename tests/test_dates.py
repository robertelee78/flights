import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest

from flights.dates import DateError, expand


ROOT = Path(__file__).resolve().parents[1]
ORIGIN_ZONE = 'America/New_York'
DESTINATION_ZONE = 'Europe/Amsterdam'


def request(**changes):
    trip = {
        'origin': 'AAA', 'destination': 'BBB', 'outbound_date': '2027-04-10',
        'return_date': '2027-04-17', 'trip_type': 'round_trip', 'date_mode': 'flexible',
        'anchor_kind': 'home_departure', 'point_of_sale': 'US', 'currency': 'USD',
        'party': [{'traveler_ref': 'adult-a', 'age_outbound': 35, 'age_return': 35}],
        'required_bags': {'checked_per_traveler': 1, 'cabin_per_traveler': 1},
    }
    trip.update(changes)
    return trip


def age_window(ref='adult-a', age=35, **changes):
    window = {'traveler_ref': ref, 'valid_from': '2027-01-01', 'valid_through': '2027-12-31',
              'age': age, 'changes': []}
    window.update(changes)
    return window


def payload(**changes):
    result = {'request': request(), 'zones': {'origin': ORIGIN_ZONE, 'destination': DESTINATION_ZONE},
              'evaluation_date': '2027-01-01', 'age_boundaries': [age_window()]}
    result.update(changes)
    return result


def event(day, time, zone, **changes):
    return dict(day_offset=day, time=time, zone=zone, **changes)


def path(arrival_day=0, outbound_time='08:00', arrival_time='21:00', return_time='12:00'):
    return {'path_ref': 'path-a', 'outbound': [
        {'source': 'schedule-a', 'departure': event(0, outbound_time, ORIGIN_ZONE),
         'arrival': event(arrival_day, arrival_time, DESTINATION_ZONE)}],
        'return': [{'source': 'schedule-b', 'departure': event(0, return_time, DESTINATION_ZONE),
                    'arrival': event(0, '18:00', ORIGIN_ZONE)}]}


def pairs(rows):
    return {(row['outbound_date'], row['return_date']) for row in rows}


class DatesTests(unittest.TestCase):
    def test_flexible_return_is_paired_not_cartesian_and_does_not_mutate_input(self):
        data = payload()
        original = copy.deepcopy(data)
        result = expand(data)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(data, original)
        self.assertEqual(result['seeds'], [
            {'offset': n, 'outbound_anchor': '2027-03-31' if n == -10 else
             '2027-04-%02d' % (10 + n), 'return_anchor': '2027-04-%02d' % (17 + n)}
            for n in range(-10, 11)])
        self.assertEqual(len(pairs(result['candidates'])), 21)
        self.assertIn(('2027-03-31', '2027-04-07'), pairs(result['candidates']))
        self.assertIn(('2027-04-20', '2027-04-27'), pairs(result['candidates']))
        self.assertTrue(all(row['nights'] is None for row in result['candidates']))
        self.assertTrue(all('actual_destination_nights_unknown' in row['disclosures']
                            for row in result['candidates']))

    def test_exact_trip_and_conflicting_window_never_move_anchors(self):
        result = expand(payload(request=request(date_mode='exact')))
        self.assertEqual(pairs(result['candidates']), {('2027-04-10', '2027-04-17')})
        conflict = expand(payload(request=request(date_mode='exact', date_window={'before': 1, 'after': 1})))
        self.assertEqual(conflict['status'], 'needs_input')
        self.assertEqual(pairs(conflict['candidates']), {('2027-04-10', '2027-04-17')})
        self.assertIn('exact_anchor_conflict', {issue['code'] for issue in conflict['issues']})

    def test_one_way_shifts_only_sole_anchor_and_does_not_invent_ages(self):
        trip = request(trip_type='one_way')
        del trip['return_date']
        del trip['party'][0]['age_return']
        result = expand(payload(request=trip, age_boundaries=[]))
        self.assertEqual(len(result['seeds']), 21)
        self.assertTrue(all(row['return_date'] is None for row in result['candidates']))
        anchor = next(row for row in result['candidates'] if row['outbound_date'] == '2027-04-10')
        shifted = next(row for row in result['candidates'] if row['outbound_date'] == '2027-04-11')
        self.assertEqual(anchor['party'][0]['age_outbound'], 35)
        self.assertIsNone(shifted['party'][0]['age_outbound'])
        self.assertEqual(shifted['unresolved'], ['age_window_unverified'])
        self.assertEqual(result['status'], 'needs_input')

    def test_outbound_and_return_ages_change_independently_in_window(self):
        party = [request()['party'][0], {'traveler_ref': 'child-a', 'age_outbound': 7,
                                       'age_return': 8, 'individually_ticketed': True}]
        trip = request(party=party, seating_relationships=[
            {'adult': 'adult-a', 'child': 'child-a', 'relationship': 'adjacent'}])
        windows = [age_window(), age_window('child-a', 7, changes=[{'on': '2027-04-12', 'age': 8}])]
        result = expand(payload(request=trip, age_boundaries=windows))
        self.assertEqual(result['status'], 'ok')
        rows = {row['outbound_date']: row for row in result['candidates']}
        self.assertEqual((rows['2027-03-31']['party'][1]['age_outbound'],
                          rows['2027-03-31']['party'][1]['age_return']), (7, 7))
        self.assertEqual((rows['2027-04-10']['party'][1]['age_outbound'],
                          rows['2027-04-10']['party'][1]['age_return']), (7, 8))
        self.assertEqual((rows['2027-04-12']['party'][1]['age_outbound'],
                          rows['2027-04-12']['party'][1]['age_return']), (8, 8))
        self.assertIn('age_changed_verify_carrier_rules', rows['2027-04-12']['disclosures'])

    def test_uncovered_age_and_anchor_age_conflict_remain_unresolved(self):
        result = expand(payload(age_boundaries=[age_window(valid_through='2027-04-19')]))
        last = result['candidates'][-1]
        self.assertIsNone(last['party'][0]['age_outbound'])
        self.assertIsNone(last['party'][0]['age_return'])
        self.assertEqual(last['status'], 'needs_input')
        conflict = expand(payload(age_boundaries=[age_window(age=36)]))
        self.assertEqual(conflict['status'], 'needs_input')
        self.assertIn('party_age_conflict', {issue['code'] for issue in conflict['issues']})

    def test_overnight_tries_earlier_departure_and_later_return_then_deduplicates(self):
        trip = request(nights=7, date_window={'before': 1, 'after': 1})
        result = expand(payload(request=trip, paths=[path(arrival_day=1)]))
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(pairs(result['candidates']), {
            ('2027-04-09', '2027-04-17'), ('2027-04-10', '2027-04-18')})
        rows = {row['outbound_date']: row for row in result['candidates']}
        self.assertEqual(rows['2027-04-09']['arrival_date'], '2027-04-10')
        self.assertEqual(rows['2027-04-09']['nights'], 7)
        self.assertEqual(set(rows['2027-04-09']['adjustments']), {'earlier_departure', 'later_return'})
        self.assertEqual(set(rows['2027-04-09']['seed_offsets']), {-1, 0})
        self.assertEqual(rows['2027-04-10']['nights'], 7)
        self.assertTrue(any('outside_approved_window' in row['reasons'] for row in result['clipped']))

    def test_hard_return_deadline_rejects_later_option_not_earlier_departure(self):
        trip = request(nights=7, date_window={'before': 1, 'after': 1}, hard_bounds=[
            {'direction': 'return', 'kind': 'departure_before',
             'at': '2027-04-17T12:00:00+02:00', 'zone': DESTINATION_ZONE}])
        result = expand(payload(request=trip, paths=[path(arrival_day=1)]))
        self.assertEqual(pairs(result['candidates']), {('2027-04-09', '2027-04-17')})
        self.assertTrue(any(row['return_date'] == '2027-04-18' and 'hard_bound_violation' in row['reasons']
                            for row in result['clipped']))

    def test_exact_nights_conflict_asks_instead_of_truncating_or_shifting(self):
        result = expand(payload(request=request(date_mode='exact', nights=7), paths=[path(arrival_day=1)]))
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['seeds'], [{'offset': 0, 'outbound_anchor': '2027-04-10',
                                           'return_anchor': '2027-04-17'}])
        self.assertIn('fixed_nights_conflict', {issue['code'] for issue in result['issues']})

    def test_destination_arrival_anchor_is_fixed_while_departure_is_derived(self):
        trip = request(date_mode='exact', anchor_kind='destination_arrival', nights=7)
        data = payload(request=trip, paths=[path(arrival_day=1)])
        result = expand(data)
        self.assertEqual(result['status'], 'ok')
        row = result['candidates'][0]
        self.assertEqual((row['outbound_date'], row['arrival_date'], row['return_date'], row['nights']),
                         ('2027-04-09', '2027-04-10', '2027-04-17', 7))
        data['evaluation_date'] = '2027-04-10'
        clipped = expand(data)
        self.assertEqual(clipped['candidates'], [])
        self.assertIn('past_departure', clipped['clipped'][0]['reasons'])

    def test_without_nights_keeps_ticket_dates_and_discloses_actual_stay(self):
        result = expand(payload(request=request(date_mode='exact'), paths=[path(arrival_day=1)]))
        row = result['candidates'][0]
        self.assertEqual((row['outbound_date'], row['return_date'], row['nights']),
                         ('2027-04-10', '2027-04-17', 6))
        self.assertEqual(row['adjustments'], ['seed'])

    def test_eastward_date_line_path_uses_local_arrival_nights(self):
        trip = request(outbound_date='2027-04-10', return_date='2027-04-17', date_mode='exact')
        zones = {'origin': 'Pacific/Auckland', 'destination': 'Pacific/Honolulu'}
        route = {'path_ref': 'date-line', 'outbound': [
            {'source': 'schedule-a', 'departure': event(0, '09:00', zones['origin']),
             'arrival': event(-1, '20:00', zones['destination'])}],
            'return': [{'source': 'schedule-b', 'departure': event(0, '20:00', zones['destination']),
                        'arrival': event(2, '07:00', zones['origin'])}]}
        result = expand(payload(request=trip, zones=zones, paths=[route]))
        self.assertEqual(result['status'], 'ok')
        row = result['candidates'][0]
        self.assertEqual(row['arrival_date'], '2027-04-09')
        self.assertEqual(row['nights'], 8)
        self.assertEqual(row['journeys']['outbound'][0]['departure']['utc'], '2027-04-09T21:00:00+00:00')
        self.assertEqual(row['journeys']['outbound'][0]['arrival']['utc'], '2027-04-10T06:00:00+00:00')

    def test_dst_uses_each_local_calendar_date_not_a_24_hour_shift(self):
        trip = request(outbound_date='2027-03-28', return_date='2027-04-04',
                       date_window={'before': 1, 'after': 0})
        result = expand(payload(request=trip, paths=[path(arrival_time='18:00')]))
        rows = {row['outbound_date']: row for row in result['candidates']}
        before = rows['2027-03-27']['journeys']['outbound'][0]['arrival']
        after = rows['2027-03-28']['journeys']['outbound'][0]['arrival']
        self.assertEqual((before['date'], before['time'], before['offset'], before['utc']),
                         ('2027-03-27', '18:00', '+01:00', '2027-03-27T17:00:00+00:00'))
        self.assertEqual((after['date'], after['time'], after['offset'], after['utc']),
                         ('2027-03-28', '18:00', '+02:00', '2027-03-28T16:00:00+00:00'))
        self.assertEqual(after['zone'], DESTINATION_ZONE)
        self.assertEqual(after['source'], 'schedule-a')

    def test_ambiguous_offset_requires_provider_choice_and_invalid_offset_stays_unresolved(self):
        trip = request(outbound_date='2027-11-07', return_date='2027-11-14', date_mode='exact')
        route = path(outbound_time='01:30')
        data = payload(request=trip, paths=[route])
        ambiguous = expand(data)['candidates'][0]
        self.assertIn('ambiguous_local_time', ambiguous['unresolved'])
        self.assertIsNone(ambiguous['journeys']['outbound'][0]['departure']['utc'])
        for offset, utc in [('-04:00', '2027-11-07T05:30:00+00:00'),
                            ('-05:00', '2027-11-07T06:30:00+00:00')]:
            route['outbound'][0]['departure']['offset'] = offset
            row = expand(data)['candidates'][0]
            self.assertEqual(row['status'], 'ok')
            self.assertEqual(row['journeys']['outbound'][0]['departure']['utc'], utc)
        route['outbound'][0]['departure']['offset'] = '-06:00'
        row = expand(data)['candidates'][0]
        self.assertIn('offset_zone_mismatch', row['unresolved'])
        self.assertIsNone(row['journeys']['outbound'][0]['departure']['utc'])

    def test_nonexistent_local_time_and_missing_time_are_not_invented(self):
        route = path(outbound_time='02:30')
        route['outbound'][0]['departure']['offset'] = '-05:00'
        trip = request(outbound_date='2027-03-14', return_date='2027-03-21', date_mode='exact')
        row = expand(payload(request=trip, paths=[route]))['candidates'][0]
        self.assertIn('nonexistent_local_time', row['unresolved'])
        del route['outbound'][0]['departure']['time']
        row = expand(payload(request=trip, paths=[route]))['candidates'][0]
        self.assertIn('time_missing', row['unresolved'])
        self.assertIsNone(row['journeys']['outbound'][0]['departure']['utc'])

    def test_destination_deadline_checks_dated_instant_and_known_failure_wins(self):
        bound = {'direction': 'outbound', 'kind': 'arrival_before',
                 'at': '2027-04-10T20:30:00+02:00', 'zone': DESTINATION_ZONE}
        trip = request(date_mode='exact', hard_bounds=[bound])
        result = expand(payload(request=trip, paths=[path()]))
        self.assertEqual(result['candidates'], [])
        self.assertIn('hard_bound_violation', result['clipped'][0]['reasons'])
        bound['at'] = '2027-04-10T21:00:00+02:00'
        self.assertEqual(expand(payload(request=trip, paths=[path()]))['status'], 'ok')
        # A missing clock cannot make a known wrong local date eligible.
        bound['at'] = '2027-04-09T23:00:00+02:00'
        route = path()
        del route['outbound'][0]['arrival']['time']
        result = expand(payload(request=trip, paths=[route]))
        self.assertEqual(result['candidates'], [])
        self.assertIn('hard_bound_violation', result['clipped'][0]['reasons'])

    def test_bound_in_another_zone_is_compared_as_utc_not_wall_clock(self):
        bound = {'direction': 'outbound', 'kind': 'arrival_before',
                 'at': '2027-04-10T15:00:00-04:00', 'zone': ORIGIN_ZONE}
        trip = request(date_mode='exact', hard_bounds=[bound])
        self.assertEqual(expand(payload(request=trip, paths=[path()]))['status'], 'ok')
        bound['at'] = '2027-04-10T14:59:00-04:00'
        self.assertEqual(expand(payload(request=trip, paths=[path()]))['candidates'], [])

    def test_missing_path_keeps_hard_clock_and_nights_unverified(self):
        trip = request(date_mode='exact', nights=7, hard_bounds=[
            {'direction': 'outbound', 'kind': 'departure_after',
             'at': '2027-04-10T12:00:00-04:00', 'zone': ORIGIN_ZONE}])
        result = expand(payload(request=trip))
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(result['candidates'][0]['unresolved'],
                         ['destination_nights_unverified', 'hard_time_unverified'])
        trip['anchor_kind'] = 'destination_arrival'
        row = expand(payload(request=trip))['candidates'][0]
        self.assertIsNone(row['outbound_date'])
        self.assertIn('departure_date_unverified', row['unresolved'])

    def test_horizons_report_missing_days_independently_of_past_clipping(self):
        result = expand(payload(evaluation_date='2027-04-10', horizons={
            'outbound': {'first': '2027-04-12', 'last': '2027-04-16'},
            'return': {'first': '2027-04-19', 'last': '2027-04-23'}}))
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['seeds']), 21)
        self.assertEqual(len(result['candidates']), 11)
        self.assertEqual(len(result['clipped']), 10)
        self.assertTrue(all(row['reasons'] == ['past_departure'] for row in result['clipped']))
        missing = {(row['direction'], row['date'], row['reason']) for row in result['unavailable']}
        self.assertIn(('outbound', '2027-03-31', 'before_sale_horizon'), missing)
        self.assertIn(('outbound', '2027-04-20', 'after_sale_horizon'), missing)
        self.assertIn(('return', '2027-04-27', 'after_sale_horizon'), missing)
        self.assertNotIn(('outbound', '2027-04-12', 'before_sale_horizon'), missing)
        self.assertEqual(len(missing), 32)
        self.assertIn(('2027-04-20', '2027-04-27'), pairs(result['candidates']))

    def test_negative_path_duration_or_return_before_arrival_is_rejected(self):
        route = path(outbound_time='20:00', arrival_time='21:00')
        result = expand(payload(request=request(date_mode='exact'), paths=[route]))
        self.assertEqual(result['candidates'], [])
        self.assertIn('nonpositive_path_time', result['clipped'][0]['reasons'])
        route = path(arrival_time='21:00', return_time='12:00')
        trip = request(date_mode='exact', return_date='2027-04-10')
        result = expand(payload(request=trip, paths=[route]))
        self.assertEqual(result['candidates'], [])
        self.assertIn('return_precedes_destination_arrival', result['clipped'][0]['reasons'])

    def test_two_segment_overnight_retains_each_local_event(self):
        route = path(arrival_day=1)
        route['outbound'] = [
            {'source': 'first-leg', 'departure': event(0, '08:00', ORIGIN_ZONE),
             'arrival': event(0, '20:00', 'Europe/London')},
            {'source': 'second-leg', 'departure': event(1, '08:00', 'Europe/London'),
             'arrival': event(1, '11:00', DESTINATION_ZONE)}]
        result = expand(payload(request=request(date_mode='exact'), paths=[route]))
        row = result['candidates'][0]
        self.assertEqual(row['nights'], 6)
        self.assertEqual(row['journeys']['outbound'][1]['departure']['date'], '2027-04-11')
        self.assertEqual(row['journeys']['outbound'][1]['departure']['utc'], '2027-04-11T07:00:00+00:00')

    def test_near_midnight_stay_discloses_calendar_night_is_not_24_hours(self):
        trip = request(date_mode='exact', return_date='2027-04-11', nights=1)
        row = expand(payload(request=trip, paths=[path(arrival_time='23:30', return_time='01:00')]))['candidates'][0]
        self.assertEqual(row['nights'], 1)
        self.assertEqual(row['destination_stay_minutes'], 90)
        self.assertIn('near_midnight_short_stay', row['disclosures'])

    def test_partial_intent_needs_input_and_does_not_default_missing_party(self):
        result = expand(payload(request={'date_mode': 'exact'}, age_boundaries=[]))
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(result['seeds'], [])
        self.assertEqual(result['candidates'], [])
        self.assertNotIn('party', result['resolved_intent']['request'])

    def test_malformed_or_private_fields_raise_date_error_without_echo(self):
        bad = []
        data = payload()
        data['request']['birth_date'] = 'private-marker'
        bad.append(data)
        data = payload()
        data['zones']['origin'] = 'private-marker'
        bad.append(data)
        bad.append(payload(evaluation_date='2027-02-30'))
        bad.append(payload(evaluation_date='9999-12-31', request=request(outbound_date='9999-12-31', return_date='9999-12-31')))
        bad.append(payload(age_boundaries=[age_window(changes=[{'on': '2027-04-12', 'age': 37}])]))
        bad.append(payload(age_boundaries=[age_window(traveler_ref='not-in-party')]))
        bad.append(payload(horizons={'outbound': {'first': '2027-04-20', 'last': '2027-04-10'}}))
        for offset in ('Z', '+24:00', '-00:00', 'private-marker'):
            route = path()
            route['outbound'][0]['departure']['offset'] = offset
            bad.append(payload(paths=[route]))
        for data in bad:
            with self.subTest(data=data), self.assertRaises(DateError) as caught:
                expand(data)
            self.assertNotIn('private-marker', str(caught.exception))

    @unittest.skipUnless(sys.version_info >= (3, 12), 'local engine requires 3.12')
    def test_real_cli_fixed_flexible_dst_age_change_and_invalid_input(self):
        def invoke(data, expected_code=0):
            envelope = {'schema': 'flights/v1', 'request_id': 'date-case', 'operation': 'dates',
                        'run_id': 'date-run', 'revision': 1, 'payload': data}
            completed = subprocess.run([str(ROOT / 'bin/flights'), 'local'], input=json.dumps(envelope),
                                       text=True, capture_output=True, cwd=ROOT)
            self.assertEqual(completed.returncode, expected_code, completed.stderr + completed.stdout)
            return json.loads(completed.stdout)

        fixed = invoke(payload(request=request(date_mode='exact'), paths=[path(arrival_day=1)]))
        self.assertEqual(fixed['authority'], 'local-only')
        self.assertEqual(fixed['result']['candidates'][0]['nights'], 6)
        self.assertEqual(len(invoke(payload())['result']['seeds']), 21)
        spring = request(outbound_date='2027-03-28', return_date='2027-04-04', date_mode='exact')
        response = invoke(payload(request=spring, paths=[path(arrival_time='18:00')]))
        self.assertEqual(response['result']['candidates'][0]['journeys']['outbound'][0]['arrival']['offset'], '+02:00')
        windows = [age_window(changes=[{'on': '2027-04-12', 'age': 36}])]
        changing = invoke(payload(request=request(party=[{'traveler_ref': 'adult-a', 'age_outbound': 35,
                                                         'age_return': 36}]), age_boundaries=windows))
        self.assertEqual(changing['result']['candidates'][-1]['party'][0]['age_outbound'], 36)
        missing_age = invoke(payload(age_boundaries=[]))
        self.assertEqual(missing_age['status'], 'needs_input')
        self.assertIsNone(missing_age['result']['candidates'][0]['party'][0]['age_outbound'])
        invalid = payload()
        invalid['request']['name'] = 'private-marker'
        blocked = invoke(invalid, 2)
        self.assertEqual(blocked['status'], 'blocked')
        self.assertNotIn('result', blocked)
        self.assertNotIn('private-marker', json.dumps(blocked))


if __name__ == '__main__':
    unittest.main()
