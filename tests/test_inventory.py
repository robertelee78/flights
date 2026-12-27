from copy import deepcopy
import json
import unittest

from flights.inventory import InventoryError, evaluate, sale_identity
from flights.ledger import _identity as ledger_identity
from test_routes import graph, leg


NOW = 1800000000


def scope():
    # The #23 fixture remains the common physical graph, including its YY107 alias.
    return dict(graph=graph(), party=['p1', 'p2', 'p3', 'p4'], market='US',
                now=NOW, frozen_at=NOW - 100, hubs=['FRA', 'JFK', 'AMS'],
                sources=[dict(id='timetable', kind='schedule'), dict(id='lead', kind='discovery'),
                         dict(id='XX', kind='airline'), dict(id='YY', kind='airline')],
                cabin_plans=[dict(id='business', outbound='business', **{'return': 'business'})],
                ticket_shapes=['round_trip', 'directional'], observations=[])


def observation(branch, outcome='no_match', **changes):
    return dict(branch_id=branch['branch_id'], revision=1, outcome=outcome,
                observed_at=NOW - 10, valid_until=NOW + 600, evidence=['obs1'], confirmed=True,
                pagination_end=True, party_confirmed=True, returns_complete=True, **changes)


def complete(value):
    receipt = evaluate(value)
    value['observations'] = [observation(b, 'exhausted' if b['kind'] == 'schedule' else 'no_match')
                             for b in receipt['branches']]
    return receipt


def select_branch(receipt, path=None, shape='round_trip', sellers=None):
    path = ['2', '3'] if path is None else path
    routes = {r['route_id']: r for r in receipt['routes']}
    return next(b for b in receipt['branches'] if b['kind'] == 'inventory'
                and b['ticket_shape'] == shape and b['sellers'] == (sellers or ['XX'])
                and routes[b['routes']['outbound']]['segments'] == path)


def offer_for(value, receipt, branch):
    routes = {r['route_id']: r for r in receipt['routes']}
    segments = {s['id']: s for s in receipt['segments']}
    directions = {d: [dict(id=ref, date=segments[ref]['date'], flight=segments[ref]['marketed'][0],
                           cabin='business', brand='flex') for ref in routes[rid]['segments']]
                  for d, rid in branch['routes'].items()}
    groups = [list(ref['id'] for legs in directions.values() for ref in legs)]
    if branch['ticket_shape'] == 'directional':
        groups = [[s['id'] for s in legs] for legs in directions.values()]
    tickets = [dict(id='t' + str(i), segments=refs, seller=seller, kind='airline',
                    locator='fare1', observed_at=NOW - 20, confidence='confirmed', currency='USD',
                    party=value['party'], available=len(value['party']), base_minor=800000,
                    taxes_included=True, fees=[], required=[], path='booking1',
                    terms=dict(change='permitted', refund='full', bags='one', boarding='priority',
                               seats='included', restrictions='none'))
               for i, (refs, seller) in enumerate(zip(groups, branch['sellers']))]
    quote = dict(party=value['party'], market=value['market'], directions=directions, tickets=tickets)
    return dict(quote=quote, protected=True,
                booking_classes={s['id']: 'J' for legs in directions.values() for s in legs})


def attach(value, branch, offer, **changes):
    value['observations'] = [o for o in value['observations'] if o['branch_id'] != branch['branch_id']]
    value['observations'].append(observation(branch, 'exhausted', offers=[offer], **changes))


class InventoryTests(unittest.TestCase):
    def test_denominator_is_graph_cross_roster_not_returned_offers(self):
        value = scope()
        result = evaluate(value)
        # Five outbound combinations, one return; two round-trip sellers plus
        # four ordered directional seller pairs. Four schedule scopes per direction.
        self.assertEqual(result['coverage']['total'], 38)
        self.assertEqual(result['coverage']['missing'], 38)
        self.assertEqual(len(result['resume']), 38)
        for task in result['resume']:
            self.assertEqual(ledger_identity(task['identity']), task['identity'])
        self.assertEqual(len({r['branch_id'] for r in result['branches']}), 38)
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['result'], 'unresolved')
        self.assertFalse(result['live_verified'])
        # One extra potential seller creates work even without a returned quote.
        value['sources'].append(dict(id='ZZ', kind='airline'))
        expanded = evaluate(value)
        self.assertEqual(expanded['coverage']['total'], 68)
        self.assertTrue(set(result['coverage']['branch_ids']) <= set(expanded['coverage']['branch_ids']))
        changed_party = dict(value, party=['p1'])
        self.assertTrue(set(result['coverage']['branch_ids']).isdisjoint(evaluate(changed_party)['coverage']['branch_ids']))

    def test_resume_missing_supplier_and_interrupted_conditional_return(self):
        value = scope()
        adjusted = graph()
        adjusted['return_date'] = '2028-05-13'
        adjusted['segments'].append(leg('14', 'VIE', 'BOS', '2028-05-13T13:00+02:00',
                                        '2028-05-13T18:00-04:00'))
        value['return_choices'] = [dict(outbound=['8', '3'], graph=adjusted)]
        before = complete(value)
        self.assertEqual(before['coverage']['total'], 48)
        target = select_branch(before)
        supplier = select_branch(before, sellers=['YY'])
        interrupted = next(o for o in value['observations'] if o['branch_id'] == target['branch_id'])
        interrupted.update(outcome='truncated', pagination_end=False, returns_complete=False)
        value['observations'] = [o for o in value['observations'] if o['branch_id'] != supplier['branch_id']]
        partial = evaluate(value)
        self.assertEqual(partial['coverage']['closed'], 46)
        self.assertEqual(set(partial['coverage']['missing_branch_ids']), {target['branch_id'], supplier['branch_id']})
        value['observations'].append(observation(supplier))
        value['observations'].append(dict(interrupted, revision=2, outcome='no_match',
                                           pagination_end=True, returns_complete=True))
        # An idempotent page replay must neither duplicate a result nor a branch.
        value['observations'].append(deepcopy(value['observations'][-1]))
        resumed = evaluate(value)
        self.assertTrue(resumed['coverage']['complete'])
        self.assertEqual(resumed['coverage']['total'], 48)
        self.assertEqual(resumed['resume'], [])
        self.assertEqual(resumed['result'], 'no_match')
        self.assertEqual(before['coverage']['branch_ids'], resumed['coverage']['branch_ids'])

    def test_capped_party_missing_stale_and_blocked_cannot_close(self):
        cases = [dict(pagination_end=False), dict(party_confirmed=False),
                 dict(returns_complete=False), dict(confirmed=False),
                 dict(outcome='blocked'), dict(outcome='not_on_sale'),
                 dict(outcome='failed'), dict(outcome='cancelled'), dict(valid_until=NOW)]
        for changes in cases:
            with self.subTest(changes=changes):
                value = scope()
                receipt = complete(value)
                branch = select_branch(receipt)
                obs = next(o for o in value['observations'] if o['branch_id'] == branch['branch_id'])
                obs.update(changes)
                result = evaluate(value)
                self.assertFalse(result['coverage']['complete'])
                self.assertEqual(result['coverage']['missing_branch_ids'], [branch['branch_id']])
                self.assertEqual(result['result'], 'unresolved')

    def test_party_inventory_cabins_and_unapproved_substitution(self):
        for change, expected, reason, closes in [
                ('single', 'unresolved', 'insufficient_party_inventory', False),
                ('economy', 'rejected', 'below_cabin_floor', True),
                ('first', 'rejected', 'unapproved_cabin_substitution', True),
                ('unknown', 'unresolved', 'sold_cabin_unknown', False),
                ('unprotected', 'rejected', 'unprotected_direction', True),
                ('unknown_protection', 'unresolved', 'protection_unknown', False)]:
            with self.subTest(change=change):
                value = scope()
                receipt = complete(value)
                branch = select_branch(receipt)
                offer = offer_for(value, receipt, branch)
                if change == 'single':
                    offer['quote']['tickets'][0].update(party=['p1'], available=1)
                elif change == 'unprotected':
                    offer['protected'] = False
                elif change == 'unknown_protection':
                    offer['protected'] = None
                else:
                    offer['quote']['directions']['outbound'][1]['cabin'] = change
                attach(value, branch, offer)
                result = evaluate(value)
                self.assertEqual(result['sales'][0]['state'], expected)
                self.assertIn(reason, result['sales'][0]['reasons'])
                self.assertIsNone(result['sales'][0]['total_minor'])
                self.assertEqual(result['coverage']['complete'], closes)

    def test_quote_core_supplements_and_separate_direction_conditions(self):
        value = scope()
        receipt = complete(value)
        branch = select_branch(receipt, shape='directional', sellers=['XX', 'YY'])
        offer = offer_for(value, receipt, branch)
        ticket = offer['quote']['tickets'][0]
        fee = dict(id='seats', kind='seat', currency='USD', amount_minor=8500, quantity=2,
                   included=False, applies_to=['p1', 'p2'], locator='fee1')
        ticket.update(fees=[fee, deepcopy(fee)], required=['seats'], displayed_minor=817000)
        offer['quote']['tickets'][1]['terms']['refund'] = 'none'
        attach(value, branch, offer)
        result = evaluate(value)
        row = result['sales'][0]
        self.assertEqual(row['state'], 'verified')
        self.assertEqual(row['total_minor'], 1617000)
        self.assertEqual([t['terms']['refund'] for t in row['quote']['tickets']], ['full', 'none'])
        self.assertEqual(row['transfer'], 'not_checked')
        self.assertEqual(row['seating'], 'not_checked')
        ticket['fees'][0]['amount_minor'] = None
        ticket['fees'] = ticket['fees'][:1]
        attach(value, branch, offer)
        unresolved = evaluate(value)
        self.assertFalse(unresolved['coverage']['complete'])
        self.assertIn('unknown_supplement', unresolved['sales'][0]['reasons'])
        self.assertIsNone(unresolved['sales'][0]['total_minor'])

    def test_wrong_marketing_number_and_unconfirmed_scope_do_not_price(self):
        for case in ('marketing', 'party', 'search'):
            value = scope()
            receipt = complete(value)
            branch = select_branch(receipt)
            offer = offer_for(value, receipt, branch)
            attach(value, branch, offer)
            if case == 'marketing':
                offer['quote']['directions']['outbound'][0]['flight'] = 'AA9977'
            else:
                value['observations'][-1]['party_confirmed' if case == 'party' else 'confirmed'] = False
            result = evaluate(value)
            self.assertEqual(result['verified'], 0)
            self.assertIsNone(result['sales'][0]['total_minor'])
            self.assertEqual(result['coverage']['missing_branch_ids'], [branch['branch_id']])

    def test_earlier_sorting_alias_preserves_offer_and_resume_identity(self):
        for shape, sellers in [('round_trip', ['XX']), ('directional', ['XX', 'YY'])]:
            value = scope()
            receipt = complete(value)
            branch = select_branch(receipt, shape=shape, sellers=sellers)
            offer = offer_for(value, receipt, branch)
            attach(value, branch, offer)
            before = evaluate(value)
            value['graph']['segments'].append(dict(value['graph']['segments'][1], id='14', marketed=['ZZ444']))
            after = evaluate(value)
            self.assertEqual(before['coverage']['denominator_id'], after['coverage']['denominator_id'])
            self.assertEqual(after['sales'], before['sales'])
            self.assertEqual(after['resume'], [])

    def test_conditional_return_uses_physical_identity_across_independent_alias_rosters(self):
        for shape, sellers in [('round_trip', ['XX']), ('directional', ['XX', 'YY'])]:
            for adjusted, base_only in [(False, True), (True, True), (False, False), (True, False)]:
                value = scope()
                other = graph()
                day = '2028-05-13' if adjusted else '2028-05-12'
                other['return_date'] = day
                flight = other['segments'][6]
                if adjusted:
                    flight = dict(flight, id='70', date=day, departure=day+'T13:00+02:00', arrival=day+'T18:00-04:00')
                    other['segments'].append(flight)
                    value['graph']['segments'].append(deepcopy(flight))
                value['return_choices'] = [dict(outbound=['2','3'], graph=other)]
                receipt = complete(value)
                filtered = dict(receipt, branches=[b for b in receipt['branches'] if b['date_pair'][-1] == day])
                target = select_branch(filtered, shape=shape, sellers=sellers)
                offer = offer_for(value, receipt, target)
                attach(value, target, offer)
                original = evaluate(value)
                changed = value['graph'] if base_only else other
                changed['segments'].append(dict(flight, id='15', marketed=['ZZ700']))
                current = evaluate(value)
                self.assertEqual(current['sales'], original['sales'])
                self.assertEqual(current['coverage']['denominator_id'], original['coverage']['denominator_id'])
                self.assertTrue(current['coverage']['complete'])

    def test_sale_identity_preserves_marketing_brand_booking_and_boundaries(self):
        value = scope()
        receipt = evaluate(value)
        branch = select_branch(receipt)
        offer = offer_for(value, receipt, branch)
        index = {s['id']: s for s in receipt['segments']}
        original = sale_identity(offer, index)
        same = deepcopy(offer)
        same['quote']['tickets'][0].update(base_minor=900000, locator='obs2', id='renamed')
        self.assertEqual(sale_identity(same, index), original)
        for field in ('marketed', 'brand', 'booking', 'conditions', 'protection', 'membership'):
            other = deepcopy(offer)
            if field == 'marketed':
                other['quote']['directions']['outbound'][0]['flight'] = 'YY107'
            elif field == 'brand':
                other['quote']['directions']['outbound'][0]['brand'] = 'restricted'
            elif field == 'booking':
                other['booking_classes']['2'] = 'C'
            elif field == 'conditions':
                other['quote']['tickets'][0]['terms']['refund'] = 'none'
            elif field == 'membership':
                other['quote']['tickets'][0]['requires_login'] = True
            else:
                other['protected'] = False
            self.assertNotEqual(sale_identity(other, index)['sale_id'], original['sale_id'])
        separate = select_branch(receipt, shape='directional', sellers=['XX', 'XX'])
        self.assertNotEqual(sale_identity(offer_for(value, receipt, separate), index)['sale_id'], original['sale_id'])

    def test_no_match_requires_closing_roster_not_discovery_or_zero_denominator(self):
        value = scope()
        receipt = complete(value)
        value['discovery'] = [dict(source='lead', outcome='truncated', observed_at=NOW - 30, evidence=['lead1'])]
        closed = evaluate(value)
        self.assertTrue(closed['coverage']['complete'])
        self.assertEqual(closed['coverage']['discovery'][0]['outcome'], 'truncated')
        value['sources'] = [s for s in value['sources'] if s['kind'] == 'discovery']
        value['observations'] = []
        result = evaluate(value)
        self.assertFalse(result['coverage']['complete'])
        self.assertEqual(set(result['coverage']['known_holes']), {'schedule-source-missing', 'airline-seller-missing'})
        self.assertEqual(result['result'], 'unresolved')
        # A claimed empty timetable conflicting with known dated services is not closure.
        value = scope()
        receipt = complete(value)
        next(o for o in value['observations'] if o['branch_id'] == next(
            b['branch_id'] for b in receipt['branches'] if b['kind'] == 'schedule'
            and b['direction'] == 'outbound' and b['hub'] == 'nonstop')).update(outcome='no_match')
        self.assertFalse(evaluate(value)['coverage']['complete'])

    def test_one_way_ordering_duplicate_pages_and_invalid_private_inputs(self):
        value = scope()
        value['graph']['return_date'] = None
        value['cabin_plans'] = [dict(id='business', outbound='business')]
        value['ticket_shapes'] = ['directional']
        receipt = complete(value)
        self.assertEqual(receipt['coverage']['total'], 14)
        branch = select_branch(receipt, shape='directional')
        offer = offer_for(value, receipt, branch)
        attach(value, branch, offer)
        result = evaluate(value)
        shuffled = deepcopy(value)
        shuffled['graph']['segments'].reverse()
        shuffled['graph']['through'].reverse()
        shuffled['sources'].reverse()
        shuffled['observations'].reverse()
        self.assertEqual(evaluate(shuffled), result)
        invalid = [dict(value, party=['person@example.invalid']), dict(value, now=True),
                   dict(value, market='https://example.invalid/private'), dict(value, approval=True)]
        conflicting = deepcopy(value)
        conflicting['observations'].append(dict(conflicting['observations'][-1], outcome='blocked'))
        invalid.append(conflicting)
        for bad in invalid:
            with self.subTest(case=len(bad)), self.assertRaises(InventoryError) as caught:
                evaluate(bad)
            self.assertNotIn('example.invalid', str(caught.exception))
            self.assertNotIn('person', str(caught.exception))
        json.dumps(result, allow_nan=False)

    def test_failed_refresh_with_old_offer_never_remains_live(self):
        value = scope()
        receipt = complete(value)
        branch = select_branch(receipt)
        offer = offer_for(value, receipt, branch)
        attach(value, branch, offer)
        previous = value['observations'][-1]
        value['observations'].append(dict(previous, revision=2, outcome='failed'))
        result = evaluate(value)
        self.assertEqual(result['verified'], 0)
        self.assertEqual(result['sales'][0]['state'], 'stale')
        self.assertIsNone(result['sales'][0]['total_minor'])
        self.assertIn('search_failed', result['sales'][0]['reasons'])
        self.assertFalse(result['coverage']['complete'])

    def test_cannot_price_independent_continuous_legs_as_one_through_fare(self):
        value = scope()
        receipt = complete(value)
        branch = select_branch(receipt)
        offer = offer_for(value, receipt, branch)
        original = offer['quote']['tickets'][0]
        offer['quote']['tickets'] = [dict(original, id='a', segments=['2']),
                                    dict(original, id='b', segments=['3', '7'])]
        attach(value, branch, offer)
        with self.assertRaises(InventoryError):
            evaluate(value)
