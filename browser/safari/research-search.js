/* One-shot isolated-world expression on the bounded, pre-filled Delta award
 * search page. It verifies only the URL parameters it was opened with and the
 * rendered pre-fill (origin, destination, award toggle) and presses the single
 * "Find Flights" control. It types nothing, reads no account data, attaches no
 * listener and leaves no state. A mismatch is reported instead of repaired.
 */
(function submitResearchSearch() {
  try {
    if (location.origin !== 'https://www.delta.com') return { status: 'off-origin' };
    if (location.pathname !== '/flightsearch/book-a-flight') return { status: 'unavailable' };
    const params = new URLSearchParams(location.search);
    const required = ['tripType', 'originCity', 'destinationCity', 'departureDate', 'returnDate', 'paxCount', 'awardTravel'];
    if (required.some(key => !params.has(key)) || [...params.keys()].length !== required.length) {
      return { status: 'unavailable' };
    }
    const trip = params.get('tripType');
    if (!['ROUND_TRIP', 'ONE_WAY'].includes(trip) || params.get('awardTravel') !== 'true') return { status: 'unavailable' };
    const origin = params.get('originCity'), destination = params.get('destinationCity');
    if (!/^[A-Z]{3}$/.test(origin || '') || !/^[A-Z]{3}$/.test(destination || '') || origin === destination) {
      return { status: 'unavailable' };
    }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(params.get('departureDate') || '')) return { status: 'unavailable' };
    if (trip === 'ROUND_TRIP' && !/^\d{4}-\d{2}-\d{2}$/.test(params.get('returnDate') || '')) return { status: 'unavailable' };
    const toggle = document.querySelector('#shopMiles');
    if (!toggle || toggle.checked !== true) return { status: 'unavailable' };
    const text = (document.body.innerText || '').replace(/\s+/g, ' ');
    if (!text.includes(origin + ' Origin') || !text.includes(destination + ' Destination')) return { status: 'unavailable' };
    if (trip === 'ONE_WAY' && !text.includes('One Way')) return { status: 'unavailable' };
    if (trip === 'ROUND_TRIP' && !text.includes('Round Trip')) return { status: 'unavailable' };
    const button = document.querySelector('#findFilghtsCta');
    if (!button || button.disabled || typeof button.click !== 'function') return { status: 'unavailable' };
    button.click();
    return { status: 'submitted' };
  } catch {
    return { status: 'unavailable' };
  }
})()
