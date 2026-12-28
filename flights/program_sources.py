"""Anonymous official partner references; directory names never establish eligibility."""
from __future__ import annotations

from datetime import datetime, timezone
import re
from urllib.parse import urlsplit

from flights.public_web import Stop


PAGES = {
    'delta': 'https://www.delta.com/us/en/skymiles/program-resources/program-rules',
    'virgin-atlantic': 'https://www.virginatlantic.com/en-US/flying-club/airline-partners',
    'amex': 'https://global.americanexpress.com/rewards/transfer',
}
SITES = {name: (urlsplit(url).hostname,) for name, url in PAGES.items()}
_ROOTS = {'delta': 'delta_skymiles', 'virgin-atlantic': 'virgin_atlantic_flying_club',
          'amex': 'amex_membership_rewards'}
_SCOPES = {'delta': 'delta_redemption', 'virgin-atlantic': 'virgin_redemption',
           'amex': 'amex_airline_transfer'}
# Identity aliases, not a retained partner roster. Membership must be read anew.
_AIRLINES = {
    'delta_air_lines': 'DL', 'air_france': 'AF', 'klm': 'KL',
    'aerolineas_argentinas': 'AR', 'aeromexico': 'AM', 'air_europa': 'UX',
    'china_airlines': 'CI', 'china_eastern': 'MU', 'garuda_indonesia': 'GA',
    'kenya_airways': 'KQ', 'korean_air': 'KE', 'mea': 'ME',
    'scandinavian_airlines': 'SK', 'saudia': 'SV', 'tarom': 'RO',
    'vietnam_airlines': 'VN', 'xiamen_air': 'MF', 'air_new_zealand': 'NZ',
    'all_nippon_airways': 'NH', 'el_al': 'LY', 'indigo': '6E',
    'latam_airlines': 'LA', 'south_african_airways': 'SA',
    'virgin_australia': 'VA', 'westjet': 'WS',
}
_COOKIE = re.compile(r'\b(?:accept (?:all )?cookies|reject (?:all )?cookies|cookie preferences|'
                     r'allow (?:all )?cookies|consent preferences|enable notifications|allow location)\b', re.I)
_LOGIN = re.compile(r'\b(?:log\s?in|sign\s?in)\s+(?:to\s+)?(?:view|see|access|continue|transfer|link)\b', re.I)
_RESTRICTED = re.compile(r'\b(?:cannot|unavailable|not (?:available|eligible|offered)|except|excluding|suspended|'
                         r'do not|does not|no redemptions?|earn(?:ing)? only|only earn)\b', re.I)
_REDEEM = re.compile(r'\b(?:redeem (?:your )?(?:miles|points|virgin points)|'
                     r'spend (?:your )?(?:miles|points|virgin points)|redemption partner)\b', re.I)
_EARN = re.compile(r'\bearn (?:your )?(?:miles|points|virgin points|skymiles)\b', re.I)
_TRANSFER = re.compile(r'\btransfer (?:your )?(?:membership rewards )?points\b', re.I)
_GATES = '#onetrust-banner-sdk:visible, #truste-consent-track:visible, [aria-modal=true]:visible, [role=dialog]:visible'


def _token(value):
    token = re.sub('[^a-z0-9]+', '_', value.lower()).strip('_')
    return token if re.fullmatch('[a-z][a-z0-9_]{0,63}', token) else None


def _scope(query):
    if (not isinstance(query, dict) or set(query) != {'site', 'kind', 'market', 'locale'}
            or not isinstance(query.get('site'), str) or query['site'] not in SITES
            or query.get('kind') != 'partners' or query.get('market') != 'US'
            or query.get('locale') != 'en-US'):
        raise Stop('unsupported-scope')


def _checked(web):
    page = web.check()
    for dialog in page.locator(_GATES).all():
        if _COOKIE.search(dialog.inner_text()):
            raise Stop('cookie-or-permission-gate')
        # An unknown modal is not permission to read the page behind it.
        raise Stop('permission-gate')
    if page.get_by_role('button', name=_COOKIE).filter(visible=True).count():
        raise Stop('cookie-or-permission-gate')
    return page


def _member(card, site):
    """Read one directory card, never its destination page or hidden attributes."""
    text = card.inner_text()
    token = None
    if site == 'virgin-atlantic':
        tokens = set()
        for link in card.locator('a:visible').all():
            url = urlsplit(link.get_attribute('href') or '')
            if url.netloc and url.netloc not in SITES[site]:
                continue
            match = re.fullmatch(r'/en-US/flying-club/airline-partners/([a-z0-9-]+)/?', url.path)
            if match and not url.query and not url.fragment:
                tokens.add(_token(match[1]))
        if len(tokens) != 1 or None in tokens:
            return None
        token = tokens.pop()
    else:
        # Rules tables can identify a member explicitly; prose and page-wide
        # mentions are not a member list. Unrecognised markup stays a gap.
        labels = card.locator('h2:visible, h3:visible, th:visible').all_inner_texts()
        if len(labels) == 1:
            token = _token(re.sub(r'\s*\([A-Z0-9]{2,3}\)\s*$', '', labels[0]))
        if not token:
            return None
    codes = set(re.findall(r'\(([A-Z0-9]{2,3})\)', text))
    for image in card.locator('img:visible').all():
        codes.update(re.findall(r'\(([A-Z0-9]{2,3})\)', image.get_attribute('alt') or ''))
    known = _AIRLINES.get(token)
    if known:
        codes.add(known)
    airline = next(iter(codes)) if len(codes) == 1 else None
    # A bank destination is a program, not an airline designator. Hotel cards
    # and generic transfer navigation must never become airline-transfer edges.
    program = token if site == 'amex' and re.search(r'\bairline (?:program|partner)\b', text, re.I) else None
    if site == 'amex' and program is None or site == 'delta' and airline is None:
        return None
    return {'token': token, 'airline': airline, 'program': program}, text


def _roster(web, site, observed_at):
    page = _checked(web)
    body = page.locator('body').inner_text()
    if _LOGIN.search(body):
        raise Stop('login-required')
    expected = {'delta': (r'\bSkyMiles\b', r'\bProgram Rules\b'),
                'virgin-atlantic': (r'\bFlying Club\b', r'\bAirline partners\b'),
                'amex': (r'\bMembership Rewards\b', r'\bTransfer Partners\b')}[site]
    if not all(re.search(pattern, body, re.I) for pattern in expected):
        raise Stop('program-reference-template')
    provenance = {'source_kind': 'bank' if site == 'amex' else 'airline',
                  'locator': site + '-partners', 'observed_at': observed_at,
                  'verified_on': datetime.fromtimestamp(observed_at, timezone.utc).date().isoformat(),
                  'valid_until': None, 'confidence': 'confirmed', 'terms': 'unknown', 'status': 'current'}
    members, edges, member_edges = {}, {}, {}
    gaps = {'unknown_validity', 'partner_terms_unverified', 'party_inventory_unverified'}
    cards = page.locator('article:visible, tr:visible').all()
    for card in cards:
        _checked(web)
        found = _member(card, site)
        if found is None:
            continue
        member, text = found
        token = member['token']
        if token in members:
            gaps.add('duplicate_member_' + token)
            for edge_id in member_edges.pop(token, ()):
                edges.pop(edge_id)
            continue
        members[token] = member
        if _RESTRICTED.search(text):
            gaps.add('restricted_member_' + token)
            continue
        kinds = []
        if site == 'amex':
            if member['program'] and _TRANSFER.search(text):
                kinds.append('bank_transfer')
            destination = member['program']
        else:
            if _REDEEM.search(text):
                kinds.append('redemption')
            if _EARN.search(text):
                kinds.append('earning')
            destination = member['airline']
        if not kinds:
            gaps.add('relationship_unverified_' + token)
        elif destination is None:
            gaps.add('identity_unverified_' + token)
        else:
            for kind in kinds:
                edge_id = site[0] + '_' + kind + '_' + token
                edges[edge_id] = dict(provenance, id=edge_id, kind=kind, market='US',
                                      **{'from': _ROOTS[site], 'to': destination})
                member_edges.setdefault(token, []).append(edge_id)
    desired = 'bank_transfer' if site == 'amex' else 'redemption'
    coverage = dict(provenance, scope=_SCOPES[site], complete=False,
                    members=sorted({edge['to'] for edge in edges.values() if edge['kind'] == desired}))
    gaps.add(_SCOPES[site] + '_coverage_unverified')
    if not members:
        gaps.add('member_directory_unresolved')
    _checked(web)
    return {'kind': 'program-roster', 'market': 'US', 'edges': list(edges.values()),
            'coverage': [coverage], 'gaps': sorted(gaps),
            'listed_members': [members[token] for token in sorted(members)],
            'inventory': 'unverified', 'transfer_authority': False}


def search(web, query):
    """One fixed public page; no links, login, cookie choice or transaction."""
    _scope(query)
    site = query['site']
    web.open(PAGES[site])
    page = _checked(web)
    actual, expected = urlsplit(page.url), urlsplit(PAGES[site])
    if (actual.scheme, actual.netloc, actual.path.rstrip('/'), actual.query, actual.fragment) != (
            expected.scheme, expected.netloc, expected.path.rstrip('/'), '', ''):
        raise Stop('program-reference-redirect')
    observed_at = int(datetime.now(timezone.utc).timestamp())
    roster = _roster(web, site, observed_at)
    return {'state': 'partial', 'reason': 'program-reference-only', 'results': [roster]}
