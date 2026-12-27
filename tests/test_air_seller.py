import unittest
from unittest.mock import MagicMock

from flights import air_seller
from flights.public_web import Stop


def query(**changes):
    value = {'site': 'sas', 'origin': 'AAA', 'destination': 'BBB',
             'outbound': '2030-05-01', 'return_date': '2030-05-15',
             'cabin': 'business', 'adults': 1, 'children': [],
             'market': 'US', 'locale': 'en-US'}
    value.update(changes)
    return value


def browser(block=False):
    web = MagicMock()
    page = MagicMock()
    web.open.return_value = page
    web.check.return_value = page
    origin, destination = MagicMock(), MagicMock()
    origin.input_value.return_value = 'Example AAA'
    destination.input_value.return_value = 'Example BBB'
    page.locator.return_value.nth.side_effect = [origin, origin, destination, destination]
    options = MagicMock()
    options.filter.return_value = options
    options.count.return_value = 1
    options.first = MagicMock()
    cookie, search_button, other_button = MagicMock(), MagicMock(), MagicMock()
    cookie.is_visible.return_value = False
    def role(role_name, **kwargs):
        if role_name == 'option':
            return options
        if kwargs.get('name') == 'Allow all':
            return cookie
        if kwargs.get('name') == 'Search':
            return search_button
        return other_button
    page.get_by_role.side_effect = role
    date_fields = {'Outbound': MagicMock(), 'Return': MagicMock()}
    date_fields['Outbound'].input_value.return_value = '2030-05-01'
    date_fields['Return'].input_value.return_value = '2030-05-15'
    page.get_by_label.side_effect = lambda name, **kwargs: date_fields[name]
    page.get_by_text.return_value.is_visible.return_value = False
    def act(locator, *args):
        if block and locator is search_button:
            raise Stop('access-restricted')
    web.act.side_effect = act
    return web


class SellerSearchTests(unittest.TestCase):
    def test_invalid_scope_does_not_open_a_browser(self):
        for change in ({'adults': 2}, {'children': [7]}, {'origin': 'A/A'},
                       {'return_date': '2030-04-01'}, {'locale': 'en-GB'}):
            web = browser()
            with self.subTest(change=change), self.assertRaises(Stop) as raised:
                air_seller.search(web, query(**change))
            self.assertEqual(raised.exception.reason, 'unsupported-scope')
            web.open.assert_not_called()

    def test_search_form_is_not_a_fare(self):
        web = browser()
        result = air_seller.search(web, query())
        self.assertEqual(result, {'state': 'partial', 'reason': 'seller-results-unqualified', 'results': []})
        web.consent.assert_not_called()

    def test_restriction_is_not_converted_to_price_or_no_match(self):
        web = browser(block=True)
        with self.assertRaises(Stop) as raised:
            air_seller.search(web, query())
        self.assertEqual(raised.exception.reason, 'access-restricted')


if __name__ == '__main__':
    unittest.main()
