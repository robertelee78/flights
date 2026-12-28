"""Synthetic public references only; these tests never start a browser or network."""
import unittest
from unittest.mock import MagicMock, patch

from flights import program_sources as sources
from flights.public_web import Stop


def collection(items=(), text=''):
    locator = MagicMock()
    locator.all.return_value = list(items)
    locator.count.return_value = len(items)
    locator.inner_text.return_value = text
    locator.all_inner_texts.return_value = list(items)
    return locator


def card(token='example_air', code='XX', text='', site='virgin-atlantic', heading=None,
         foreign=False, query=''):
    result = MagicMock()
    result.inner_text.return_value = text
    link = MagicMock()
    host = 'https://untrusted.invalid' if foreign else ''
    link.get_attribute.return_value = (host + '/en-US/flying-club/airline-partners/'
                                       + token.replace('_', '-') + query)
    image = MagicMock()
    image.get_attribute.return_value = 'Synthetic Example Air (' + code + ')' if code else 'Synthetic Example'
    labels = [heading] if heading is not None else []
    def locate(selector):
        return {'a:visible': collection([link]), 'img:visible': collection([image]),
                'h2:visible, h3:visible, th:visible': collection(labels)}[selector]
    result.locator.side_effect = locate
    return result


def fixture(site='virgin-atlantic', cards=(), body=None, dialogs=(), cookie_button=False):
    web, page = MagicMock(), MagicMock()
    page.url = sources.PAGES[site]
    web.open.return_value = web.check.return_value = page
    content = {'virgin-atlantic': 'Synthetic Flying Club Airline partners',
               'delta': 'Synthetic SkyMiles Program Rules',
               'amex': 'Synthetic Membership Rewards Transfer Partners'}[site] if body is None else body
    body_locator = collection(text=content)
    def locate(selector):
        return {sources._GATES: collection(dialogs), 'body': body_locator,
                'article:visible, tr:visible': collection(cards)}[selector]
    page.locator.side_effect = locate
    page.get_by_role.return_value.filter.return_value = collection([None] if cookie_button else [])
    return web, page, body_locator


def query(site='virgin-atlantic', **changes):
    return dict({'site': site, 'kind': 'partners', 'market': 'US', 'locale': 'en-US'}, **changes)


class ProgramSourcesTests(unittest.TestCase):
    def test_names_and_global_redemption_copy_never_establish_member_eligibility(self):
        web, _, _ = fixture(cards=[card()], body=(
            'Synthetic Flying Club Airline partners. Spend Virgin Points around the world.'))
        result = sources.search(web, query())
        roster = result['results'][0]
        self.assertEqual((result['state'], result['reason']), ('partial', 'program-reference-only'))
        self.assertEqual(roster['edges'], [])
        self.assertEqual(roster['listed_members'], [
            {'token': 'example_air', 'airline': 'XX', 'program': None}])
        self.assertFalse(roster['coverage'][0]['complete'])
        self.assertEqual(roster['coverage'][0]['members'], [])
        self.assertIn('relationship_unverified_example_air', roster['gaps'])
        self.assertEqual(roster['inventory'], 'unverified')
        self.assertFalse(roster['transfer_authority'])
        web.act.assert_not_called()
        web.consent.assert_not_called()
        web.open.assert_called_once_with(sources.PAGES['virgin-atlantic'])

    def test_per_member_earning_and_redemption_remain_distinct_directed_edges(self):
        web, _, _ = fixture(cards=[card(text='Synthetic Earn Virgin Points'),
                                  card('sample_air', 'YY', 'Synthetic Spend Virgin Points')])
        roster = sources.search(web, query())['results'][0]
        self.assertEqual([(edge['kind'], edge['from'], edge['to']) for edge in roster['edges']], [
            ('earning', 'virgin_atlantic_flying_club', 'XX'),
            ('redemption', 'virgin_atlantic_flying_club', 'YY')])
        self.assertEqual(roster['coverage'][0]['members'], ['YY'])
        for edge in roster['edges']:
            self.assertEqual(edge['source_kind'], 'airline')
            self.assertEqual(edge['locator'], 'virgin-atlantic-partners')
            self.assertEqual(edge['terms'], 'unknown')
            self.assertIsNone(edge['valid_until'])
            self.assertIsInstance(edge['observed_at'], int)
        self.assertIn('unknown_validity', roster['gaps'])
        self.assertIn('partner_terms_unverified', roster['gaps'])

    def test_directory_projection_is_consumable_but_cannot_authorize_redemption(self):
        from flights import awards
        web, _, _ = fixture(cards=[card(text='Synthetic Spend Virgin Points')])
        result = sources.search(web, query())['results'][0]
        roster = {key:result[key] for key in ('market','edges','coverage','gaps')}
        report, edges = awards._roster(roster, 'US', result['coverage'][0]['observed_at'])
        self.assertFalse(report['complete_within_scope'])
        self.assertIn('unknown_validity', next(iter(edges.values()))['reasons'])
        self.assertIn('amex_airline_transfer', report['gaps'])

    def test_restrictions_identity_conflicts_and_unknown_members_stay_gaps(self):
        members = [card(text='Synthetic Earn Virgin Points only; redeem points unavailable'),
                   card('sample_air', None, 'Synthetic Spend Virgin Points'),
                   card('delta_air_lines', 'XX', 'Synthetic Spend Virgin Points')]
        web, _, _ = fixture(cards=members)
        roster = sources.search(web, query())['results'][0]
        self.assertEqual(roster['edges'], [])
        self.assertIn('restricted_member_example_air', roster['gaps'])
        self.assertIn('identity_unverified_sample_air', roster['gaps'])
        self.assertIn('identity_unverified_delta_air_lines', roster['gaps'])

    def test_bank_transfer_is_program_directed_and_never_a_hotel_or_redemption_edge(self):
        members = [card(site='amex', heading='Example Rewards', code=None,
                        text='Synthetic Airline program. Transfer Membership Rewards points.'),
                   card(site='amex', heading='Sample Hotel', code=None,
                        text='Synthetic Hotel program. Transfer Membership Rewards points.')]
        web, _, _ = fixture('amex', members)
        roster = sources.search(web, query('amex'))['results'][0]
        self.assertEqual([(edge['kind'], edge['from'], edge['to']) for edge in roster['edges']], [
            ('bank_transfer', 'amex_membership_rewards', 'example_rewards')])
        self.assertEqual(roster['coverage'][0]['scope'], 'amex_airline_transfer')
        self.assertEqual(roster['coverage'][0]['members'], ['example_rewards'])
        self.assertEqual(roster['edges'][0]['source_kind'], 'bank')
        self.assertEqual(len(roster['listed_members']), 1)

    def test_delta_rules_require_explicit_scoped_member_not_generic_program_prose(self):
        web, _, _ = fixture('delta', [card(site='delta', heading='Example Air (XX)',
                                         text='Synthetic Example Air (XX). Redeem miles.')])
        roster = sources.search(web, query('delta'))['results'][0]
        self.assertEqual(roster['edges'][0]['from'], 'delta_skymiles')
        self.assertEqual(roster['edges'][0]['to'], 'XX')
        self.assertEqual(roster['coverage'][0]['scope'], 'delta_redemption')
        web, _, _ = fixture('delta', [card(site='delta', heading='Program rules', code=None,
                                         text='Synthetic Redeem miles on partners.')])
        roster = sources.search(web, query('delta'))['results'][0]
        self.assertEqual(roster['edges'], [])
        self.assertIn('member_directory_unresolved', roster['gaps'])

    def test_untrusted_links_duplicate_members_and_unknown_markup_are_not_completeness(self):
        web, _, _ = fixture(cards=[card(foreign=True), card(query='?unexpected=1'), card(), card()])
        roster = sources.search(web, query())['results'][0]
        self.assertEqual(len(roster['listed_members']), 1)
        self.assertIn('duplicate_member_example_air', roster['gaps'])
        self.assertFalse(roster['coverage'][0]['complete'])
        self.assertNotIn('untrusted.invalid', repr(roster))
        web, _, _ = fixture(cards=[card(text='Synthetic Spend Virgin Points'),
                                  card(text='Synthetic redemptions unavailable')])
        roster = sources.search(web, query())['results'][0]
        self.assertEqual(roster['edges'], [])
        self.assertEqual(roster['coverage'][0]['members'], [])
        web, _, _ = fixture(cards=[])
        self.assertIn('member_directory_unresolved', sources.search(web, query())['results'][0]['gaps'])

    def test_gate_stops_precede_content_and_never_choose_or_authenticate(self):
        for content, reason in [('Synthetic Accept all cookies', 'cookie-or-permission-gate'),
                                ('Synthetic Enable notifications', 'cookie-or-permission-gate'),
                                ('Synthetic unknown permission', 'permission-gate')]:
            dialog = collection(text=content)
            web, _, body = fixture(dialogs=[dialog])
            with self.assertRaises(Stop) as raised:
                sources.search(web, query())
            self.assertEqual(raised.exception.reason, reason)
            body.inner_text.assert_not_called()
            web.act.assert_not_called()
            web.consent.assert_not_called()
        web, _, _ = fixture('amex', body='Synthetic Membership Rewards Transfer Partners. Log in to view partners.')
        with self.assertRaises(Stop) as raised:
            sources.search(web, query('amex'))
        self.assertEqual(raised.exception.reason, 'login-required')
        web.open.assert_called_once()

    def test_challenge_cancellation_and_later_revocation_propagate_without_retry(self):
        for reason in ('authentication-or-challenge', 'cancelled', 'rate-limited', 'action-budget'):
            web, _, _ = fixture()
            web.open.side_effect = Stop(reason)
            with self.assertRaises(Stop) as raised:
                sources.search(web, query())
            self.assertEqual(raised.exception.reason, reason)
            web.open.assert_called_once()
        web, _, _ = fixture(cards=[card()])
        with patch.object(sources, '_member', side_effect=Stop('revoked')):
            with self.assertRaises(Stop) as raised:
                sources.search(web, query())
        self.assertEqual(raised.exception.reason, 'revoked')

    def test_fixed_host_path_scope_and_templates_are_fail_closed(self):
        for change in ({'kind': 'redeem'}, {'market': 'GB'}, {'locale': 'en-GB'},
                       {'site': 'other'}, {'url': 'https://untrusted.invalid'}, {'adults': 2}):
            web, _, _ = fixture()
            invalid = {**query(), **change}
            with self.assertRaises(Stop):
                sources.search(web, invalid)
            web.open.assert_not_called()
        for url in ('https://www.virginatlantic.com/en-GB/flying-club/airline-partners',
                    sources.PAGES['virgin-atlantic'] + '?unexpected=1'):
            web, page, _ = fixture()
            page.url = url
            with self.assertRaises(Stop) as raised:
                sources.search(web, query())
            self.assertEqual(raised.exception.reason, 'program-reference-redirect')
        web, _, _ = fixture(body='Synthetic unrelated page')
        with self.assertRaises(Stop) as raised:
            sources.search(web, query())
        self.assertEqual(raised.exception.reason, 'program-reference-template')


if __name__ == '__main__':
    unittest.main()
