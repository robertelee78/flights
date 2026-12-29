// Safari separates extension instances by profile but shares site permissions.
// Its safari-web-extension:// hostname changes on every browser launch, so the
// extension keeps one random identifier in this profile's local storage. That
// identifier binds a site enrollment to the same extension profile across
// restarts; no page URL, account or network value is ever used.
(() => {
  const KEY = 'flightInstance';
  const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  const valid = value => typeof value === 'string' && UUID.test(value);
  let pending = null;

  async function instance() {
    if (typeof browser.extension.inIncognitoContext !== 'undefined' && browser.extension.inIncognitoContext) return null;
    const local = browser.storage.local;
    const stored = (await local.get(KEY))[KEY];
    if (valid(stored)) return stored;
    const fresh = crypto.randomUUID();
    if (!valid(fresh)) throw new Error('instance identifier');
    // Another extension context may have stored an identifier concurrently.
    const existing = (await local.get(KEY))[KEY];
    if (valid(existing)) return existing;
    await local.set({ [KEY]: fresh });
    const confirmed = (await local.get(KEY))[KEY];
    if (!valid(confirmed)) throw new Error('instance storage');
    return confirmed;
  }

  function current() {
    if (!pending) {
      pending = instance().catch(error => {
        pending = null;
        throw error;
      });
    }
    return pending;
  }

  globalThis.flightTransport = {
    sendNativeMessage(host, message) {
      return current().then(instance => browser.runtime.sendNativeMessage(host, { ...message, instance }));
    },
  };
})();
