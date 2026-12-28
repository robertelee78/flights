// Only the signed containing application can issue requests on this port.
// No content script, page listener, browser history or unrelated tab access.
(() => {
  const host = 'com.flights.concierge';
  const pages = new Map([
    ['https://www.delta.com', 'https://www.delta.com/flightsearch/book-a-flight'],
    ['https://www.virginatlantic.com', 'https://www.virginatlantic.com/'],
  ]);
  const send = message => flightTransport.sendNativeMessage(host, message);
  async function receive(id) {
    if (typeof id !== 'string' || !/^[0-9a-f-]{36}$/i.test(id)) return;
    const request = await send({ action: 'resolve', id });
    if (request?.status !== 'check-permission' || !pages.has(request.site)) return;
    const nonce = await flightPermissions.current(request.site);
    if (!nonce) return send({ action: 'unavailable', id });
    const claim = await send({ action: 'claim', id, nonce });
    if (claim?.status !== 'open' || claim.site !== request.site) return;
    if (await flightPermissions.current(request.site) !== nonce) return send({ action: 'failed', id, nonce });
    let tab;
    try {
      tab = await browser.tabs.create({ url: pages.get(request.site), active: true });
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
