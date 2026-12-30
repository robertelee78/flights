/* One-shot isolated-world expression on Delta's award search results page.
 * Reads only the approved flight-card, fare-cell and context controls and
 * returns plain, sanitized values. No globals, listeners, storage, network,
 * navigation or event handlers remain. Hidden, partial, duplicated or
 * unrecognized fares are reported as gaps rather than guessed.
 *
 * LIVE OBSERVED SITE CONTRACT (Delta, 2026-12-30):
 *   /flightsearch/search-results?cacheKeySuffix=…
 *     [data-testid="flight-context-info-airport-codes"] "BOS AMS"
 *     [data-testid="flight-context-info-date"] "Wed, Mar 10, 2027"
 *     [data-testid="flight-context-info-price-disclaimer"] "Fares are … per passenger …"
 *     .nav-slim__passenger "2 Passengers" (the rendered whole-party count)
 *     [data-testid="flight-card"] inside IDP-MACH-CORE-FLIGHT-CARD with header
 *       logos a "DL256", "Nonstop", times "7:20 pm" "8:15 am", arrival
 *       "Thu, Mar 11", route "BOS Nonstop AMS". Its next sibling,
 *       idp-fare-cell-desktop-row-wrapper, holds one idp-fare-cell-desktop per
 *       cabin: .brand-name "Delta Main" / "Delta Comfort Classic" /
 *       "Delta Premium Select Classic" / "Delta One® Classic" and
 *       .available-fare-cell-body "From Actual Fare 77,200 miles + $ 143 Round Trip".
 *       A partner nonstop shows "Economy" / "Premium Comfort" and blank cells.
 * Only nonstop single-segment cards with recognized cabins and one actual fare
 * per cell are read; connections, split tickets and unknown cabins stay gaps.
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
    const partyMatch = /^([1-9]) Passengers?$/.exec(textOf('.nav-slim__passenger'));
    // Results render after the document reports complete; absent context is not a refusal.
    if (!document.querySelector('[data-testid="flight-context-info"]') ||
        codes.length !== 2 || !codes.every(code => /^[A-Z]{3}$/.test(code)) ||
        !dateMatch || !Object.hasOwn(MONTHS, dateMatch[1]) || !partyMatch ||
        !/per passenger/i.test(disclaimer)) return { status: 'pending' };
    const year = Number(dateMatch[3]), contextMonth = MONTHS[dateMatch[1]], contextDay = Number(dateMatch[2]);
    const context = {
      origin: codes[0], destination: codes[1],
      date: `${dateMatch[3]}-${contextMonth}-${String(contextDay).padStart(2, '0')}`,
      party: Number(partyMatch[1]),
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

    const brandToken = value => {
      const label = squash(value).toLowerCase().replace(/®/g, '').replace(/\s+/g, ' ').trim();
      if (/^delta main\b/.test(label)) return 'delta-main';
      if (/^delta comfort\b/.test(label)) return 'delta-comfort';
      if (/^delta premium select\b/.test(label)) return 'delta-premium-select';
      if (/^delta one\b/.test(label)) return 'delta-one';
      if (/^delta first\b/.test(label)) return 'delta-first';
      if (/^premium comfort\b/.test(label)) return 'premium-comfort';
      if (/^premium economy\b/.test(label)) return 'premium-economy';
      if (/^(economy|premium|business|first)\b/.test(label)) return label.split(' ')[0];
      return null;
    };

    const cards = [...document.querySelectorAll('[data-testid="flight-card"]')];
    if (!cards.length) return { status: 'pending' };
    const rows = [];
    const gaps = new Set();
    let connections = 0, unresolved = 0;
    for (const card of cards.slice(0, 60)) {
      if (rows.length >= 30) { gaps.add('offer-limit'); break; }
      const text = squash(card.innerText);
      const anchors = [...card.querySelectorAll('[data-testid="flight-card-header-segment-logos"] a')];
      // A connection lists one anchor per segment; that is never one nonstop fare.
      if (anchors.length > 1 || /\b\d+ Stops?\b/.test(text)) { connections++; continue; }
      if (anchors.length !== 1 || !/(?:^|\s)Nonstop(?=\s)/.test(text)) { unresolved++; continue; }
      const designator = squash([...anchors[0].childNodes]
        .filter(node => node.nodeType === 3).map(node => node.textContent).join(''));
      if (designator.length > 8 ||
          !/^[A-Z0-9]{2}\d{1,4}[A-Z]?$/.test(designator) || !/[A-Z]/.test(designator.slice(0, 2))) {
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
      const wrapper = card.parentElement && card.parentElement.nextElementSibling;
      const cells = wrapper && wrapper.tagName === 'IDP-FARE-CELL-DESKTOP-ROW-WRAPPER'
        ? [...wrapper.querySelectorAll('idp-fare-cell-desktop')]
        : [...card.querySelectorAll('[data-testid="fare-cell-mobile"]')];
      let observed = 0;
      for (const cell of cells.slice(0, 8)) {
        // A cabin this flight does not sell renders "Not Offered" or "Sold Out" with no brand label.
        const brandLabel = squash(cell.querySelector('.brand-name')?.innerText || '');
        if (!brandLabel) continue;
        observed++;
        const body = squash(cell.querySelector('.available-fare-cell-body')?.innerText || cell.innerText || '');
        const brand = brandToken(brandLabel);
        const fare = /From Actual Fare\s+([\d][\d,]*)\s+miles\s*\+\s*\$\s*([\d,]+)/.exec(body);
        if (!brand || !fare) { unresolved++; continue; }
        const miles = Number(fare[1].replaceAll(',', ''));
        const taxesMinor = Number(fare[2].replaceAll(',', '')) * 100;
        if (!Number.isSafeInteger(miles) || !Number.isSafeInteger(taxesMinor) || rows.length >= 30) {
          unresolved++; continue;
        }
        rows.push({ operating: designator, miles, taxesMinor, brand,
                    departure, arrival, arrivalDate });
      }
      if (!observed) unresolved++;
    }
    if (connections) gaps.add('connections-not-read');
    if (unresolved) gaps.add('unrecognized-offers');
    return { status: 'observed', context, rows, gaps: [...gaps] };
  } catch {
    return { status: 'unavailable' };
  }
})()
