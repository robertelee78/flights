"""Synthetic class joins; no identities, accounts, browser, storage or live reads."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import unittest

from flights import awards, class_evidence, quotes, ranking, ticket_prices
from test_boundary import sample as independent_sample
from test_rest import sample as rest_sample
from test_seats import family
from test_ticket_prices import offer
from test_transfer import sample as protected_sample


NOW = 2_000_000_000


def _packet(template, path, ticket, party, now):
    data = deepcopy(template)
    source = deepcopy(template['layout'])
    context = data['layout']['context']
    context.update(ticket=ticket['id'], party=[member['traveler_ref'] for member in party])
    refs = ticket['segments']
    segments = [segment for segment in path if segment['id'] in refs]
    for key in ('products', 'flight_revisions', 'equipment_revisions'):
        context[key] = {ref: source['context'][key]['leg'] for ref in refs}
    data['layout'].update(segments=deepcopy(segments), journey=list(refs), now=now, observations=[])
    data.update(directions={ref: 'outbound' for ref in refs}, rules={}, rights={})
    for segment in segments:
        ref = segment['id']
        def adapt(fact):
            value = deepcopy(fact)
            value.update(id=ref + '-' + fact['id'], segment=ref, observed_at=now-5)
            value['scope'].update(segments=[ref], travel_date=segment['date'])
            if value['scope']['ticket'] is not None:
                value['scope'].update(ticket=ticket['id'], party=context['party'])
            return value
        data['layout']['observations'].extend(adapt(fact) for fact in source['observations'])
        data['rights'][ref] = [adapt(fact) for fact in template['rights']['leg']]
        for right in data['rights'][ref]:
            right['scope'].update(party=context['party'])
            if right['kind'] == 'seat_rights':
                for seat in right['value']['seats'].values():
                    seat.update(status='included', amount_minor=0, fee_id=None)
        data['rules'][ref] = dict(template['rules']['leg'], date=segment['date'],
                                  ages={member['traveler_ref']: member['ages'][segment['date']] for member in party},
                                  observed_at=now-10, valid_until=now+2000)
    return data


def _event(segment, side):
    return dict(segment=segment['id'], flight_revision='flight-1', travel_date=segment['date'],
                airport=segment['destination' if side == 'arrival' else 'origin'],
                at=segment[side], zone='Europe/Berlin')


def _check(label, first, onward, owners, party, date_pair, now):
    independent = label == 'same_day_independent'
    data = independent_sample() if independent else protected_sample()
    key = 'boundary' if independent else 'transfer'
    event = data[key]
    event.update(id='boundary-' + first['id'], direction='outbound', date_pair=list(date_pair),
                 arrival=_event(first, 'arrival'), departure=_event(onward, 'departure'))
    if independent:
        event.update(arrival_ticket=owners[first['id']], departure_ticket=owners[onward['id']])
    else:
        event['ticket'] = owners[first['id']]
        # A published minimum is necessary for a known buffer, not a heuristic.
        data['evidence']['minimum_minutes'] = dict(deepcopy(data['evidence']['protection']),
                                                  value=120, unit='minutes', source_kind='airport')
        data['evidence']['checked_bag_destination']['value'] = 'VIE'
    for field, fact in data['evidence'].items():
        side = field.split('_', 1)[0] if field in {
            'arrival_terminal', 'departure_terminal', 'arrival_operator', 'departure_operator'} else None
        sides = [side] if side else ['arrival', 'departure']
        events = [event[name] for name in sides]
        scope = dict(segments=[item['segment'] for item in events],
                     party=[member['traveler_ref'] for member in party], market='US', access='public',
                     travel_date=events[0]['travel_date'],
                     flight_revisions={item['segment']: 'flight-1' for item in events})
        if independent:
            scope.update(boundary=event['id'], direction='outbound',
                         tickets=[event[name + '_ticket'] for name in sides])
        else:
            scope['ticket'] = event['ticket']
        fact.update(scope=scope, observed_at=now-20, valid_until=now+1800)
        if field.endswith('_operator'):
            fact['value'] = 'XX'
    return {key: event, 'evidence': data['evidence']}


def verified_case(boundaries=()):
    """Return the seven normalize arguments, with real two-traveler evidence.

    Optional ordered protected/independent labels create up to two connections.
    Returned objects are independent and may be changed by integration tests.
    """
    template = family()
    raw_intent = template.pop('intent')
    raw_intent['request']['party'] = [member for member in raw_intent['request']['party']
                                      if member['traveler_ref'] in ('adult1', 'child1')]
    raw_intent['request']['seating_relationships'] = [raw_intent['request']['seating_relationships'][0]]
    raw_intent['request']['constraints'] = [dict(id='pairs', field='seat_groups', value=['adult_child_pairs'],
                                                 scope={'kind': 'trip'}, direction='both', strength='preference')]
    initial = deepcopy(template['layout']['segments'][0])
    initial['id'] = 'leg0'
    count = len(boundaries) + 1
    airports = ['BOS'] + (['FRA', 'ZRH'][:len(boundaries)]) + ['VIE']
    initial.update(origin=airports[0], destination=airports[1])
    path = [initial]
    for index in range(1, count):
        departure = datetime.fromisoformat(path[-1]['arrival']) + timedelta(minutes=150)
        arrival = departure + timedelta(minutes=60)
        path.append(dict(initial, id='leg' + str(index), origin=airports[index], destination=airports[index+1],
                         departure=departure.isoformat(timespec='minutes'), arrival=arrival.isoformat(timespec='minutes'),
                         date=departure.date().isoformat(),
                         operating='XX' + str(101+index), marketed=['YY' + str(201+index)]))
    directions = {'outbound': path}
    days = {segment['date'] for segment in path}
    party = [dict(traveler_ref='adult1', kind='adult', ages={day: 35 for day in days}),
             dict(traveler_ref='child1', kind='child', ages={day: 7 for day in days})]
    groups = [[]]
    for index, segment in enumerate(path):
        if index and 'independent' in boundaries[index-1]:
            groups.append([])
        groups[-1].append(segment['id'])
    tickets = [dict(id='ticket-' + str(index), segments=refs, shape='one_way', slices=[list(refs)])
               for index, refs in enumerate(groups)]
    design = dict(id='design-synthetic', tickets=tickets, boundaries={'outbound': list(boundaries)},
                  state='conditional', reasons=[])
    payload = dict(market='US', tickets=[])
    for index, ticket in enumerate(tickets):
        value = offer(directions, party, ticket, 100000 + index*10000)
        value.update(seller='YY', observed_at=NOW, valid_until=NOW+3000)
        payload['tickets'].append(value)
    price = ticket_prices.evaluate(directions, party, design, payload, NOW)
    owners = {ref: ticket['id'] for ticket in tickets for ref in ticket['segments']}
    evidence = dict(revision=1, seats=[_packet(template, path, ticket, party, NOW) for ticket in tickets],
                    boundaries=[dict(direction='outbound', index=index,
                                     check=_check(label, path[index], path[index+1], owners, party, [initial['date']], NOW))
                                for index, label in enumerate(boundaries)],
                    regions={airport: 'europe' for airport in airports[1:-1]})
    for item, label in zip(evidence['boundaries'], boundaries):
        if label == 'protected':
            first = path[item['index']]
            portions = [segment for segment in path if owners[segment['id']] == owners[first['id']]]
            item['check']['evidence']['checked_bag_destination']['value'] = portions[-1]['destination']
    return directions, party, design, price, raw_intent, evidence, NOW


def overnight_case(mixed_boundary=False):
    """An intentional night, optionally after a separate same-day boundary."""
    args = list(verified_case(('same_day_independent', 'same_day_independent') if mixed_boundary
                              else ('same_day_independent',)))
    directions, party, design, _, raw_intent, evidence, now = args
    path = directions['outbound']
    index = len(path)-2
    first, onward = path[index:index+2]
    departure = datetime.fromisoformat(first['arrival']).replace(hour=10, minute=0) + timedelta(days=1)
    onward.update(departure=departure.isoformat(timespec='minutes'),
                  arrival=(departure+timedelta(hours=1)).isoformat(timespec='minutes'),
                   date=departure.date().isoformat())
    for member in party:
        member['ages'][onward['date']] = next(iter(member['ages'].values()))
    design['boundaries']['outbound'][index] = 'overnight_independent'
    data = rest_sample(now)
    data.update(arrival=_event(first, 'arrival'), departure=_event(onward, 'departure'),
                party=[member['traveler_ref'] for member in party], child_ages=[7], bags=4,
                restraints=1, currency='USD', minimum_minutes=480,
                preferred=['HotelA', 'Large'])
    room = deepcopy(data['options'][-1])
    room.update(night=first['arrival'][:10], guests=2, child_ages=[7],
                available_at=first['arrival'][:10]+'T00:00+02:00',
                last_checkin=first['arrival'][:10]+'T23:59+02:00',
                checkout_by=onward['date']+'T11:00+02:00')
    for value in (room['hotel'], room['to_hotel']['quote'], room['to_airport']['quote']):
        value['currency'] = 'USD'
    data['options'] = [room]
    evidence['boundaries'][index]['check'] = data
    template = family()
    template.pop('intent')
    evidence['seats'] = [_packet(template, path, ticket, party, now) for ticket in design['tickets']]
    payload = dict(market='US', tickets=[])
    for position, ticket in enumerate(design['tickets']):
        value = offer(directions, party, ticket, 100000+position*10000)
        value.update(seller='YY', observed_at=now, valid_until=now+3000)
        payload['tickets'].append(value)
    args[3] = ticket_prices.evaluate(directions, party, design, payload, now)
    return args


class ClassEvidenceTests(unittest.TestCase):
    def test_real_two_traveler_business_fit_is_eligible_and_pure(self):
        args = verified_case()
        before = deepcopy(args)
        row = class_evidence.normalize(*args)
        self.assertEqual((row['state'], row['fit'], row['adult_access']),
                         ('eligible', 'fit-verified', 'verified'))
        self.assertTrue(row['family'])
        self.assertEqual(row['payment_basis'], 'cash')
        self.assertEqual(row['total_minor'], 100000)
        self.assertEqual(row['cash_totals'], [dict(unit='USD', total=100000, complete=True,
                                                  known_subtotal=100000, tickets=['ticket-0'])])
        self.assertEqual(row['boundaries'], {'outbound': []})
        self.assertEqual(row['recovery'], 'protected')
        self.assertEqual(args, before)
        self.assertEqual(json.loads(json.dumps(row)), row)
        self.assertTrue(any('adult child pairs' in value for value in row['seat_summary']))
        self.assertFalse(any('adult1' in value or 'child1' in value for value in row['seat_summary'] + row['comfort_reasons']))
        row['tickets'][0]['lines'].append({})
        self.assertEqual(args, before)

    def test_protected_and_independent_checks_have_distinct_real_burdens(self):
        protected = class_evidence.normalize(*verified_case(('protected',)))
        independent = class_evidence.normalize(*verified_case(('same_day_independent',)))
        self.assertEqual((protected['state'], independent['state']), ('eligible', 'eligible'))
        self.assertEqual(protected['buffer_minutes'], 30)
        self.assertEqual(independent['buffer_minutes'], 45)
        self.assertEqual((protected['bag_steps'], independent['bag_steps']), (0, 2))
        self.assertEqual((protected['recovery'], independent['recovery']), ('protected', 'independent'))
        self.assertEqual(independent['transfers'][0]['decision'], 'confirmed')
        self.assertFalse(independent['transfers'][0]['protected'])

    def test_two_connections_preserve_order_and_each_boundary_scope(self):
        args = verified_case(('protected', 'same_day_independent'))
        row = class_evidence.normalize(*args)
        self.assertEqual(row['state'], 'eligible')
        self.assertEqual(row['stops'], [2])
        self.assertEqual(row['boundaries']['outbound'], ['protected', 'same_day_independent'])
        self.assertEqual([item['index'] for item in row['transfers']], [0, 1])
        args[5]['boundaries'][1]['check']['boundary']['arrival']['segment'] = 'leg0'
        with self.assertRaises(ranking.RankingError):
            class_evidence.normalize(*args)

    def test_unverified_seating_and_missing_boundaries_cannot_be_promoted(self):
        args = verified_case(('same_day_independent',))
        args[5].update(seats=[], boundaries=[])
        row = class_evidence.normalize(*args)
        self.assertEqual((row['state'], row['adult_access']), ('conditional', 'unknown'))
        self.assertEqual((row['current_until'], row['compare_until']), (0, 0))
        self.assertIsNone(row['bag_steps'])
        self.assertIn('same_day_independent-evidence-missing', row['reasons'])
        args[5]['eligible'] = True
        with self.assertRaises(quotes.QuoteError):
            class_evidence.normalize(*args)

    def test_price_changes_and_evidence_revisions_do_not_change_offer_identity(self):
        args = verified_case()
        before = class_evidence.normalize(*args)
        price = args[3]
        price['tickets'][0].update(base_minor=99999, total_minor=99999)
        args[5]['revision'] = 2
        after = class_evidence.normalize(*args)
        self.assertEqual(before['id'], after['id'])
        self.assertEqual(after['revision'], 2)
        self.assertEqual(after['total_minor'], 99999)
        price['tickets'][0]['booking_path'] = 'another_offer'
        self.assertNotEqual(after['id'], class_evidence.normalize(*args)['id'])

    def test_ticket_payment_or_boundary_reordering_is_not_a_silent_merge(self):
        args = verified_case(('same_day_independent',))
        args[3]['tickets'].reverse()
        with self.assertRaises(ranking.RankingError):
            class_evidence.normalize(*args)
        args = verified_case(('protected', 'same_day_independent'))
        args[3]['boundaries'] = {'outbound': ['same_day_independent', 'protected']}
        with self.assertRaises(ranking.RankingError):
            class_evidence.normalize(*args)

    def test_bound_facts_cannot_be_reused_for_other_party_or_ticket(self):
        for changed in ('party', 'ticket', 'market', 'clock'):
            args = verified_case(('protected',))
            check = args[5]['boundaries'][0]['check']
            if changed == 'clock':
                check['transfer']['departure']['at'] = '2033-05-19T10:00:00+02:00'
                with self.assertRaises(ranking.RankingError):
                    class_evidence.normalize(*args)
                continue
            scope = check['evidence']['protection']['scope']
            scope[changed] = ['other'] if changed == 'party' else 'other'
            row = class_evidence.normalize(*args)
            self.assertEqual(row['state'], 'conditional')
            self.assertTrue(any('scope_mismatch' in reason for reason in row['reasons']))

    def test_actual_cabin_and_reclaim_veto_are_hard_failures(self):
        args = verified_case(('protected',))
        args[5]['boundaries'][0]['check']['evidence']['mandatory_reclaim']['value'] = True
        row = class_evidence.normalize(*args)
        self.assertEqual(row['state'], 'rejected')
        self.assertIn('mandatory_reclaim', row['reasons'])
        args = verified_case()
        args[3]['tickets'][0]['flight_evidence'][0]['cabin'] = 'economy'
        row = class_evidence.normalize(*args)
        self.assertEqual(row['state'], 'rejected')
        self.assertIn('cabin-below-business', row['reasons'])

    def test_two_clocks_are_bounded_by_oldest_seat_and_boundary_evidence(self):
        args = verified_case(('protected',))
        row = class_evidence.normalize(*args)
        self.assertEqual(row['observed_at'], NOW-20)
        self.assertEqual(row['current_until'], NOW+880)
        self.assertEqual(row['compare_until'], NOW+1800)
        args = list(args)
        args[-1] += 901
        observed = class_evidence.normalize(*args)
        self.assertEqual(observed['state'], 'eligible')
        self.assertLess(observed['current_until'], args[-1])
        self.assertGreater(observed['compare_until'], args[-1])

    def test_exact_deadline_and_whole_party_price_limit_remain_hard(self):
        args = verified_case()
        args[4]['request']['price_limit'] = dict(currency='USD', party_total_minor=99999)
        row = class_evidence.normalize(*args)
        self.assertEqual(row['state'], 'rejected')
        self.assertIn('price-limit', row['reasons'])
        args = verified_case()
        args[4]['request']['hard_bounds'] = [dict(direction='outbound', kind='arrival_before',
                                                 at='2033-05-19T05:59+02:00', zone='Europe/Vienna')]
        self.assertIn('hard-time-limit', class_evidence.normalize(*args)['reasons'])

    def test_real_overnight_costs_rest_and_independent_flag_are_preserved(self):
        for mixed in (False, True):
            args = overnight_case(mixed)
            row = class_evidence.normalize(*args)
            self.assertEqual(row['state'], 'eligible')
            self.assertEqual(row['overnight'], [True])
            self.assertEqual(row['recovery'], 'independent')
            self.assertGreaterEqual(row['rest_minutes'], 480)
            self.assertEqual(row['total_minor'], sum(ticket['total_minor'] for ticket in args[3]['tickets']) + 114000)
            selected = row['transfers'][-1]['options'][0]
            self.assertEqual(selected['costs'], dict(hotel=89000, to_hotel=12000, to_airport=13000))
            if mixed:
                self.assertEqual(row['boundaries']['outbound'], ['same_day_independent', 'overnight_independent'])

    def test_overnight_in_second_currency_is_comparable_only_in_native_units(self):
        from flights.class_ordering import order
        args = overnight_case()
        check = args[5]['boundaries'][0]['check']
        check['currency'] = 'EUR'
        room = check['options'][0]
        for charge in (room['hotel'],room['to_hotel']['quote'],room['to_airport']['quote']):
            charge['currency'] = 'EUR'
        row = class_evidence.normalize(*args)
        self.assertEqual(row['rest_currencies'], ['EUR'])
        self.assertIsNone(row['total_minor'])
        self.assertEqual({v['unit'] for v in row['cash_totals']},{'USD','EUR'})
        for horizon in order([row],NOW).values():
            self.assertEqual(horizon['frontier'],[row['id']])
            self.assertFalse(horizon['excluded'])

    def test_overnight_entry_denial_and_missing_room_prices_are_not_safe(self):
        args = overnight_case()
        args[5]['boundaries'][0]['check']['entry_allowed'] = False
        self.assertEqual(class_evidence.normalize(*args)['state'], 'rejected')
        args = overnight_case()
        args[5]['boundaries'][0]['check']['options'][0]['hotel']['total_minor'] = None
        row = class_evidence.normalize(*args)
        self.assertEqual(row['state'], 'conditional')
        self.assertIsNone(row['total_minor'])
        self.assertIsNone(row['rest_minutes'])
        self.assertFalse(row['cash_totals'][0]['complete'])

    def test_multi_currency_native_amounts_are_not_currency_gaps_or_a_scalar(self):
        args = list(verified_case(('same_day_independent',)))
        directions, party, design = args[:3]
        payload = dict(market='US', tickets=[])
        for position, ticket in enumerate(design['tickets']):
            value = offer(directions, party, ticket, 100000, 'USD' if position == 0 else 'EUR')
            value.update(seller='YY', observed_at=NOW, valid_until=NOW+3000)
            payload['tickets'].append(value)
        args[3] = ticket_prices.evaluate(directions, party, design, payload, NOW)
        for right in args[5]['seats'][1]['rights'].values():
            for fact in right:
                if fact['kind'] == 'seat_rights':
                    fact['value']['currency'] = 'EUR'
        row = class_evidence.normalize(*args)
        self.assertEqual(row['state'], 'eligible')
        self.assertEqual(row['currency'], '')
        self.assertIsNone(row['total_minor'])
        self.assertEqual([(total['unit'], total['total']) for total in row['cash_totals']],
                         [('EUR', 100000), ('USD', 100000)])

    def test_mixed_award_and_cash_preserve_program_units_and_payment_order(self):
        from test_awards import scenario
        directions, party, design, payload = scenario()
        price = awards.evaluate(directions, party, design, payload, 1900000000)
        # This fixture intentionally has no seat/transfer observations: native
        # award arithmetic remains visible without inventing family eligibility.
        raw_intent = dict(request=dict(origin='AAA', destination='CCC', outbound_date='2030-05-01',
                          trip_type='one_way', date_mode='exact',
                          anchor_kind='home_departure', point_of_sale='US', currency='USD',
                          party=[dict(traveler_ref='p1', age_outbound=35),
                                 dict(traveler_ref='p2', age_outbound=9, individually_ticketed=True)],
                          seating_relationships=[dict(adult='p1', child='p2', relationship='adjacent')],
                          required_bags=dict(checked_per_traveler=1, cabin_per_traveler=1)))
        for path in directions.values():
            for segment in path:
                hour = '08' if segment['id'] == 'long' else '12'
                segment.update(departure=segment['date']+'T'+hour+':00+00:00',
                               arrival=segment['date']+'T'+str(int(hour)+1).zfill(2)+':00+00:00',
                               stops=0, source='schedule')
        row = class_evidence.normalize(directions, party, design, price, raw_intent, dict(revision=1), 1900000000)
        self.assertEqual(row['state'], 'conditional')
        self.assertEqual(row['payment_basis'], 'mixed')
        self.assertEqual(row['payments'], price['comparison_class']['payment'])
        self.assertEqual(row['points_totals'], price['native_points_totals'])
        self.assertIsNone(row['total_minor'])

    def test_revision_must_be_explicit_and_positive(self):
        for revision in (None, 0, True, -1):
            args = verified_case()
            args[5]['revision'] = revision
            with self.assertRaises(quotes.QuoteError):
                class_evidence.normalize(*args)


if __name__ == '__main__':
    unittest.main()
