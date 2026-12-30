// One attended, read-only account inquiry. Confirm the locally bound account on
// the signed-in overview first, then perform only the specified reversible
// search and return a bounded, sanitized, normalized capture. Authentication is
// never started here: a signed-out overview stops the read and detaches.
function researchControls(tabs, transport, accounts) {
  const sites = {
    'https://www.delta.com': {
      account: 'https://www.delta.com/myskymiles/overview',
      signin: '/skymiles/login',
      book: 'https://www.delta.com/flightsearch/book-a-flight',
      results: '/flightsearch/search-results',
      search(inquiry) {
        const params = new URLSearchParams({
          tripType: inquiry.returnDate ? 'ROUND_TRIP' : 'ONE_WAY',
          originCity: inquiry.origin, destinationCity: inquiry.destination,
          departureDate: inquiry.outbound, returnDate: inquiry.returnDate,
          paxCount: String(inquiry.adults), awardTravel: 'true',
        });
        return this.book + '?' + params.toString();
      },
    },
  };
  const NORMALIZED = {
    'delta main': 'economy', 'delta comfort': 'premium', 'delta comfort+': 'premium',
    'delta premium select': 'premium', 'delta one': 'business', 'delta first': 'first',
    'premium comfort': 'premium', 'premium economy': 'premium',
    economy: 'economy', premium: 'premium', business: 'business', first: 'first',
  };
  const CABINS = ['economy', 'premium', 'business', 'first'];
  const DAY = /^\d{4}-\d{2}-\d{2}$/;
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  // Safari's executeScript can stay pending across an SPA transition; a stalled
  // injection is treated as not ready so the bounded retry or refusal can finish.
  const limited = (work, ms) => new Promise(resolve => {
    let done = false, timer;
    const finish = value => { if (!done) { done = true; clearTimeout(timer); resolve(value); } };
    timer = setTimeout(() => finish(null), ms);
    Promise.resolve().then(work).then(finish, () => finish(null));
  });
  const token = (value, max, letters = 'abcdefghijklmnopqrstuvwxyz0123456789-') =>
    typeof value === 'string' && value.length > 0 && value.length <= max &&
    [...value].every(c => letters.includes(c));
  const designator = value => typeof value === 'string' && value.length <= 8 &&
    /^[A-Z0-9]{2}\d{1,4}[A-Z]?$/.test(value) && /^.*[A-Z].*$/.test(value.slice(0, 2));

  function bounded(site, inquiry) {
    return Object.hasOwn(sites, site) && site === 'https://www.delta.com' &&
      inquiry && typeof inquiry === 'object' && inquiry.kind === 'awards' && inquiry.market === 'US' &&
      Array.isArray(inquiry.children) && inquiry.children.length === 0 &&
      Number.isSafeInteger(inquiry.adults) && inquiry.adults >= 1 && inquiry.adults <= 9 &&
      CABINS.includes(inquiry.cabin) &&
      typeof inquiry.origin === 'string' && /^[A-Z]{3}$/.test(inquiry.origin) &&
      typeof inquiry.destination === 'string' && /^[A-Z]{3}$/.test(inquiry.destination) &&
      inquiry.origin !== inquiry.destination &&
      typeof inquiry.outbound === 'string' && DAY.test(inquiry.outbound) &&
      typeof inquiry.returnDate === 'string' &&
      (inquiry.returnDate === '' || (DAY.test(inquiry.returnDate) && inquiry.returnDate > inquiry.outbound));
  }

  function normalize(inquiry, capture) {
    const context = capture.context || {};
    if (context.origin !== inquiry.origin || context.destination !== inquiry.destination ||
        context.date !== inquiry.outbound || context.party !== inquiry.adults) return null;
    const gaps = new Set((capture.gaps || []).filter(gap => token(gap, 40)));
    if (Array.isArray(capture.rows) && capture.rows.length === 0) gaps.add('no-observed-offer');
    const offers = [];
    for (const row of (capture.rows || []).slice(0, 30)) {
      if (offers.length >= 30) break;
      if (!row || Object.keys(row).sort().join() !== 'arrival,arrivalDate,brand,departure,miles,operating,taxesMinor') {
        return null;
      }
      const { miles, taxesMinor, brand, operating, departure, arrival, arrivalDate } = row;
      const cabin = token(brand, 40) ? NORMALIZED[brand.replace(/-/g, ' ')] : undefined;
      if (!Number.isSafeInteger(miles) || miles < 0 || miles > 10_000_000 ||
          !Number.isSafeInteger(taxesMinor) || taxesMinor < 0 || taxesMinor > 10_000_000 ||
          !cabin || !CABINS.includes(cabin) || !designator(operating) ||
          !/^([01]\d|2[0-3]):[0-5]\d$/.test(departure || '') || !/^([01]\d|2[0-3]):[0-5]\d$/.test(arrival || '') ||
          !DAY.test(arrivalDate || '') || arrivalDate < inquiry.outbound) return null;
      const offerGaps = (Array.isArray(row.gaps) ? row.gaps : []).filter(gap => token(gap, 40));
      if (cabin !== inquiry.cabin) offerGaps.push('cabin-mismatch');
      const points = miles * inquiry.adults, taxes = taxesMinor * inquiry.adults;
      if (!Number.isSafeInteger(points) || points > 1_000_000_000 || taxes > 1_000_000_000) return null;
      offers.push({
        id: 'offer-' + (offers.length + 1), points, displayed_points: points,
        currency: 'USD', taxes_minor: taxes,
        legs: [{ date: inquiry.outbound, operating, marketed: '', cabin, brand,
                 departure, arrival, arrival_date: arrivalDate, stops: 0 }],
        gaps: [...new Set(offerGaps)],
      });
    }
    if (inquiry.returnDate) gaps.add('return-not-selected');
    return { offers, gaps: [...gaps] };
  }

  async function start(id, site, nonce, inquiryText) {
    const send = (action, extra = {}) => transport.sendNativeMessage('com.flights.concierge', { action, id, nonce, ...extra });
    try {
    let inquiry;
    try { inquiry = JSON.parse(inquiryText); } catch { return send('failed'); }
    const contract = sites[site];
    if (!contract || !bounded(site, inquiry)) return send('unsupported');

    // 1. Confirm the locally bound account on the signed-in overview page.
    let tab;
    try { tab = await tabs.create({ url: contract.account, active: true }); } catch { return send('failed'); }
    if (!Number.isSafeInteger(tab?.id) || tab.id < 1) return send('failed');
    const account = await accounts.match(tab.id, site, nonce);
    if (account.action !== 'observed') {
      // Delta's own sign-in redirect on the overview is the account requirement;
      // an expired session is reported as auth-required, not as a broken page.
      if (account.action === 'unavailable-control') {
        try {
          const current = await tabs.get(tab.id);
          const redirected = new URL(current.url);
          if (redirected.origin === site && redirected.pathname === contract.signin) return send('auth-required');
        } catch {}
      }
      return send(account.action);
    }
    const confirmation = await transport.sendNativeMessage('com.flights.concierge', {
      action: 'research-account', id, nonce, fingerprint: account.fingerprint,
    });
    // A mismatch finalizes the grant natively; nothing further is attempted.
    if (confirmation?.status !== 'matched') return;

    // 2. Navigate the same tab to the bounded, pre-filled search page.
    try { await tabs.update(tab.id, { url: contract.search(inquiry) }); } catch { return send('failed'); }
    const end = performance.now() + 45000;
    let complete = false;
    while (performance.now() < end) {
      const current = await tabs.get(tab.id);
      if (!current || current.id !== tab.id || !current.active || current.incognito) return send('off-origin');
      let url;
      try { url = new URL(current.url); } catch { url = null; }
      if (!url || url.origin !== site) return send('off-origin');
      if (current.status === 'complete' && url.pathname === new URL(contract.book).pathname) { complete = true; break; }
      await sleep(250);
    }
    if (!complete) return send('unavailable-control');
    // The search app can finish loading before its controls are rendered; a
    // bounded retry waits for the verified pre-fill without typing or fixing it.
    let submitted = false;
    while (performance.now() < end) {
      const current = await tabs.get(tab.id);
      if (!current || current.id !== tab.id || !current.active || current.incognito) return send('off-origin');
      let url;
      try { url = new URL(current.url); } catch { url = null; }
      if (!url || url.origin !== site) return send('off-origin');
      if (url.pathname === contract.results) { submitted = true; break; }
      const result = await limited(() => tabs.executeScript(tab.id, { file: 'research-search.js', runAt: 'document_idle' }), 5000);
      const outcome = Array.isArray(result) && result.length === 1 ? result[0]?.status : null;
      if (outcome === 'submitted') { submitted = true; break; }
      if (outcome && outcome !== 'pending') return send(outcome === 'off-origin' ? 'off-origin' : 'unavailable-control');
      await sleep(400);
    }
    if (!submitted) return send('unavailable-control');

    // 3. Wait for the specified results page and read one bounded capture.
    const resultsEnd = performance.now() + 45000;
    let settled = null;
    while (performance.now() < resultsEnd) {
      const current = await tabs.get(tab.id);
      if (!current || current.id !== tab.id || !current.active || current.incognito) return send('off-origin');
      let url;
      try { url = new URL(current.url); } catch { url = null; }
      if (!url || url.origin !== site) return send('off-origin');
      if (current.status === 'complete' && url.pathname === contract.results) {
        if (settled === null) settled = performance.now();
        const read = await limited(() => tabs.executeScript(tab.id, { file: 'research-control.js', runAt: 'document_idle' }), 5000);
        const capture = Array.isArray(read) && read.length === 1 ? read[0] : null;
        if (capture?.status === 'observed') {
          const evidence = normalize(inquiry, capture);
          if (!evidence) return send('failed');
          return send('researched', { inquiry: inquiryText, evidence: JSON.stringify(evidence) });
        }
        if (capture?.status && capture.status !== 'pending') {
          return send(capture.status === 'unavailable' ? 'unavailable-control' : capture.status);
        }
        if (performance.now() - settled > 30000) return send('unavailable-control');
      }
      await sleep(400);
    }
    return send('unavailable-control');
    } catch { return send('failed'); }
  }
  return { start, normalize, bounded };
}
if (typeof module !== 'undefined') module.exports = { researchControls };
if (typeof browser !== 'undefined') globalThis.flightResearch = researchControls(browser.tabs, flightTransport, flightAccounts);
