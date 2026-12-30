// Only the signed containing application can issue requests on this port.
// No persistent content script, browser history or unrelated tab access.
(() => {
  const host = 'com.flights.concierge';
  const pages = new Map([
    ['https://www.delta.com', {open: 'https://www.delta.com/flightsearch/book-a-flight',
      account: 'https://www.delta.com/myskymiles/overview'}],
    ['https://www.virginatlantic.com', {open: 'https://www.virginatlantic.com/',
      account: 'https://www.virginatlantic.com/flying-club/account/overview'}],
  ]);
  const send = message => flightTransport.sendNativeMessage(host, message);
  async function receive(id) {
    if (typeof id !== 'string' || !/^[0-9a-f-]{36}$/i.test(id)) return;
    const request = await send({ action: 'resolve', id });
    if (request?.status !== 'check-permission' || !pages.has(request.site)) return;
    const nonce = await flightPermissions.current(request.site);
    if (!nonce) return send({ action: 'unavailable', id });
    const claim = await send({ action: 'claim', id, nonce });
    if (claim?.status === 'research' && claim.site === request.site) {
      if (await flightPermissions.current(request.site) !== nonce) return send({ action: 'failed', id, nonce });
      return flightResearch.start(id, claim.site, nonce, claim.inquiry);
    }
    if (!['open', 'inspect', 'match'].includes(claim?.status) || claim.site !== request.site) return;
    if (await flightPermissions.current(request.site) !== nonce) return send({ action: 'failed', id, nonce });
    let tab;
    try {
      const url = claim.status === 'open' ? pages.get(request.site).open : pages.get(request.site).account;
      tab = await browser.tabs.create({ url, active: true });
      if (claim.status !== 'open') {
        const result = await flightAccounts.match(tab.id, request.site, nonce);
        if (claim.status === 'inspect') {
          return send({ action: result.action === 'observed' ? 'control-visible' : result.action, id, nonce });
        }
        return send({ ...result, id, nonce });
      }
    } catch {
      return send({ action: 'failed', id, nonce });
    }
    // Creating a tab does not certify the loaded page, account or fare.
    return send({ action: Number.isSafeInteger(tab?.id) && tab.id > 0 ? 'opened' : 'failed', id, nonce });
  }
  // Retain the native port for the lifetime of the background page. A listener
  // on a function-local port alone can be collected once startup has finished.
  globalThis.flightNativePort = browser.runtime.connectNative(host);
  flightNativePort.onMessage.addListener(message => receive(message?.userInfo?.id ?? message?.id ?? message?.message?.id));
  send({ action: 'bridge-ready' }).then(reply => {
    if (reply?.status === 'ready' && Array.isArray(reply.checks)) {
      for (const id of reply.checks) receive(id);
    }
  });
})();
