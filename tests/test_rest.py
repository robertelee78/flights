import copy
import json
from pathlib import Path
import subprocess
import time
import unittest

from flights.rest import evaluate, RestError


def sample(now):
    def price(kind, key, amount):
        return dict(kind=kind, locator=key, observed_at=now-30, valid_until=now+600,
                    currency='GBP', total_minor=amount, confidence='confirmed', fees_included=True)

    def flight(segment, at):
        return dict(segment=segment, flight_revision='rev1', travel_date=at[:10], airport='AAA', at=at, zone='Europe/London')

    def ride(key, amount):
        return dict(mode='van', operating=True, capacity=6, bags=5, restraints=2, minutes=[25,40],
                    quote=price('ground',key,amount))

    room = dict(property='HotelA', category='Large', suite=True, room_count=1, night='2028-02-10', available=True, guests=4,
                child_ages=[5,10], beds_ok=True, available_at='2028-02-10T15:00+00:00',
                last_checkin='2028-02-10T23:00+00:00', checkout_by='2028-02-11T11:00+00:00',
                cancellation='nonrefundable', hotel=price('hotel','suite',89000),
                to_hotel=ride('out',12000), to_airport=ride('back',13000))
    return dict(arrival=flight('inbound','2028-02-10T17:00+00:00'), departure=flight('onward','2028-02-11T10:00+00:00'),
                party=['one','two','three','four'], child_ages=[10,5], bags=4, restraints=2,
                market='US', currency='GBP', entry_allowed=True, overnight_essentials=True, baggage='collect',
                minimum_minutes=480, minutes=dict(deplane=15, entry=[20,45], baggage=20, hotel_pickup=10,
                  checkin=10, checkout=10, airport_pickup=5, airport_target=120, checkin_cutoff=60,
                  bag_cutoff=90, security_walk=45), preferred=['HotelA','Small'], approved_properties=['HotelB'],
                allowed_modes=['van','large_suv'], suite_required=True,
                options=[dict(copy.deepcopy(room), category='Small', guests=3),
                         dict(copy.deepcopy(room), property='HotelB'), room])


class Rest(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.data = sample(self.now)
        self.room = self.data['options'][-1]

    def one(self):
        return evaluate(dict(self.data, options=[self.room]), now=self.now)['options'][0]

    def test_alternate_suite_beats_other_hotel_and_accounts_for_every_buffer(self):
        envelope = dict(schema='flights/v1', operation='rest', payload=self.data, request_id='r', run_id='overnight', revision=1)
        cli = Path(__file__).resolve().parents[1]/'bin/flights'
        output = json.loads(subprocess.check_output([cli,'local'],input=json.dumps(envelope),text=True))['result']
        rows = output['options']
        self.assertEqual(output['selected'], 0)
        self.assertEqual([(r['property'],r['category']) for r in rows],
                         [('HotelA','Large'),('HotelB','Large'),('HotelA','Small')])
        self.assertEqual(rows[2]['reasons'], ['occupancy'])
        self.assertEqual(rows[0]['ground_and_hotel_minor'], 114000)
        self.assertEqual(rows[0]['timeline']['conservative'],
                         dict(room_access='2028-02-10T19:20+00:00', leave_room='2028-02-11T06:50+00:00',
                              airport_lead=135, usable_minutes=690, late=False))
        self.assertEqual(rows[0]['timeline']['optimistic']['usable_minutes'], 745)
        self.assertFalse(output['air_included'])

    def test_never_turn_estimated_omitted_or_expired_ride_into_free_transport(self):
        price = self.room['to_airport']['quote']
        for changes in [dict(total_minor=None), dict(confidence='inferred'), dict(valid_until=self.now),
                        dict(currency='USD'), dict(fees_included=False), dict(observed_at=self.now+1),
                        dict(observed_at=self.now-900)]:
            with self.subTest(changes=changes):
                self.room['to_airport']['quote'] = {**price, **changes}
                row = self.one()
                self.assertIsNone(row['ground_and_hotel_minor'])
                self.assertEqual(row['state'],'conditional')
                self.assertEqual(row['costs']['to_hotel'],12000)
        self.room['to_airport']['quote'] = dict(price, total_minor=0, kind='manual')
        self.assertEqual(self.one()['ground_and_hotel_minor'],101000)

    def test_airport_late_and_impossible_connections(self):
        self.data['departure']['airport'] = 'BBB'
        self.data['arrival']['at'] = '2028-02-10T22:00+00:00'
        self.data['departure']['at'] = '2028-02-11T02:00+00:00'
        self.data['entry_allowed'] = False
        self.room['to_airport']['restraints'] = 1
        row = self.one()
        self.assertEqual(row['state'],'rejected')
        self.assertEqual(set(row['reasons']),{'airport_change','late_for_checkin','no_usable_rest','entry_denied','to_airport_restraints'})
        self.assertLess(row['timeline']['conservative']['usable_minutes'], 0)

    def test_minimum_missing_times_and_party_restrictions(self):
        self.data['minimum_minutes'] = 690
        self.assertEqual(self.one()['state'], 'verified')
        self.data['minimum_minutes'] += 1
        self.assertIn('below_minimum_rest',self.one()['reasons'])
        self.data['minutes']['entry'] = None
        self.data['baggage'] = 'unknown'
        self.room['property'] = 'unapproved'
        row = self.one()
        self.assertEqual(row['state'],'conditional')
        self.assertIsNone(row['timeline'])
        self.assertCountEqual(row['gaps'],['timing_unknown','bag_disposition_unknown','property_requires_approval'])
        self.room['child_ages'] = [5,9]
        self.room['room_count'] = 2
        self.assertCountEqual(self.one()['reasons'], ['occupancy','not_one_room'])
        self.data['minutes']['entry'] = [90,45]
        with self.assertRaises(RestError):
            self.one()

    def test_after_midnight_needs_the_actual_night_and_confirmed_late_access(self):
        self.data['arrival'].update(at='2028-02-11T00:15+00:00', travel_date='2028-02-10')
        self.data['minimum_minutes'] = 180
        self.assertIn('late_for_checkin', self.one()['reasons'])
        self.room['last_checkin'] = '2028-02-11T03:00+00:00'
        self.assertEqual(self.one()['state'], 'verified')
        self.room['night'] = '2028-02-11'
        self.assertEqual(self.one()['state'], 'rejected')

    def test_day_room_is_not_an_overnight_and_noon_is_not_following_morning(self):
        self.data['arrival'].update(at='2028-02-11T08:00+00:00', travel_date='2028-02-10')
        self.data['departure']['at'] = '2028-02-11T22:00+00:00'
        self.room.update(last_checkin='2028-02-11T12:00+00:00', checkout_by='2028-02-11T23:00+00:00')
        row = self.one()
        self.assertEqual(row['state'], 'rejected')
        self.assertIn('not_overnight_break', row['reasons'])
        self.assertGreater(row['timeline']['conservative']['usable_minutes'], self.data['minimum_minutes'])
        self.data['arrival']['at'] = '2028-02-11T00:15+00:00'
        self.data['minimum_minutes'] = 180
        self.data['departure']['at'] = '2028-02-11T12:00+00:00'
        self.assertIn('not_overnight_break', self.one()['reasons'])
        self.data['departure']['at'] = '2028-02-11T11:59+00:00'
        self.assertEqual(self.one()['state'], 'verified')

    def test_unknown_preference_and_ignored_fields_cannot_be_promoted_or_echoed(self):
        self.room['child_ages'] = None
        result = evaluate(self.data, now=self.now)
        self.assertTrue(result['pending_preference'])
        self.assertIsNone(result['selected'])
        self.room['guests'] = 'not-a-count'
        with self.assertRaises(RestError):
            self.one()
        self.room['guests'] = 4
        self.data['allowed_modes'].append('walk')
        self.room['to_hotel'].update(mode='walk', restraints={'invalid': True})
        with self.assertRaises(RestError):
            self.one()

    def test_daylight_saving_uses_real_elapsed_time(self):
        self.data['arrival'].update(at='2028-03-25T17:00+00:00', travel_date='2028-03-25')
        self.data['departure'].update(at='2028-03-26T10:00+01:00', travel_date='2028-03-26')
        self.room.update(night='2028-03-25', available_at='2028-03-25T15:00+00:00',
                         last_checkin='2028-03-25T23:00+00:00', checkout_by='2028-03-26T11:00+01:00')
        self.assertEqual(self.one()['timeline']['conservative']['usable_minutes'],630)
        self.data['departure']['at']='2028-03-26T10:00+00:00'
        with self.assertRaises(RestError):
            self.one()
