const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const vm = require('node:vm');
const {researchControls} = require('../safari/research.js');
const site = 'https://www.delta.com';
const nonce = '00000000-0000-4000-8000-000000000002';
const id = '00000000-0000-4000-8000-000000000001';
const inquiry = {run: 'run-1', revision: 3, market: 'US', kind: 'awards', program: 'delta-skymiles',
  origin: 'BOS', destination: 'AMS', outbound: '2027-03-10', returnDate: '2027-03-17', cabin: 'economy',
  adults: 2, children: []};
const fingerprint = 'a'.repeat(64);
const capture = {
  status: 'observed', context: {origin: 'BOS', destination: 'AMS', date: '2027-03-10', party: 2},
  rows: [{operating: 'DL256', miles: 77200, taxesMinor: 14400, brand: 'delta-main',
    departure: '19:20', arrival: '08:15', arrivalDate: '2027-03-11'}],
  gaps: ['connections-not-read'],
};

function fixture(overrides = {}) {
  const state = {
    tab: {id: 21, status: 'complete', active: true, incognito: false, url: `${site}/myskymiles/overview`},
    account: {action: 'observed', fingerprint},
    accountReply: {status: 'matched'},
    search: {status: 'submitted'},
    read: capture,
    created: [], updated: [], scripts: [], messages: [],
    ...overrides,
  };
  const tabs = {
    create: async options => {
      state.created.push(options);
      state.tab.url = state.loginPath ? site + state.loginPath : options.url;
      return {id: 21};
    },
    get: async tabId => { assert.equal(tabId, 21); return state.tab; },
    update: async (tabId, options) => {
      assert.equal(tabId, 21); state.updated.push(options); state.tab.url = options.url; state.tab.status = 'complete';
    },
    executeScript: async (tabId, options) => {
      assert.equal(tabId, 21); state.scripts.push(options.file);
      if (options.file === 'research-search.js') {
        const next = Array.isArray(state.search) ? state.search.shift() : state.search;
        if (next?.hang) return new Promise(() => {});
        if (next?.status === 'submitted') state.tab.url = `${site}/flightsearch/search-results?cacheKeySuffix=0000-1111`;
        return [next];
      }
      return [state.read];
    },
  };
  const transport = {
    sendNativeMessage: async (host, message) => {
      assert.equal(host, 'com.flights.concierge');
      state.messages.push(message);
      if (message.action === 'research-account') return state.accountReply;
      return {status: 'answered'};
    },
  };
  state.control = researchControls(tabs, transport, {match: async () => state.account});
  return state;
}

test('a bounded inquiry confirms the account, submits one prefilled search and returns normalized evidence', async () => {
  const s = fixture();
  await s.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.deepEqual(s.created, [{url: `${site}/myskymiles/overview`, active: true}]);
  assert.equal(s.updated.length, 1);
  const url = new URL(s.updated[0].url);
  assert.equal(url.origin + url.pathname, `${site}/flightsearch/book-a-flight`);
  assert.equal(url.searchParams.get('originCity'), 'BOS');
  assert.equal(url.searchParams.get('destinationCity'), 'AMS');
  assert.equal(url.searchParams.get('departureDate'), '2027-03-10');
  assert.equal(url.searchParams.get('returnDate'), '2027-03-17');
  assert.equal(url.searchParams.get('paxCount'), '2');
  assert.equal(url.searchParams.get('awardTravel'), 'true');
  assert.equal(url.searchParams.get('tripType'), 'ROUND_TRIP');
  assert.deepEqual(s.scripts, ['research-search.js', 'research-control.js']);
  assert.deepEqual(s.messages.map(m => m.action), ['research-account', 'researched']);
  assert.equal(s.messages[0].fingerprint, fingerprint);
  const evidence = JSON.parse(s.messages[1].evidence);
  assert.equal(s.messages[1].inquiry, JSON.stringify(inquiry));
  assert.deepEqual(evidence.gaps.sort(), ['connections-not-read', 'return-not-selected']);
  assert.deepEqual(evidence.offers, [{id: 'offer-1', points: 154400, displayed_points: 154400,
    currency: 'USD', taxes_minor: 28800,
    legs: [{date: '2027-03-10', operating: 'DL256', marketed: '', cabin: 'economy', brand: 'delta-main',
      departure: '19:20', arrival: '08:15', arrival_date: '2027-03-11', stops: 0}], gaps: []}]);
});

test('unsupported sites, kinds, markets or parties refuse before opening a tab', async () => {
  for (const change of [{children: [8]}, {kind: 'terms'}, {market: 'GB'}, {cabin: 'first', adults: 0},
      {origin: 'bos'}, {returnDate: '2027-03-01'}]) {
    const s = fixture();
    await s.control.start(id, site, nonce, JSON.stringify({...inquiry, ...change}));
    assert.deepEqual(s.created, []);
    assert.deepEqual(s.messages, [{action: 'unsupported', id, nonce}]);
  }
  const virgin = fixture();
  await virgin.control.start(id, 'https://www.virginatlantic.com', nonce, JSON.stringify(inquiry));
  assert.deepEqual(virgin.created, []);
  assert.equal(virgin.messages[0].action, 'unsupported');
});

test('a signed-out overview or a mismatched account stops the read without further navigation', async () => {
  const signedOut = fixture({account: {action: 'auth-required'}});
  await signedOut.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.deepEqual(signedOut.messages, [{action: 'auth-required', id, nonce}]);
  assert.deepEqual(signedOut.updated, []);
  assert.deepEqual(signedOut.scripts, []);

  const wrong = fixture({accountReply: {status: 'mismatch'}});
  await wrong.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.deepEqual(wrong.messages.map(m => m.action), ['research-account']);
  assert.deepEqual(wrong.updated, []);
  assert.deepEqual(wrong.scripts, []);

  // An expired session redirects the overview to Delta's sign-in page: report auth-required.
  const expired = fixture({account: {action: 'unavailable-control'},
    loginPath: '/skymiles/login?refreshURL=%2Fmyskymiles%2Foverview'});
  await expired.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.deepEqual(expired.messages, [{action: 'auth-required', id, nonce}]);
  assert.deepEqual(expired.updated, []);
  assert.deepEqual(expired.scripts, []);
  // Another broken overview is still an unavailable control, never a sign-in claim.
  const broken = fixture({account: {action: 'unavailable-control'}});
  await broken.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.deepEqual(broken.messages, [{action: 'unavailable-control', id, nonce}]);
});

test('a still-mounting search page is rechecked until the verified prefill is ready', async () => {
  const s = fixture({search: [{status: 'pending'}, {status: 'pending'}, {status: 'submitted'}]});
  await s.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.deepEqual(s.scripts.slice(0, 3), ['research-search.js', 'research-search.js', 'research-search.js']);
  assert.equal(s.messages.at(-1).action, 'researched');
  const stuck = fixture({search: [{status: 'unavailable'}]});
  await stuck.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.equal(stuck.messages.at(-1).action, 'unavailable-control');
  assert.equal(stuck.messages.some(m => m.action === 'researched'), false);
});

test('a stalled script injection is retried rather than blocking the grant', async () => {
  const s = fixture({search: [{hang: true}, {status: 'submitted'}]});
  await s.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.equal(s.messages.at(-1).action, 'researched');
  assert.equal(s.scripts.filter(file => file === 'research-search.js').length, 2);
});

test('scope drift, a refused prefill submit or an unreadable page never reports evidence', async () => {
  const drift = fixture({read: {...capture, context: {...capture.context, date: '2027-03-11'}}});
  await drift.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.equal(drift.messages.at(-1).action, 'failed');
  assert.equal(drift.messages.some(m => m.action === 'researched'), false);

  // A page that renders another party never reports whole-party evidence for this inquiry.
  const party = fixture({read: {...capture, context: {...capture.context, party: 1}}});
  await party.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.equal(party.messages.at(-1).action, 'failed');
  assert.equal(party.messages.some(m => m.action === 'researched'), false);

  const prefill = fixture({search: {status: 'unavailable'}});
  await prefill.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.deepEqual(prefill.scripts, ['research-search.js']);
  assert.equal(prefill.messages.at(-1).action, 'unavailable-control');

  const moved = fixture({read: {status: 'ambiguous'}});
  await moved.control.start(id, site, nonce, JSON.stringify(inquiry));
  assert.equal(moved.messages.at(-1).action, 'ambiguous');
  assert.equal(moved.messages.some(m => m.action === 'researched'), false);
});

test('a different observed cabin is retained but flagged, never silently matched', async () => {
  const cabin = fixture({read: {...capture, rows: [{...capture.rows[0], brand: 'delta-comfort'}]}});
  await cabin.control.start(id, site, nonce, JSON.stringify(inquiry));
  const evidence = JSON.parse(cabin.messages.at(-1).evidence);
  assert.equal(evidence.offers[0].legs[0].cabin, 'premium');
  assert.deepEqual(evidence.offers[0].gaps, ['cabin-mismatch']);
});

test('unknown cabins or malformed numbers fail closed instead of normalizing guesses', () => {
  const {control} = fixture();
  assert.equal(control.normalize(inquiry, {...capture, rows: [{...capture.rows[0], brand: 'mystery-cabin'}]}), null);
  assert.equal(control.normalize(inquiry, {...capture, rows: [{...capture.rows[0], miles: 1.5}]}), null);
  assert.equal(control.normalize(inquiry, {...capture, rows: [{...capture.rows[0], taxi: 1}]}), null);
  assert.equal(control.normalize(inquiry, {...capture, context: {...capture.context, origin: 'JFK'}}), null);
  assert.equal(control.normalize(inquiry, {...capture, context: {...capture.context, party: 1}}), null);
  assert.equal(control.normalize(inquiry, {...capture, context: {...capture.context, party: undefined}}), null);
});

const searchScript = new vm.Script(readFileSync(require.resolve('../safari/research-search.js'), 'utf8'));
const controlScript = new vm.Script(readFileSync(require.resolve('../safari/research-control.js'), 'utf8'));

function searchContext({search, checked = true, text = 'BOS Origin AMS Destination Round Trip', disabled = false, party = 2}) {
  const clicked = [];
  const button = {disabled, click: () => clicked.push(true)};
  const document = {
    body: {innerText: text},
    querySelector: selector => selector === '#shopWithMiles' ? {checked} : selector === '#findFilghtsCta' ? button : null,
    querySelectorAll: selector => selector === 'button' && party ? [{innerText: `Passenger Count ${party}`}] : [],
  };
  return {clicked, context: {location: {origin: site, pathname: '/flightsearch/book-a-flight', search}, document, URLSearchParams}};
}

test('the search page script submits only an exact, verified prefill', () => {
  const url = '?tripType=ROUND_TRIP&originCity=BOS&destinationCity=AMS&departureDate=2027-03-10' +
    '&returnDate=2027-03-17&paxCount=2&awardTravel=true';
  const ok = searchContext({search: url});
  assert.equal(searchScript.runInNewContext(ok.context).status, 'submitted');
  assert.equal(ok.clicked.length, 1);
  // A mounting search app is retried, never repaired.
  for (const variant of [searchContext({search: url, checked: false}), searchContext({search: url, disabled: true}),
      searchContext({search: url, text: 'BOS Origin JFK Destination'}), searchContext({search: url, party: null}),
      searchContext({search: '?tripType=ROUND_TRIP&originCity=BOS&destinationCity=ABS&departureDate=2027-03-10&returnDate=2027-03-17&paxCount=2&awardTravel=true'})]) {
    assert.equal(searchScript.runInNewContext(variant.context).status, 'pending');
    assert.equal(variant.clicked.length, 0);
  }
  // A URL or rendered party that does not describe the bounded search is refused outright.
  for (const variant of [searchContext({search: url + '&x=1'}),
      searchContext({search: url.replace('awardTravel=true', 'awardTravel=false')}),
      searchContext({search: url, party: 1}), searchContext({search: url.replace('paxCount=2', 'paxCount=0')})]) {
    assert.equal(searchScript.runInNewContext(variant.context).status, 'unavailable');
    assert.equal(variant.clicked.length, 0);
  }
});

function resultsContext(cards, {path = '/flightsearch/search-results', price = 'Fares are round-trip per passenger, including taxes and fees.', party = 2} = {}) {
  const values = {
    'flight-context-info-airport-codes': {innerText: 'BOS AMS'},
    'flight-context-info-date': {innerText: 'Wed, Mar 10, 2027'},
    'flight-context-info-price-disclaimer': {innerText: price},
    'flight-context-info': {},
  };
  const document = {
    visibilityState: 'visible',
    querySelector: selector => selector === '.nav-slim__passenger'
      ? (party ? {innerText: `${party} Passengers`} : null)
      : values[/\[data-testid="([^"]+)"\]/.exec(selector)?.[1]] ?? null,
    querySelectorAll: selector => selector === '[data-testid="flight-card"]' ? cards : [],
  };
  return {location: {origin: site, pathname: path}, window: {}, document};
}

function fareCell(brand, {miles, tax} = {}) {
  if (!brand) {
    return {
      innerText: 'Not Offered',
      querySelector: selector => selector === '.brand-name' ? {innerText: ''}
        : selector === '.available-fare-cell-body' ? {innerText: 'Not Offered'} : null,
    };
  }
  const body = `From Actual Fare ${miles} miles + $ ${tax} Round Trip Card Members 60,000 + $ ${tax}`;
  return {
    innerText: `${brand} ${body}`,
    querySelector: selector => selector === '.brand-name' ? {innerText: brand}
      : selector === '.available-fare-cell-body' ? {innerText: body} : null,
  };
}

function card(text, designators = ['DL256'], fares = [{brand: 'Delta Main', miles: 77200, tax: 143}]) {
  const anchors = designators.map(d => ({textContent: ` ${d} `, childNodes: [{nodeType: 3, textContent: ` ${d} `}]}));
  const cells = fares.map(f => f ? fareCell(f.brand, f) : fareCell(''));
  return {
    innerText: text,
    parentElement: {nextElementSibling: {
      tagName: 'IDP-FARE-CELL-DESKTOP-ROW-WRAPPER',
      querySelectorAll: selector => selector === 'idp-fare-cell-desktop' ? cells : [],
    }},
    querySelectorAll: selector => selector === '[data-testid="flight-card-header-segment-logos"] a' ? anchors : [],
  };
}

test('the results reader extracts only verified nonstop fares and flags connections', () => {
  const context = resultsContext([
    card('Lowest Fare Nonstop Free Wi-Fi for SkyMiles Members DL256 6h 55m 7:20 pm 8:15 am Thu, Mar 11 BOS Nonstop AMS Details Seats', ['DL256'], [
      {brand: 'Delta Main', miles: 77200, tax: 143},
      {brand: 'Delta Comfort Classic', miles: 122900, tax: 143},
      {brand: 'Delta Premium Select Classic', miles: 222100, tax: 143},
      {brand: 'Delta One® Classic', miles: 682500, tax: 143},
    ]),
    // Partner-operated nonstop: sold cabins are read and blank cells are skipped.
    card('Nonstop KL618 1 6h 50m 8:55 pm 9:45 am Thu, Mar 11 BOS Nonstop AMS 1 Operated by KLM Royal Dutch Airlines. Details Seats', ['KL618'], [
      {brand: 'Economy', miles: 106200, tax: 143}, null, {brand: 'Premium Comfort', miles: 222100, tax: 143}, null,
    ]),
    // No arrival day is printed for a same-day arrival.
    card('Nonstop Free Wi-Fi for SkyMiles Members DL479 6h 33m 6:10 am 9:43 am BOS Nonstop AMS Details Seats', ['DL479'], [
      {brand: 'Delta Main', miles: 65600, tax: 12},
    ]),
    // A connection carries one anchor per segment and is retained as a gap.
    card('Lowest Fare Free Wi-Fi for SkyMiles Members DL2222 , DL132 11h 5m 12:55 pm 6:00 am Thu, Mar 11 BOS DTW 1h 3m AMS Details Seats', ['DL2222', 'DL132']),
  ]);
  context.window = context.window; context.window.top = context.window;
  const result = controlScript.runInNewContext(context);
  assert.equal(result.status, 'observed');
  assert.deepEqual(JSON.parse(JSON.stringify(result.context)), {origin: 'BOS', destination: 'AMS', date: '2027-03-10', party: 2});
  assert.deepEqual(JSON.parse(JSON.stringify(result.rows)), [
    {operating: 'DL256', miles: 77200, taxesMinor: 14300, brand: 'delta-main',
      departure: '19:20', arrival: '08:15', arrivalDate: '2027-03-11'},
    {operating: 'DL256', miles: 122900, taxesMinor: 14300, brand: 'delta-comfort',
      departure: '19:20', arrival: '08:15', arrivalDate: '2027-03-11'},
    {operating: 'DL256', miles: 222100, taxesMinor: 14300, brand: 'delta-premium-select',
      departure: '19:20', arrival: '08:15', arrivalDate: '2027-03-11'},
    {operating: 'DL256', miles: 682500, taxesMinor: 14300, brand: 'delta-one',
      departure: '19:20', arrival: '08:15', arrivalDate: '2027-03-11'},
    {operating: 'KL618', miles: 106200, taxesMinor: 14300, brand: 'economy',
      departure: '20:55', arrival: '09:45', arrivalDate: '2027-03-11'},
    {operating: 'KL618', miles: 222100, taxesMinor: 14300, brand: 'premium-comfort',
      departure: '20:55', arrival: '09:45', arrivalDate: '2027-03-11'},
    {operating: 'DL479', miles: 65600, taxesMinor: 1200, brand: 'delta-main',
      departure: '06:10', arrival: '09:43', arrivalDate: '2027-03-10'}]);
  assert.deepEqual(JSON.parse(JSON.stringify(result.gaps)), ['connections-not-read']);

  const unknown = resultsContext([
    card('Nonstop DL256 6h 55m 7:20 pm 8:15 am Thu, Mar 11 BOS Nonstop AMS Details Seats', ['DL256'], [
      {brand: 'Delta Mystery', miles: 77200, tax: 143}]),
  ]);
  unknown.window = {}; unknown.window.top = unknown.window;
  const unknownResult = controlScript.runInNewContext(unknown);
  assert.equal(unknownResult.status, 'observed');
  assert.deepEqual(JSON.parse(JSON.stringify(unknownResult.rows)), []);
  assert.deepEqual(JSON.parse(JSON.stringify(unknownResult.gaps)), ['unrecognized-offers']);

  const empty = resultsContext([]);
  empty.window = {top: empty.window}; empty.window.top = empty.window;
  assert.equal(controlScript.runInNewContext(empty).status, 'pending');

  const noPartyScope = resultsContext([], {price: 'Fares are round-trip including taxes and fees.'});
  noPartyScope.window = {}; noPartyScope.window.top = noPartyScope.window;
  assert.equal(controlScript.runInNewContext(noPartyScope).status, 'pending');

  const wrongPath = resultsContext([]);
  wrongPath.location.pathname = '/flightsearch/book-a-flight'; wrongPath.window = {}; wrongPath.window.top = wrongPath.window;
  assert.equal(controlScript.runInNewContext(wrongPath).status, 'unavailable');

  // Absent passenger context stays pending; a different party is captured, not guessed.
  const noParty = resultsContext([]);
  noParty.window = {}; noParty.window.top = noParty.window;
  assert.equal(controlScript.runInNewContext(noParty).status, 'pending');
  const otherParty = resultsContext([card('Nonstop DL256 6h 55m 7:20 pm 8:15 am Thu, Mar 11 BOS Nonstop AMS Details Seats')], {party: 1});
  otherParty.window = {}; otherParty.window.top = otherParty.window;
  assert.equal(controlScript.runInNewContext(otherParty).context.party, 1);
});
