from copy import deepcopy
from datetime import datetime, timezone
from html.parser import HTMLParser
import unittest

from flights import board_view, inventory, ranking
from test_ranking import research


NOW = 2000000000


def snapshot(payload=None, age=0):
    rows, coverage, ordering = ranking.build(payload or research(NOW, age), NOW)
    return dict(id='synthetic-board-snapshot', run_id='synthetic-board-run', revision=3,
                as_of=NOW, expires_at=NOW + 600, rows=rows, coverage=coverage, ordering=ordering)


def comfort_snapshot(base=None):
    """Synthetic normalized comparison rows; no acquisition or ranking claim."""
    value = deepcopy(base if base is not None else snapshot())
    template = next(row for row in value['rows'] if row['state'] == 'eligible')
    now = value['as_of']

    def row(identity, **changes):
        item = deepcopy(template)
        item.update(id=identity, design_id=identity + '-design', plan_id='synthetic-plan',
                    family=True, adult_access='verified', bag_steps=0, rest_minutes=0,
                    recovery='protected', payment_basis='cash',
                    boundaries={'outbound': []}, payments=[
                        dict(ticket='synthetic-ticket', payment='cash', currency='USD', program=None)],
                    cash_totals=[dict(unit='USD', total=822000, complete=True, known_subtotal=822000,
                                      tickets=['synthetic-ticket'])], points_totals=[],
                    comfort_reasons=['Verified family fit; protected recovery.'],
                    seat_summary=['Adjacent adult-child pairs in consecutive rows.'])
        item.update(changes)
        return item

    protected = row('synthetic-protected')
    locked = row('synthetic-locked-first', fit='layout-capable', adult_access='unknown',
                 cabins=['international_first'], seat_summary=['First suites; adult reach unverified.'],
                 comfort_reasons=['Higher cabin remains visible; seats are not verified.'])
    mixed = row('synthetic-independent-night', total_minor=None, payment_basis='mixed',
                ticket_shape='independent', stops=[2], overnight=[True], recovery='independent',
                bag_steps=4, buffer_minutes=45, rest_minutes=420,
                boundaries={'outbound': ['same_day_independent', 'overnight_protected']},
                payments=[dict(ticket='award-ticket', payment='award', currency='USD', program='Synthetic Miles'),
                          dict(ticket='cash-ticket', payment='cash', currency='EUR', program=None)],
                cash_totals=[dict(unit='USD', total=12000, complete=True, known_subtotal=12000, tickets=['award-ticket']),
                             dict(unit='EUR', total=50000, complete=True, known_subtotal=50000, tickets=['cash-ticket'])],
                points_totals=[dict(unit='Synthetic Miles', total=240000, complete=True,
                                    known_subtotal=240000, tickets=['award-ticket'])],
                currency='', comfort_reasons=['Reclaim and recheck bags; no missed-connection protection.'])
    # Keep the same physical path while exposing opposite boundary and payment
    # orders as distinct classes, not an unordered set of protection labels.
    segment = deepcopy(mixed['segments'][0])
    mixed['segments'] = [dict(deepcopy(segment), id='synthetic-leg-' + str(index),
                              origin=origin, destination=destination, seating={}, seat_rows=[])
                         for index, (origin, destination) in enumerate((('BOS', 'FRA'), ('FRA', 'MUC'), ('MUC', 'VIE')))]
    mixed['tickets'] = [dict(ticket='award-ticket', currency='USD', total_minor=12000,
                             points=240000, program='Synthetic Miles', observed_at=now,
                             current_until=now + 900, compare_until=now + 86400),
                        dict(ticket='cash-ticket', currency='EUR', total_minor=50000,
                             observed_at=now, current_until=now + 900, compare_until=now + 86400)]
    reversed_row = deepcopy(mixed)
    reversed_row.update(id='synthetic-reversed', design_id='synthetic-reversed-design',
                        boundaries={'outbound': list(reversed(mixed['boundaries']['outbound']))},
                        payments=list(reversed(mixed['payments'])))
    award = row('synthetic-award', total_minor=None, payment_basis='award',
                payments=[dict(ticket='award-ticket', payment='award', currency='USD', program='Synthetic Miles')],
                cash_totals=[dict(unit='USD', total=12000, complete=True, known_subtotal=12000, tickets=['award-ticket'])],
                points_totals=deepcopy(mixed['points_totals']))
    award['tickets'] = [deepcopy(mixed['tickets'][0])]
    incomplete = row('synthetic-incomplete', state='conditional', total_minor=None, currency='EUR',
                     cash_totals=[dict(unit='EUR', total=None, complete=False, known_subtotal=30000,
                                       tickets=['synthetic-ticket'])],
                     comfort_reasons=['Required regional fare is missing; subtotal is not payable.'])
    unknown = row('synthetic-clockless', observed_at=0, current_until=0, compare_until=0)
    value['rows'] = [protected, locked, mixed, reversed_row, award, incomplete, unknown]
    for horizon in value['ordering'].values():
        horizon.update(picks=[dict(id=protected['id'], labels=['family_comfort', 'comfort'])],
                       suppressed={}, excluded={}, provisional_reasons={}, savings={},
                       no_anchor_baseline=[item['id'] for item in value['rows']])
    return value


class ComparisonFilter(unittest.TestCase):
    def test_same_shape_shares_filter_despite_distinct_ticket_ids(self):
        value = comfort_snapshot()
        first = value['rows'][0]
        second = deepcopy(first)
        second['id'] = 'another-route'
        second['payments'][0]['ticket'] = 'another-ticket'
        value['rows'] = [first, second]
        groups = [attrs['data-comparison-class'] for tag, attrs in Document(board_view.render(value)).elements
                  if tag == 'article' and 'data-offer-id' in attrs]
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0], groups[1])


class Document(HTMLParser):
    """Observe the document as HTML, not just as escaped source substrings."""

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.text = []
        self.scripts = []
        self._script = None
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        if tag == 'script':
            self._script = []

    def handle_data(self, text):
        if self._script is not None:
            self._script.append(text)
        else:
            self.text.append(text)

    def handle_endtag(self, tag):
        if tag == 'script' and self._script is not None:
            self.scripts.append(''.join(self._script))
            self._script = None

    def with_class(self, name):
        return [(tag, attrs) for tag, attrs in self.elements if name in attrs.get('class', '').split()]

    def by_id(self, identity):
        return next((tag, attrs) for tag, attrs in self.elements if attrs.get('id') == identity)

    @property
    def visible_text(self):
        return ' '.join(self.text)


class BoardView(unittest.TestCase):
    def test_full_research_preserves_all_offer_ids_totals_revisions_and_pick_labels(self):
        value = snapshot()
        before = deepcopy(value)
        document = Document(board_view.render(value))
        offers = document.with_class('offer')
        self.assertEqual([attrs['data-offer-id'] for _, attrs in offers], [row['id'] for row in value['rows']])
        winner = next(row for row in value['rows'] if row['state'] == 'eligible')
        self.assertEqual(winner['total_minor'], 822000)
        self.assertIn('USD 8,220.00', document.visible_text)
        self.assertIn('Whole-party itinerary total', document.visible_text)
        self.assertIn('Original offer ID · revision ' + str(winner['revision']), document.visible_text)
        for horizon in value['ordering'].values():
            for pick in horizon['picks']:
                self.assertIn(pick['id'], document.visible_text)
                for label in pick['labels']:
                    self.assertIn(board_view._LABELS[label], document.visible_text)
        self.assertIn('synthetic-board-snapshot', document.visible_text)
        self.assertIn('Snapshot revision', document.visible_text)
        self.assertIn('Unresolved / conditional', document.visible_text)
        self.assertIn('Current suppressed:', document.visible_text)
        self.assertIn('As observed suppressed:', document.visible_text)
        for row in value['rows']:
            for reason in row['reasons']:
                self.assertIn(reason, document.visible_text)
        self.assertEqual(value, before)

    def test_both_quote_horizons_expire_at_their_exact_boundaries(self):
        for age, expected in ((0, 'current'), (950, 'observed'), (86400, 'expired')):
            with self.subTest(age=age):
                value = snapshot(age=age)
                row = next(row for row in value['rows'] if row['tickets'])
                document = Document(board_view.render(value))
                offer = next(attrs for _, attrs in document.with_class('offer') if attrs['data-offer-id'] == row['id'])
                self.assertEqual(offer['data-status'], expected)
                self.assertIn('Observed UTC', document.visible_text)
                self.assertIn('Current price expires', document.visible_text)
                self.assertIn('As-observed comparison expires', document.visible_text)
                stamp = datetime.fromtimestamp(row['observed_at'], timezone.utc).isoformat(timespec='seconds')
                self.assertTrue(any(tag == 'time' and attrs.get('datetime') == stamp for tag, attrs in document.elements))
        row = snapshot()['rows'][0]
        row.update(state='eligible', observed_at=NOW, current_until=NOW + 10, compare_until=NOW + 20)
        self.assertEqual(board_view._status(row, NOW + 9), ('current', 'Current'))
        self.assertEqual(board_view._status(row, NOW + 10), ('observed', 'As observed only'))
        self.assertEqual(board_view._status(row, NOW + 20), ('expired', 'Expired'))
        row.update(state='conditional', total_minor=822000)
        self.assertEqual(board_view._status(row, NOW + 9), ('conditional', 'Conditional'))
        self.assertEqual(board_view._status(row, NOW + 10), ('observed', 'Conditional · as observed only'))
        self.assertEqual(board_view._status(row, NOW + 20), ('expired', 'Expired'))

    def test_safe_detail_has_cabin_equipment_and_only_anonymous_permitted_seating(self):
        value = snapshot()
        document = Document(board_view.render(value))
        text = document.visible_text
        self.assertIn('A350 / A359', text)
        self.assertIn('business / flex', text)
        self.assertIn('lie_flat', text)
        self.assertIn('central_adults_flanked_children', text)
        self.assertIn('Required seating supplement: USD 220.00', text)
        self.assertIn('Not a reservation or live seat map.', text)
        occupied = document.with_class('occupied')
        arrangements = document.with_class('seat-diagram')
        self.assertEqual(len(arrangements), 2)
        self.assertEqual(len(occupied), 8)
        for _, attrs in occupied:
            self.assertIn('proposed occupant', attrs['aria-label'])
        for ref in research(NOW)['searches'][0]['inventory']['party']:
            self.assertNotIn(ref, board_view.render(value))
        row = next(row for row in value['rows'] if row['tickets'])
        leg = row['segments'][0]
        leg['seat_rows'] = []
        without_geometry = Document(board_view.render(value))
        self.assertFalse(without_geometry.with_class('seat-diagram'))
        self.assertIn('Diagram unavailable for this arrangement.', without_geometry.visible_text)
        leg['seat_rows'] = [dict(number=1, blocks=[['1D']])]
        partial = Document(board_view.render(value))
        self.assertFalse(partial.with_class('seat-diagram'))

    def test_connection_timeline_retains_terminals_reclaim_processes_and_reasons(self):
        from test_connections import payload
        from test_inventory import scope, complete, select_branch, offer_for, attach, NOW as CONNECTION_NOW
        data = payload()
        value = scope()
        value['graph'] = data['routes']
        value['party'] = [member['traveler_ref'] for member in data['intent']['request']['party']]
        receipt = complete(value)
        branch = select_branch(receipt)
        offer = offer_for(value, receipt, branch)
        connection = data['connections'][0]
        offer['quote']['tickets'][0]['id'] = connection['ticket']
        for fact in connection['evidence'].values():
            fact['observed_at'] = CONNECTION_NOW - 20
        connection['evidence']['mandatory_reclaim']['value'] = True
        attach(value, branch, offer)
        sale = inventory.evaluate(value)['sales'][0]['sale_id']
        evidence = {sale: dict(connections=dict(flights=data['flights'], connections=[connection]))}
        rows, coverage, ordering = ranking.build(dict(intent=data['intent'], searches=[dict(
            inventory=value, evidence=evidence, regions={'FRA': 'europe'})]), CONNECTION_NOW)
        full = dict(id='connection-snapshot', run_id='synthetic', revision=1, as_of=CONNECTION_NOW,
                    expires_at=CONNECTION_NOW + 600, rows=rows, coverage=coverage, ordering=ordering)
        document = Document(board_view.render(full))
        text = document.visible_text
        transfer = next(row for row in rows if row['tickets'])['transfers'][0]
        self.assertIn('Transfer at FRA · rejected', text)
        self.assertIn('2h 30m', text)
        self.assertIn('Arrival terminal', text)
        self.assertIn('Departure terminal', text)
        for field in ('arrival_terminal', 'departure_terminal'):
            self.assertIn(transfer['resolved_facts'][field]['value'], text)
        self.assertIn('Mandatory reclaim', text)
        self.assertIn('mandatory_reclaim', text)
        self.assertIn('Process disclosures', text)
        self.assertIn('Security screening', text)
        self.assertIn('Minimum connection minutes', text)

    def test_hostile_display_values_are_text_not_markup_attributes_or_script(self):
        value = snapshot()
        row = next(row for row in value['rows'] if row['tickets'])
        attack = '</script><img src=x onerror="alert(1)"><script>alert("hostile")</script>&\'"'
        row['id'] = attack
        row['reasons'] = [attack]
        leg = row['segments'][0]
        leg['brand'] = attack
        leg['configuration'] = attack
        leg['equipment']['family'] = attack
        leg['departure'] = attack
        source = board_view.render(value)
        document = Document(source)
        self.assertIn(attack, document.visible_text)
        self.assertIn(attack, [attrs['data-offer-id'] for _, attrs in document.with_class('offer')])
        self.assertEqual(len(document.scripts), 1)
        self.assertNotIn(attack, document.scripts[0])
        self.assertFalse(any(tag in ('img', 'iframe', 'object', 'embed', 'a', 'form', 'svg') for tag, _ in document.elements))
        for _, attrs in document.elements:
            self.assertFalse(any(name.startswith('on') for name in attrs))
            self.assertFalse({'src', 'href', 'srcdoc', 'style'} & attrs.keys())
        self.assertIn('&lt;script&gt;', source)

    def test_passengers_locators_urls_and_unprojected_records_never_enter_document(self):
        value = snapshot()
        row = next(row for row in value['rows'] if row['tickets'])
        secret = 'MUST-NEVER-RENDER-PRIVATE-REF'
        row['party'] = [secret]
        row['path'] = [dict(offer='https://private.invalid/' + secret, seller=secret, party=[secret])]
        row['restrictions'] = secret
        row['branch_id'] = secret
        ticket = row['tickets'][0]
        ticket.update(ticket=secret, booking_path='https://private.invalid/' + secret, terms=dict(private=secret),
                      seller=secret, lines=[dict(locator=secret, applies_to=[secret])])
        leg = row['segments'][0]
        leg['layout_evidence'] = [secret]
        fit = leg['seating']
        fit.update(operator_rules=secret, rights_source=secret, evidence=[secret], map_revision=secret)
        for proposal in fit['proposals']:
            seats = list(proposal['assignment'].values())
            proposal.update(id=secret, assignment={secret + str(i): seat for i, seat in enumerate(seats)},
                            statuses={secret: 'available'})
            proposal['pricing']['lines'] = [dict(travelers=[secret], locator=secret)]
        value['ordering']['current']['best_totals'] = {'USD': [dict(party=[secret], total_minor=822000)]}
        value['coverage']['discovery'] = [dict(locator=secret, party=[secret])]
        row['reasons'].append('Source https://private.invalid/should-not-render')
        source = board_view.render(value)
        self.assertNotIn(secret, source)
        self.assertNotIn('private.invalid', source)
        self.assertNotIn('https://', source)
        self.assertIn('[address omitted]', source)
        self.assertNotIn('application/json', source)
        document = Document(source)
        self.assertFalse(any(tag == 'input' and attrs.get('type') in ('hidden', 'radio', 'checkbox')
                             for tag, attrs in document.elements))
        self.assertEqual([attrs.get('id') for tag, attrs in document.elements if tag == 'button'], ['reset-filters'])

    def test_csp_allows_only_fresh_nonced_local_style_and_script(self):
        value = snapshot()
        document = Document(board_view.render(value))
        policy = next(attrs['content'] for tag, attrs in document.elements
                      if tag == 'meta' and attrs.get('http-equiv') == 'Content-Security-Policy')
        nonce = next(attrs['nonce'] for tag, attrs in document.elements if tag == 'script')
        self.assertIn("default-src 'none'", policy)
        self.assertIn("script-src 'nonce-" + nonce + "'", policy)
        self.assertIn("style-src 'nonce-" + nonce + "'", policy)
        self.assertIn("connect-src 'none'", policy)
        self.assertIn("base-uri 'none'", policy)
        self.assertIn("form-action 'none'", policy)
        self.assertNotIn('unsafe-inline', policy)
        self.assertNotIn('unsafe-eval', policy)
        self.assertEqual([attrs['nonce'] for tag, attrs in document.elements if tag == 'style'], [nonce])
        other = Document(board_view.render(value))
        self.assertNotEqual(nonce, next(attrs['nonce'] for tag, attrs in other.elements if tag == 'script'))

    def test_native_money_never_rounds_large_integers_or_assumes_two_decimal_currencies(self):
        self.assertEqual(board_view._money(9007199254740991, 'USD'), 'USD 90,071,992,547,409.91')
        self.assertEqual(board_view._money(822000, 'JPY'), 'JPY 822,000')
        self.assertEqual(board_view._money(822000, 'KWD'), 'KWD 822.000')
        self.assertEqual(board_view._money(822000, 'CLF'), 'CLF 82.2000')
        self.assertEqual(board_view._money(None, 'USD'), 'Not quoted')
        self.assertEqual(board_view._money(0, 'USD'), 'USD 0.00')

    def test_family_comfort_native_components_and_original_ids_remain_visible(self):
        value = comfort_snapshot()
        before = deepcopy(value)
        document = Document(board_view.render(value))
        text = document.visible_text
        for item in value['rows']:
            self.assertIn(item['id'], text)
            self.assertIn(item['design_id'], text)
            for reason in item['comfort_reasons'] + item['seat_summary']:
                self.assertIn(reason, text)
        for expected in ('Family comfort pick', 'Adult access / supervision', 'Bag-handling steps',
                         'Useful rest', '7h 0m', 'Disruption recovery', 'Independent with an overnight',
                         'Same-day independent → Protected overnight', 'Protected overnight → Same-day independent',
                         'USD 120.00', 'EUR 500.00', '240,000 Synthetic Miles points',
                         'Known subtotal EUR 300.00', 'incomplete cash price',
                         'not a comparable full cash fare'):
            self.assertIn(expected, text)
        offers = {attrs['data-offer-id']: attrs for _, attrs in document.with_class('offer')}
        self.assertNotEqual(offers['synthetic-independent-night']['data-comparison-class'],
                            offers['synthetic-reversed']['data-comparison-class'])
        for identity in ('synthetic-award', 'synthetic-independent-night', 'synthetic-incomplete'):
            self.assertEqual(offers[identity]['data-price'], '')
        self.assertEqual(offers['synthetic-award']['data-status'], 'current')
        self.assertEqual(offers['synthetic-clockless']['data-status'], 'conditional')
        self.assertEqual(value, before)

    def test_legacy_night_does_not_invent_protection(self):
        row = deepcopy(next(item for item in snapshot()['rows'] if item['state'] == 'eligible'))
        row.update(overnight=[True], stops=[1])
        text = board_view._boundary_text(row)
        self.assertIn('Intentional overnight · protection not recorded', text)
        self.assertNotIn('Protected overnight', text)

    def test_ordered_payment_classes_and_new_display_values_do_not_leak_sources(self):
        value = comfort_snapshot()
        first, other = value['rows'][2:4]
        other['boundaries'] = deepcopy(first['boundaries'])
        # Same boundaries; only payment order changes.
        self.assertNotEqual(board_view._comparison_key(first), board_view._comparison_key(other))
        secret = 'PRIVATE-SYNTHETIC-SOURCE'
        first['payments'][0].update(source=secret, traveler_ref=secret)
        first['cash_totals'][0]['source'] = secret
        first['comfort_reasons'].append('<img src=x onerror="alert(1)">')
        first['seat_summary'].append('Source https://private.invalid/hidden')
        source = board_view.render(value)
        document = Document(source)
        self.assertNotIn(secret, source)
        self.assertNotIn('private.invalid', source)
        self.assertFalse(any(tag == 'img' for tag, _ in document.elements))
        self.assertIn('<img src=x onerror="alert(1)">', document.visible_text)
        self.assertIn('[address omitted]', document.visible_text)
        award = value['rows'][4]
        award['total_minor'] = 12000  # A co-payment must never become a cash scalar.
        self.assertIsNone(board_view._cash_price(award))
        self.assertEqual(board_view._status(award, NOW + 900), ('observed', 'As observed only'))
        self.assertEqual(board_view._status(award, NOW + 86400), ('expired', 'Expired'))

    def test_empty_research_and_unpriced_rows_are_not_zero_price_offers(self):
        value = snapshot()
        document = Document(board_view.render(value))
        for _, attrs in document.with_class('offer'):
            original = next(row for row in value['rows'] if row['id'] == attrs['data-offer-id'])
            self.assertEqual(attrs['data-price'], '' if original['total_minor'] is None else str(original['total_minor']))
        self.assertIn('Not quoted', document.visible_text)
        value['rows'] = []
        empty = Document(board_view.render(value))
        self.assertFalse(empty.with_class('offer'))
        self.assertNotIn('hidden', empty.by_id('no-results')[1])
        self.assertIn('No offers match this view.', empty.visible_text)


if __name__ == '__main__':
    unittest.main()
