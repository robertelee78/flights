"""Synthetic supplied-only stopover comparisons; no network or private profiles."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

from flights import inventory, overnight
from test_connections import binding
from test_intent import rule
from test_inventory import offer_for
from test_layout import segment
from test_rest import sample as hotel_sample
from test_seats import family


NOW = 2000000000


def seat_packet(paths, ticket, now, cabin='business'):
    packet = family()
    packet.pop('intent')
    template = deepcopy(packet)
    selected = [(d, s) for d, path in paths.items() for s in path if s['id'] in ticket['segments']]
    refs = [s['id'] for _, s in selected]
    context = packet['layout']['context']
    context.update(ticket=ticket['id'], seller=ticket['seller'], products={r:cabin+'-flex' for r in refs},
                   flight_revisions={r:'flight-1' for r in refs}, equipment_revisions={r:'equipment-1' for r in refs})
    packet['layout'].update(now=now, journey=refs, segments=[s for _, s in selected], observations=[])
    packet.update(directions={}, rules={}, rights={})
    for plan in packet['layout']['plans']:
        plan['observed_at'] = now-60
        plan['features'] = {cabin:plan['features']['business']}
        for row in plan['geometry']['rows']:
            row['cabin'] = cabin
    for direction, physical in selected:
        ref = physical['id']
        packet['directions'][ref] = direction
        packet['rules'][ref] = dict(template['rules']['leg'], date=physical['date'], observed_at=now-30, valid_until=now+600)
        def adapt(fact):
            fact = deepcopy(fact)
            fact.update(id=ref+'-'+fact['id'], segment=ref, observed_at=now-30)
            fact['scope'].update(segments=[ref], travel_date=physical['date'])
            if fact['scope']['ticket'] is not None:
                fact['scope'].update(ticket=ticket['id'], seller=ticket['seller'], product=cabin+'-flex')
            if fact.get('kind') == 'cabin':
                fact['value'].update(cabin=cabin, first_kind='international' if cabin == 'first' else None)
            if fact.get('kind') == 'seat_map' and isinstance(fact.get('value'), dict) and 'geometry' in fact['value']:
                for row in fact['value']['geometry']['rows']:
                    row['cabin'] = cabin
            return fact
        packet['layout']['observations'].extend(adapt(f) for f in template['layout']['observations'])
        packet['rights'][ref] = [adapt(f) for f in template['rights']['leg']]
        for charge in packet['rights'][ref][1]['value']['seats'].values():
            charge.update(status='included', amount_minor=0, fee_id=None)
    return packet


def sale_for(candidate, groups, now, *, shape='directional', ref='split', cabin='first', amounts=None):
    party = ['adult1','adult2','child1','child2']
    directions = {d:[dict(id=s['id'], date=s['date'], flight=s['marketed'][0], cabin=cabin, brand='flex')
                       for s in path] for d, path in candidate['directions'].items()}
    amounts = amounts or [300000] * len(groups)
    tickets = [dict(id=ref+str(i), segments=list(group), seller='YY', kind='airline', locator='air'+str(i),
                    observed_at=now-30, confidence='confirmed', currency='USD', party=party, available=4,
                    base_minor=amount, displayed_minor=amount, taxes_included=True, required=[], fees=[], path=ref+'-path'+str(i),
                    terms=dict(change='permitted', refund='none', bags='included', boarding='priority', seats='included', restrictions='none'))
               for i, (group, amount) in enumerate(zip(groups, amounts))]
    return dict(id=ref, shape=shape, quote=dict(party=party, market='US', directions=directions, tickets=tickets),
                seats=[seat_packet(candidate['directions'], t, now, cabin) for t in tickets], connections=[])


def sample(now=NOW):
    """Fixed five destination nights, overnight outbound, continuous nonstop return."""
    requested = family()['intent']
    request = requested['request']
    request.update(trip_type='round_trip', anchor_kind='destination_arrival', outbound_date='2033-05-19',
                   return_date='2033-05-24', nights=5)
    for member in request['party']:
        member['age_return'] = member['age_outbound']
    same = segment('same')
    back = segment('back', origin='VIE', destination='BOS', date='2033-05-24', operating='XX102', marketed=['YY202'],
                   departure='2033-05-24T13:00+02:00', arrival='2033-05-24T18:00-04:00')
    graph = dict(origin='BOS', destination='VIE', outbound='2033-05-18', return_date='2033-05-24', segments=[same,back], through=[])
    raw = dict(graph=graph, party=['adult1','adult2','child1','child2'], market='US', now=now, frozen_at=now-100,
               hubs=[], sources=[dict(id='schedule',kind='schedule'),dict(id='YY',kind='airline')],
               cabin_plans=[dict(id='biz',outbound='business', **{'return':'business'})], ticket_shapes=['round_trip'], observations=[])
    receipt = inventory.evaluate(raw)
    branch = next(b for b in receipt['branches'] if b['kind'] == 'inventory')
    offer = offer_for(raw, receipt, branch)
    ticket = offer['quote']['tickets'][0]
    ticket.update(id='same-ticket', observed_at=now-30)
    raw['observations'] = [dict(branch_id=b['branch_id'], revision=1, outcome='exhausted' if b['kind']=='schedule' else 'no_match',
                                observed_at=now-30, valid_until=now+600, evidence=['synthetic'], confirmed=True,
                                pagination_end=True, party_confirmed=True, returns_complete=True) for b in receipt['branches']]
    observation = next(o for o in raw['observations'] if o['branch_id'] == branch['branch_id'])
    observation.update(outcome='exhausted', offers=[offer])
    sale_id = inventory.evaluate(raw)['sales'][0]['sale_id']
    same_paths = dict(outbound=[same], **{'return':[back]})
    evidence = {sale_id:dict(seats=[seat_packet(same_paths, ticket, now)])}
    inbound = segment('inbound', destination='LHR', date='2033-05-17', departure='2033-05-17T23:00-04:00',
                      arrival='2033-05-18T17:00+01:00')
    onward = segment('onward', origin='LHR', date='2033-05-19', departure='2033-05-19T10:00+01:00',
                     arrival='2033-05-19T13:00+02:00', operating='XX103', marketed=['YY203'])
    paths = dict(outbound=[inbound,onward], **{'return':[deepcopy(back)]})
    flights = {s['id']:dict(revision='flight-1', departure_zone='America/New_York' if s['origin']=='BOS' else
                           'Europe/London' if s['origin']=='LHR' else 'Europe/Vienna',
                           arrival_zone='America/New_York' if s['destination']=='BOS' else
                           'Europe/London' if s['destination']=='LHR' else 'Europe/Vienna') for path in paths.values() for s in path}
    hotel = hotel_sample(now)
    hotel.update(party=raw['party'], child_ages=[7,10], bags=8, currency='USD', options=[hotel['options'][-1]])
    for side, physical, airport, zone, at in [('arrival',inbound,'LHR','Europe/London',inbound['arrival']),
                                             ('departure',onward,'LHR','Europe/London',onward['departure'])]:
        hotel[side] = dict(segment=physical['id'], flight_revision='flight-1', travel_date=physical['date'], airport=airport, at=at, zone=zone)
    room = hotel['options'][0]
    room.update(night='2033-05-18', child_ages=[7,10], available_at='2033-05-18T15:00+01:00',
                last_checkin='2033-05-18T23:00+01:00', checkout_by='2033-05-19T11:00+01:00')
    for key in ('to_hotel','to_airport'):
        room[key]['bags'] = 8
        room[key]['quote']['currency'] = 'USD'
    room['hotel']['currency'] = 'USD'
    candidate = dict(id='night-first', directions=paths, flights=flights, breaks={'outbound':hotel}, sales=[])
    candidate['sales'] = [sale_for(candidate, [['inbound','onward','back']], now, shape='protected',ref='through', amounts=[950000]),
                          sale_for(candidate, [['inbound'],['onward'],['back']], now, ref='split',amounts=[200000,300000,400000]),
                          sale_for(candidate, [['inbound'],['onward','back']], now, shape='open_jaw',ref='open', amounts=[200000,620000]),
                          sale_for(candidate, [['inbound','back'],['onward']], now, shape='nested',ref='bad-nested'),
                          sale_for(candidate, [['inbound','back'],['onward']], now, shape='open_jaw',ref='longhaul',amounts=[620000,150000])]
    return dict(now=now, same_day=dict(intent=requested, searches=[dict(inventory=raw,evidence=evidence,regions={})]), candidates=[candidate])


def reprice_same_day(payload, outbound='business', returning='business'):
    item = payload['same_day']['searches'][0]
    raw, now = item['inventory'], payload['now']
    raw.update(observations=[], ticket_shapes=['directional'],
               cabin_plans=[dict(id='combination',outbound=outbound, **{'return':returning})])
    receipt = inventory.evaluate(raw)
    branch = next(b for b in receipt['branches'] if b['kind']=='inventory')
    offer = offer_for(raw, receipt, branch)
    for direction, cabin in [('outbound',outbound),('return',returning)]:
        for part in offer['quote']['directions'][direction]:
            part['cabin'] = cabin
    for i, ticket in enumerate(offer['quote']['tickets']):
        ticket.update(id='baseline'+str(i),observed_at=now-30)
    raw['observations'] = [dict(branch_id=b['branch_id'],revision=1,outcome='exhausted' if b['kind']=='schedule' else 'no_match',
                                observed_at=now-30,valid_until=now+600,evidence=['synthetic'],confirmed=True,
                                pagination_end=True,party_confirmed=True,returns_complete=True) for b in receipt['branches']]
    next(o for o in raw['observations'] if o['branch_id']==branch['branch_id']).update(outcome='exhausted',offers=[offer])
    sale = inventory.evaluate(raw)['sales'][0]['sale_id']
    physical = {s['id']:s for s in raw['graph']['segments']}
    paths = {d:[physical[p['id']] for p in parts] for d,parts in offer['quote']['directions'].items()}
    item['evidence'] = {sale:dict(seats=[seat_packet(paths,t,now,outbound if i==0 else returning)
                                       for i,t in enumerate(offer['quote']['tickets'])])}
    return item['evidence'][sale], offer


def continuous_return(payload, overnight_break=False):
    candidate = payload['candidates'][0]
    first = segment('return-in',origin='VIE',destination='LHR',date='2033-05-24',operating='XX104',marketed=['YY204'],
                    departure='2033-05-24T13:00+02:00',arrival='2033-05-24T14:00+01:00')
    back = candidate['directions']['return'][0]
    back.update(origin='LHR',departure='2033-05-24T16:30+01:00')
    candidate['directions']['return'] = [first,back]
    candidate['flights']['return-in'] = dict(revision='flight-1',departure_zone='Europe/Vienna',arrival_zone='Europe/London')
    candidate['flights']['back']['departure_zone'] = 'Europe/London'
    if overnight_break:
        back.update(date='2033-05-25',departure='2033-05-25T10:00+01:00',arrival='2033-05-25T14:00-04:00')
        hotel = deepcopy(candidate['breaks']['outbound'])
        hotel['arrival'] = dict(segment='return-in',flight_revision='flight-1',travel_date=first['date'],airport='LHR',
                               at=first['arrival'],zone='Europe/London')
        hotel['departure'] = dict(segment='back',flight_revision='flight-1',travel_date=back['date'],airport='LHR',
                                 at=back['departure'],zone='Europe/London')
        hotel['options'][0].update(night='2033-05-24',available_at='2033-05-24T15:00+01:00',
                                   last_checkin='2033-05-24T23:00+01:00',checkout_by='2033-05-25T11:00+01:00')
        candidate['breaks']['return'] = hotel
    return candidate


class Overnight(unittest.TestCase):
    def test_fixed_stay_first_parallel_business_and_real_ticket_totals(self):
        payload = sample()
        original = deepcopy(payload)
        result = overnight.evaluate(payload)
        self.assertEqual(payload, original)
        self.assertEqual(result, overnight.evaluate(json.loads(json.dumps(payload))))
        self.assertEqual(result['same_day'][0]['cabins'], ['business','business'])
        self.assertEqual(result['same_day'][0]['total_minor'],800000)
        rows = {r['sale_id']:r for r in result['options']}
        self.assertEqual([rows[k]['state'] for k in ('through','split','open','longhaul')],['eligible']*4)
        self.assertEqual([rows[k]['total_minor'] for k in ('through','split','open','longhaul')],[1064000,1014000,934000,884000])
        self.assertEqual([t['segments'] for t in rows['longhaul']['tickets']],[('inbound','back'),('onward',)])
        self.assertEqual(rows['open']['nights'],5)
        self.assertEqual(rows['open']['arrival_date'],'2033-05-19')
        self.assertEqual(rows['open']['trigger']['outbound']['reason'],'international_first_vs_same_day_business')
        self.assertEqual(rows['open']['path'][1]['segments'],['onward','back'])
        self.assertEqual(rows['open']['path'][1]['offer'],'open-path1')
        self.assertIn('no_guaranteed_onward_protection', rows['open']['disclosures'])
        self.assertEqual(rows['bad-nested']['state'],'rejected')
        self.assertIn('nested_requires_both_overnights_at_same_hub',rows['bad-nested']['reasons'])
        self.assertEqual(result['summary']['hotel_designs_evaluated'],1)
        self.assertTrue(result['coverage']['same_day']['complete'])
        self.assertFalse(result['review_verified'])

    def test_business_overnight_does_not_request_hotel_work(self):
        payload = sample()
        candidate = payload['candidates'][0]
        candidate['sales'] = [sale_for(candidate,[['inbound','onward','back']],NOW,shape='protected',cabin='business')]
        with patch('flights.overnight.rest.evaluate', side_effect=AssertionError('unnecessary hotel work')):
            result = overnight.evaluate(payload)
        self.assertEqual(result['options'][0]['state'],'suppressed')
        self.assertEqual(result['summary']['hotel_designs_evaluated'],0)

    def test_unknown_transport_preserves_airfare_not_a_combined_total(self):
        payload = sample()
        payload['candidates'][0]['breaks']['outbound']['options'][0]['to_airport']['quote']['total_minor'] = None
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['airfare_minor'],950000)
        self.assertEqual(row['costs']['hotel'],89000)
        self.assertEqual(row['costs']['to_hotel'],12000)
        self.assertIsNone(row['costs']['to_airport'])
        self.assertIsNone(row['total_minor'])
        self.assertEqual(row['state'],'conditional')

    def test_quote_reconciliation_and_fare_combinations_never_sum_leg_minima(self):
        payload = sample()
        candidate = payload['candidates'][0]
        alternative = deepcopy(candidate['sales'][2])
        alternative['id'] = 'open-flex'
        ticket = alternative['quote']['tickets'][1]
        ticket.update(base_minor=700000,displayed_minor=701000,required=['bag'],fees=[dict(
            id='bag',kind='bag',currency='USD',amount_minor=1000,quantity=1,included=False,applies_to=['onward'],locator='bag')])
        candidate['sales'].append(alternative)
        candidate['sales'][2]['quote']['tickets'][1]['displayed_minor'] = 1
        rows = {r['sale_id']:r for r in overnight.evaluate(payload)['options']}
        self.assertIsNone(rows['open']['airfare_minor'])
        self.assertIn('seller_total_changed',rows['open']['gaps'])
        self.assertEqual(rows['open-flex']['airfare_minor'],901000)
        self.assertEqual(rows['open-flex']['total_minor'],1015000)
        self.assertTrue(any(g['shape']=='directional' for g in overnight.evaluate(payload)['coverage']['gaps']))

    def test_fixed_dates_and_nights_are_not_silently_shifted(self):
        payload = sample()
        payload['same_day']['intent']['request']['nights'] = 6
        result = overnight.evaluate(payload)
        self.assertTrue(all('stay-or-return-conflict' in row['reasons'] for row in result['options']))
        self.assertEqual(result['summary']['hotel_designs_evaluated'],0)

    def test_same_day_claims_cannot_replace_raw_normalized_evidence(self):
        payload = sample()
        payload['same_day'] = dict(rows=[dict(state='eligible',cabins=['business'])])
        with self.assertRaises(overnight.OvernightError):
            overnight.evaluate(payload)
        payload = sample()
        payload['candidates'][0]['breaks']['outbound']['arrival']['flight_revision'] = 'another-flight'
        with self.assertRaises(overnight.OvernightError):
            overnight.evaluate(payload)

    def test_missing_primary_and_conditional_primary_are_distinct(self):
        payload = sample()
        item = payload['same_day']['searches'][0]
        item['evidence'] = {}
        for observation in item['inventory']['observations']:
            if 'offers' in observation:
                observation.pop('offers')
                observation['outcome'] = 'no_match'
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['trigger']['outbound']['reason'],'no_primary_same_day')
        self.assertEqual(row['state'],'eligible')
        payload = sample()
        payload['same_day']['searches'][0]['evidence'] = {}
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['trigger']['outbound']['reason'],'primary_coverage_unresolved')
        self.assertEqual(row['state'],'conditional')

    def test_closed_different_date_search_does_not_prove_same_day_absence(self):
        payload = sample()
        request = payload['same_day']['intent']['request']
        request.update(date_mode='flexible',date_window=dict(before=1,after=1))
        candidate = payload['candidates'][0]
        def later(value):
            return (datetime.fromisoformat(value)+timedelta(days=1)).isoformat(timespec='minutes')
        for path in candidate['directions'].values():
            for physical in path:
                physical.update(departure=later(physical['departure']),arrival=later(physical['arrival']))
                physical['date'] = physical['departure'][:10]
        hotel = candidate['breaks']['outbound']
        for side in ('arrival','departure'):
            event = hotel[side]
            event.update(at=later(event['at']),travel_date=candidate['directions']['outbound'][0 if side=='arrival' else 1]['date'])
        room = hotel['options'][0]
        for key in ('available_at','last_checkin','checkout_by'):
            room[key] = later(room[key])
        room['night'] = '2033-05-19'
        candidate['sales'] = [sale_for(candidate,[['inbound','onward','back']],NOW,shape='protected')]
        result = overnight.evaluate(payload)
        self.assertTrue(result['coverage']['same_day']['complete'])
        self.assertEqual(result['options'][0]['state'],'conditional')
        self.assertEqual(result['options'][0]['trigger']['outbound']['reason'],'primary_coverage_unresolved')

    def test_airline_only_paths_and_non_additive_currency(self):
        for change, gap in [(dict(path=None),'no_exact_booking_path'),(dict(kind='agency'),'not_confirmed_airline_evidence'),
                            (dict(currency='EUR'),'currency_mismatch'),(dict(observed_at=NOW-901),'airfare_not_current')]:
            with self.subTest(change=change):
                payload = sample()
                payload['candidates'][0]['sales'][0]['quote']['tickets'][0].update(change)
                row = overnight.evaluate(payload)['options'][0]
                self.assertEqual(row['state'],'conditional')
                self.assertIn(gap,row['gaps'])
                if 'currency' in change:
                    self.assertIsNone(row['airfare_minor'])
                    self.assertIsNone(row['total_minor'])

    def test_airport_entry_and_ground_impossibility_reject_without_price_invention(self):
        payload = sample()
        hotel = payload['candidates'][0]['breaks']['outbound']
        hotel['entry_allowed'] = False
        hotel['options'][0]['guests'] = 3
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'rejected')
        self.assertCountEqual(row['reasons'],['entry_denied','occupancy'])

    def test_per_direction_cabin_trigger_and_international_first_suppression(self):
        payload = sample()
        reprice_same_day(payload, returning='first')
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'eligible')
        self.assertEqual(row['trigger']['outbound']['reason'],'international_first_vs_same_day_business')
        reprice_same_day(payload, outbound='first',returning='business')
        with patch('flights.overnight.rest.evaluate',side_effect=AssertionError('same-day first needs no hotel')):
            row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'suppressed')

    def test_nested_round_trip_requires_real_overnights_on_both_sides(self):
        payload = sample()
        candidate = continuous_return(payload,overnight_break=True)
        candidate['sales'] = [sale_for(candidate,[['inbound','back'],['onward','return-in']],NOW,shape='nested'),
                              sale_for(candidate,[['inbound','back'],['onward'],['return-in']],NOW,shape='open_jaw',ref='outer'),
                              sale_for(candidate,[['inbound'],['onward','return-in'],['back']],NOW,shape='open_jaw',ref='inner')]
        result = overnight.evaluate(payload)
        self.assertEqual([r['state'] for r in result['options']],['eligible']*3)
        self.assertEqual([t['segments'] for t in result['options'][1]['tickets']],
                         [('inbound','back'),('onward',),('return-in',)])
        row = result['options'][0]
        self.assertEqual(row['state'],'eligible')
        self.assertEqual(row['nights'],5)
        self.assertEqual(row['ground_and_hotel_minor'],228000)
        self.assertEqual(row['airfare_minor'],600000)
        self.assertEqual(len(row['rest']),2)
        self.assertEqual(set(row['trigger']),{'outbound','return'})

    def test_return_only_open_jaw_preserves_both_long_haul_orientations(self):
        payload = sample()
        candidate = continuous_return(payload,overnight_break=True)
        direct = deepcopy(payload['same_day']['searches'][0]['inventory']['graph']['segments'][0])
        candidate['directions']['outbound'] = [direct]
        candidate['breaks'].pop('outbound')
        candidate['flights'].pop('inbound')
        candidate['flights'].pop('onward')
        candidate['flights']['same'] = dict(revision='flight-1',departure_zone='America/New_York',arrival_zone='Europe/Vienna')
        candidate['sales'] = [sale_for(candidate,[['same','return-in'],['back']],NOW,shape='open_jaw',ref='first'),
                              sale_for(candidate,[['same','back'],['return-in']],NOW,shape='open_jaw',ref='last')]
        result = overnight.evaluate(payload)
        self.assertEqual([r['state'] for r in result['options']],['eligible']*2)
        self.assertEqual([t['segments'] for t in result['options'][1]['tickets']],[('same','back'),('return-in',)])

    def test_zero_connection_cap_and_fake_preceding_hotel_night_are_rejected(self):
        payload = sample()
        payload['same_day']['intent']['policy'] = dict(revision='nonstop',rules=[rule('max_connections',0)])
        result = overnight.evaluate(payload)
        self.assertTrue(all('extra_connection' in r['reasons'] for r in result['options']))
        self.assertEqual(result['summary']['hotel_designs_evaluated'],0)
        payload = sample()
        candidate = payload['candidates'][0]
        inbound, onward = candidate['directions']['outbound']
        inbound.update(date='2033-05-18',departure='2033-05-18T19:00-04:00',arrival='2033-05-19T08:00+01:00')
        onward.update(departure='2033-05-19T22:00+01:00',arrival='2033-05-19T23:30+02:00')
        hotel = candidate['breaks']['outbound']
        hotel['arrival'].update(travel_date=inbound['date'],at=inbound['arrival'])
        hotel['departure']['at'] = onward['departure']
        hotel['options'][0].update(last_checkin='2033-05-19T12:00+01:00',checkout_by='2033-05-19T23:00+01:00')
        candidate['sales'] = [sale_for(candidate,[['inbound','onward','back']],NOW,shape='protected')]
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'rejected')
        self.assertIn('not_overnight_break',row['reasons'])
        self.assertFalse(row['hotel_work'])

    def test_continuous_return_is_one_protected_ticket_and_reclaim_still_vetoes(self):
        payload = sample()
        candidate = continuous_return(payload)
        sale = sale_for(candidate,[['inbound'],['onward'],['return-in','back']],NOW)
        candidate['sales'] = [sale]
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'conditional')
        self.assertIn('continuous_connection_evidence_missing',row['gaps'])
        data = dict(intent=payload['same_day']['intent'],flights=candidate['flights'],
                    routes=dict(origin='BOS',destination='VIE',outbound='2033-05-17',return_date='2033-05-24',
                                segments=[s for path in candidate['directions'].values() for s in path]),
                    evaluated_at=datetime.fromtimestamp(NOW,timezone.utc).isoformat())
        connection = binding(data,('return-in','back'),'return')
        connection['ticket'] = sale['quote']['tickets'][2]['id']
        for fact in connection['evidence'].values():
            fact['scope'].update(ticket=connection['ticket'],party=sale['quote']['party'])
        sale['connections'] = [connection]
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'eligible')
        self.assertEqual(row['transfers'][0]['layover_minutes'],150)
        connection['evidence']['mandatory_reclaim']['value'] = True
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'rejected')
        self.assertIn('mandatory_reclaim',row['reasons'])
        sale['quote']['tickets'][2]['segments'] = ['return-in']
        sale['quote']['tickets'].append(dict(sale['quote']['tickets'][2],id='illegal',segments=['back']))
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'rejected')
        self.assertIn('invalid_ticket_partition',row['reasons'])

    def test_first_exception_is_independent_of_last_resort_and_never_policy(self):
        payload = sample()
        candidate = payload['candidates'][0]
        payload['same_day']['intent']['policy'] = dict(revision='night-policy',rules=[
            rule('overnight','never',airport='LHR',scope='airport')])
        with patch('flights.overnight.rest.evaluate',side_effect=AssertionError('overnight prohibited')):
            row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'suppressed')
        self.assertEqual(row['trigger']['outbound']['reason'],'overnight_not_permitted')
        payload['same_day']['intent']['policy']['rules'] = [rule('fallback_tier','last_resort',airport='LHR',scope='airport')]
        self.assertEqual(overnight.evaluate(payload)['options'][0]['state'],'eligible')

    def test_last_resort_same_day_remains_alongside_ordinary_overnight(self):
        payload = sample()
        payload['same_day']['intent']['policy'] = dict(revision='fallback-policy',rules=[
            rule('fallback_tier','last_resort',airport='LHR',scope='airport')])
        raw = payload['same_day']['searches'][0]['inventory']
        first = raw['graph']['segments'][0]
        first.update(destination='LHR',arrival='2033-05-19T06:30+01:00')
        onward = segment('same-end',origin='LHR',date='2033-05-19',operating='XX105',marketed=['YY205'],
                         departure='2033-05-19T09:00+01:00',arrival='2033-05-19T12:00+02:00')
        raw['graph']['segments'].append(onward)
        raw['hubs'] = ['LHR']
        extra, offer = reprice_same_day(payload)
        flights = dict(same=dict(revision='flight-1',departure_zone='America/New_York',arrival_zone='Europe/London'),
                       **{'same-end':dict(revision='flight-1',departure_zone='Europe/London',arrival_zone='Europe/Vienna')})
        data = dict(intent=payload['same_day']['intent'],flights=flights,routes=raw['graph'],
                    evaluated_at=datetime.fromtimestamp(NOW,timezone.utc).isoformat())
        pair = binding(data,('same','same-end'))
        pair['ticket'] = offer['quote']['tickets'][0]['id']
        for fact in pair['evidence'].values():
            fact['scope'].update(ticket=pair['ticket'],party=raw['party'])
        extra['connections'] = dict(flights=flights,connections=[pair])
        candidate = payload['candidates'][0]
        candidate['sales'] = [sale_for(candidate,[['inbound','onward','back']],NOW,shape='protected',cabin='business')]
        result = overnight.evaluate(payload)
        self.assertEqual(result['same_day'][0]['state'],'eligible')
        self.assertEqual(result['same_day'][0]['fallback'],[True,False])
        self.assertEqual(result['options'][0]['state'],'eligible')
        self.assertEqual(result['options'][0]['trigger']['outbound']['reason'],'no_primary_same_day')

    def test_one_way_does_not_invent_a_return_partition(self):
        payload = sample()
        request = payload['same_day']['intent']['request']
        request.update(trip_type='one_way')
        request.pop('return_date')
        request.pop('nights')
        item = payload['same_day']['searches'][0]
        raw = item['inventory']
        raw['graph'].update(return_date=None,segments=raw['graph']['segments'][:1])
        raw['cabin_plans'] = [dict(id='biz',outbound='business')]
        raw['ticket_shapes'] = ['directional']
        raw['observations'] = []
        receipt = inventory.evaluate(raw)
        branch = next(b for b in receipt['branches'] if b['kind']=='inventory')
        offer = offer_for(raw,receipt,branch)
        offer['quote']['tickets'][0].update(id='oneway',observed_at=NOW-30)
        raw['observations'] = [dict(branch_id=b['branch_id'],revision=1,outcome='exhausted' if b['kind']=='schedule' else 'no_match',
                                    observed_at=NOW-30,valid_until=NOW+600,evidence=['synthetic'],confirmed=True,
                                    pagination_end=True,party_confirmed=True,returns_complete=True) for b in receipt['branches']]
        next(o for o in raw['observations'] if o['branch_id']==branch['branch_id']).update(outcome='exhausted',offers=[offer])
        sale = inventory.evaluate(raw)['sales'][0]['sale_id']
        paths = dict(outbound=raw['graph']['segments'])
        item['evidence'] = {sale:dict(seats=[seat_packet(paths,offer['quote']['tickets'][0],NOW)])}
        candidate = payload['candidates'][0]
        candidate['directions'].pop('return')
        candidate['flights'].pop('back')
        candidate['sales'] = [sale_for(candidate,[['inbound'],['onward']],NOW)]
        result = overnight.evaluate(payload)
        self.assertEqual(result['options'][0]['state'],'eligible')
        self.assertIsNone(result['options'][0]['nights'])
        self.assertEqual({g['shape'] for g in result['coverage']['gaps']},{'protected'})

    def test_exact_departure_anchor_and_combined_budget_are_hard_limits(self):
        payload = sample()
        request = payload['same_day']['intent']['request']
        request.update(anchor_kind='home_departure',outbound_date='2033-05-18')
        row = overnight.evaluate(payload)['options'][0]
        self.assertEqual(row['state'],'rejected')
        self.assertIn('outside-date-window',row['reasons'])
        payload = sample()
        payload['same_day']['intent']['request']['price_limit'] = dict(currency='USD',party_total_minor=1000000)
        rows = {r['sale_id']:r for r in overnight.evaluate(payload)['options']}
        self.assertIn('price_limit',rows['through']['reasons'])
        self.assertEqual(rows['open']['state'],'eligible')

    def test_malformed_inputs_fail_with_sanitized_error(self):
        for mutation in (lambda p:p.update(now=True),lambda p:p.update(extra='not-accepted'),
                         lambda p:p['candidates'][0]['sales'][0]['quote']['tickets'][0].update(base_minor=-1)):
            payload = sample()
            mutation(payload)
            with self.assertRaises(overnight.OvernightError):
                overnight.evaluate(payload)
