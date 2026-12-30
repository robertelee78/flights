/* One-shot isolated-world expression on Delta's award search results page.
 * Reads only the approved flight-card and context controls and returns plain,
 * sanitized values. No globals, listeners, storage, network, navigation or
 * event handlers remain. Hidden, partial, duplicated or unrecognized fares are
 * reported as gaps rather than guessed.
 *
 * LIVE OBSERVED SITE CONTRACT (Delta, 2026-12-29):
 *   /flightsearch/search-results?cacheKeySuffix=…
 *     [data-testid="flight-context-info-airport-codes"] "BOS AMS"
 *     [data-testid="flight-context-info-date"] "Wed, Mar 10, 2027"
 *     [data-testid="flight-context-info-price-disclaimer"] "Fares are … per passenger …"
 *     [data-testid="flight-card"] with header logos a "DL256", badges "Nonstop",
 *       times "7:20 pm" "8:15 am", arrival "Thu, Mar 11", route "BOS Nonstop AMS",
 *       fare "… Delta Main Round Trip From Actual Fare 77,200 miles + $ 144"
 * Only nonstop single-designator cards with exactly one valid fare are read;
 * connections, split tickets and unknown cabins stay explicit gaps.
 */
(function readResearchResults() {
  try {
    if (location.origin !== 'https://www.delta.com') return { status: 'off-origin' };
    if (location.pathname !== '/flightsearch/search-results') return { status: 'unavailable' };
    // The observed tab may legitimately be behind the terminal the traveler uses.
    if (window.top !== window) return { status: 'unavailable' };
    const MONTHS = { Jan: '01', Feb: '02', Mar: '03', Apr: '04', May: '05', Jun: '06',
                     Jul: '07', Aug: '08', Sep: '09', Oct: '10', Nov: '11', Dec: '12' };
    const squash = value => String(value || '').replace(/\s+/g, ' ').trim();
    const textOf = selector => squash(document.querySelector(selector)?.innerText || '');
    const codes = textOf('[data-testid="flight-context-info-airport-codes"]').split(' ');
    const dateMatch = /^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), ([A-Z][a-z]{2}) (\d{1,2}), (\d{4})$/
      .exec(textOf('[data-testid="flight-context-info-date"]'));
    const disclaimer = textOf('[data-testid="flight-context-info-price-disclaimer"]');
    // Results render after the document reports complete; absent context is not a refusal.
    if (!document.querySelector('[data-testid="flight-context-info"]') ||
        codes.length !== 2 || !codes.every(code => /^[A-Z]{3}$/.test(code)) ||
        !dateMatch || !Object.hasOwn(MONTHS, dateMatch[1]) ||
        !/per passenger/i.test(disclaimer)) return { status: 'pending' };
    const year = Number(dateMatch[3]), contextMonth = MONTHS[dateMatch[1]], contextDay = Number(dateMatch[2]);
    const context = {
      origin: codes[0], destination: codes[1],
      date: `${dateMatch[3]}-${contextMonth}-${String(contextDay).padStart(2, '0')}`,
    };

    const clock = value => {
      const match = /^(\d{1,2}):(\d{2}) (am|pm)$/.exec(value || '');
      if (!match) return null;
      let hour = Number(match[1]);
      if (hour < 1 || hour > 12) return null;
      if (match[3] === 'pm' && hour !== 12) hour += 12;
      if (match[3] === 'am' && hour === 12) hour = 0;
      return String(hour).padStart(2, '0') + ':' + match[2];
    };
    const monthDay = (monthText, dayText) => {
      const month = MONTHS[monthText];
      if (!month) return null;
      const day = Number(dayText);
      if (!(day >= 1 && day <= 31)) return null;
      const rollover = month < contextMonth || (month === contextMonth && day < contextDay);
      return `${year + (rollover ? 1 : 0)}-${month}-${String(day).padStart(2, '0')}`;
    };

    const cards = [...document.querySelectorAll('[data-testid="flight-card"]')];
    if (!cards.length) return { status: 'pending' };
    const rows = [];
    const gaps = new Set();
    let connections = 0, unresolved = 0;
    for (const card of cards.slice(0, 60)) {
      const text = squash(card.innerText);
      const stopMatch = /(?:^|\s)(Nonstop|(\d+) Stops?)(?=\s)/.exec(text);
      if (!stopMatch) { unresolved++; continue; }
      if (stopMatch[1] !== 'Nonstop') { connections++; continue; }
      if (rows.length >= 30) { gaps.add('offer-limit'); break; }
      const designators = [...card.querySelectorAll('[data-testid="flight-card-header-segment-logos"] a')]
        .map(anchor => squash(anchor.textContent));
      if (designators.length !== 1 || designators[0].length > 8 ||
          !/^[A-Z0-9]{2}\d{1,4}[A-Z]?$/.test(designators[0]) || !/[A-Z]/.test(designators[0].slice(0, 2))) {
        unresolved++; continue;
      }
      const route = /(?:^|\s)([A-Z]{3}) Nonstop ([A-Z]{3})(?=\s)/.exec(text);
      if (!route || route[1] !== context.origin || route[2] !== context.destination) { unresolved++; continue; }
      const times = text.match(/\b(\d{1,2}:\d{2} (?:am|pm))\b/g) || [];
      const departure = clock(times[0]), arrival = clock(times[1]);
      if (!departure || !arrival) { unresolved++; continue; }
      const after = text.slice(text.indexOf(times[1]) + times[1].length);
      const arrivalMatch = /(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), ([A-Z][a-z]{2}) (\d{1,2})(?!\d)/.exec(after);
      // Delta prints an arrival day only when it differs from departure day.
      const arrivalDate = arrivalMatch ? monthDay(arrivalMatch[1], arrivalMatch[2]) : context.date;
      if (!arrivalDate) { unresolved++; continue; }
      const fares = [...text.matchAll(/([\d][\d,]*)\s+miles\s*\+\s*\$\s*([\d,]+)/g)];
      const brandMatch = /(Delta Main|Delta Comfort\+|Delta Comfort|Delta Premium Select|Delta One|Delta First|Premium Select|Premium Economy|Premium|Economy|Business|First)\s+(?:Round Trip|One Way)\s+From\b/.exec(text);
      if (fares.length !== 1 || !brandMatch) { unresolved++; continue; }
      const miles = Number(fares[0][1].replaceAll(',', ''));
      const taxesMinor = Number(fares[0][2].replaceAll(',', '')) * 100;
      const brand = squash(brandMatch[1]).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
      if (!Number.isSafeInteger(miles) || !Number.isSafeInteger(taxesMinor) || !/^[a-z][a-z0-9-]{0,39}$/.test(brand)) {
        unresolved++; continue;
      }
      rows.push({ operating: designators[0], miles, taxesMinor, brand,
                  departure, arrival, arrivalDate });
    }
    if (connections) gaps.add('connections-not-read');
    if (unresolved) gaps.add('unrecognized-offers');
    return { status: 'observed', context, rows, gaps: [...gaps] };
  } catch {
    return { status: 'unavailable' };
  }
})()
