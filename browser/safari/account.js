// The only page script is a packaged, one-shot check. Do not attach a page
// listener, read arbitrary text, or keep an observer running during sign-in.
function accountControls(tabs, permissions, transport) {
  function valid(tab, id, site) {
    if (!tab || tab.id !== id || tab.incognito || !tab.active || tab.status !== 'complete') return false;
    try { return new URL(tab.url).origin === site; } catch { return false; }
  }
  async function observe(id, site, nonce) {
    const denied = { action: 'off-origin' };
    if (!Number.isSafeInteger(id) || id < 1 || !nonce || !permissions.sites.has(site)) return denied;
    const current = async () => await permissions.current(site) === nonce && valid(await tabs.get(id), id, site);
    if (!await current()) return denied;
    const results = await tabs.executeScript(id, { file: 'account-control.js', runAt: 'document_idle' });
    if (!await current()) return denied;
    if (results?.length !== 1) return { action: 'unavailable-control' };
    const result = results[0];
    if (['auth-required', 'ambiguous', 'off-origin'].includes(result?.status)) return { action: result.status };
    if (result?.status !== 'observed' || result.site !== site || !/^[a-f0-9]{64}$/.test(result.fingerprint)) {
      return { action: 'unavailable-control' };
    }
    return { action: 'observed', fingerprint: result.fingerprint };
  }
  async function remember(site) {
    const [tab] = await tabs.query({active: true, currentWindow: true});
    const nonce = await permissions.current(site);
    const result = await observe(tab?.id, site, nonce);
    if (result.action !== 'observed') return result.action;
    const reply = await transport.sendNativeMessage('com.flights.concierge', {
      action: 'remember', site, nonce, fingerprint: result.fingerprint,
    });
    return reply?.status;
  }
  async function match(id, site, nonce) {
    // Only wait for this newly created tab's navigation. Never enumerate tabs or
    // watch a login. Stop on a redirect, lost activation or revoked permission.
    const end = performance.now() + 18000;
    while (performance.now() < end) {
      const tab = await tabs.get(id);
      if (tab?.id !== id || !tab.active || tab.incognito) return { action: 'off-origin' };
      if (tab.url && tab.url !== 'about:blank' && new URL(tab.url).origin !== site) return { action: 'off-origin' };
      if (tab.status === 'complete' && tab.url !== 'about:blank') return observe(id, site, nonce);
      await new Promise(resolve => setTimeout(resolve, 250));
    }
    return { action: 'unavailable-control' };
  }
  return { remember, match };
}
if (typeof module !== 'undefined') module.exports = { accountControls };
if (typeof browser !== 'undefined') globalThis.flightAccounts = accountControls(browser.tabs, flightPermissions, flightTransport);
