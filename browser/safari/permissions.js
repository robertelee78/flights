/* Site permission only: never reads tabs, page content, accounts or credentials. */
(() => {
  const HOST = 'com.flights.concierge';
  const KEY_PREFIX = 'flightEnrollment:';
  const SITES = new Map([
    ['https://www.delta.com', 'Delta'],
    ['https://www.virginatlantic.com', 'Virgin Atlantic'],
  ]);
  const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

  function createPermissions(api, uuid) {
    const queues = new Map();
    const lost = new Set();
    const revisions = new Map();
    const listeners = new Set();
    const key = site => KEY_PREFIX + site;
    const origins = site => ({ origins: [`${site}/*`] });
    const revision = site => revisions.get(site) || 0;
    const notify = () => { for (const listener of listeners) listener(); };
    const invalidate = site => {
      lost.add(site);
      revisions.set(site, revision(site) + 1);
    };
    function serial(site, operation) {
      const result = (queues.get(site) || Promise.resolve()).then(operation);
      const settled = result.catch(() => {});
      queues.set(site, settled);
      void settled.then(() => { if (queues.get(site) === settled) queues.delete(site); });
      return result;
    }
    async function read(site) {
      const record = (await api.storage.local.get(key(site)))[key(site)];
      if (!record) return null;
      if (!UUID.test(record.nonce) || !['pending', 'enrolled', 'revoking'].includes(record.state)) {
        await api.storage.local.remove(key(site));
        return null;
      }
      return record;
    }
    async function write(site, nonce, state) {
      await api.storage.local.set({ [key(site)]: { nonce, state } });
    }
    async function matches(site, nonce, state) {
      const record = await read(site);
      return record?.nonce === nonce && record.state === state;
    }
    async function send(action, site, nonce) {
      const reply = await api.runtime.sendNativeMessage(HOST, { action, site, nonce });
      return reply?.status;
    }
    async function retire(site, record) {
      // Persist denial before messaging. A crash or lost reply cannot revive this UUID.
      if (record.state !== 'revoking') await write(site, record.nonce, 'revoking');
      if (await send('revoke', site, record.nonce) !== 'revoked') return false;
      if (await matches(site, record.nonce, 'revoking')) await api.storage.local.remove(key(site));
      return true;
    }
    async function inspect(site) {
      const record = await read(site);
      if (!record) return null;
      const version = revision(site);
      if (record.state !== 'enrolled' || lost.has(site) || !await api.permissions.contains(origins(site))) {
        await retire(site, record);
        return null;
      }
      const status = await send('status', site, record.nonce);
      if (status !== 'enrolled' || lost.has(site) || version !== revision(site) ||
          !await api.permissions.contains(origins(site))) {
        await retire(site, record);
        return null;
      }
      const unchanged = await matches(site, record.nonce, 'enrolled');
      return unchanged && !lost.has(site) && version === revision(site) ? record.nonce : null;
    }
    function current(site) {
      if (!SITES.has(site)) return Promise.resolve(null);
      return serial(site, inspect.bind(null, site)).catch(() => null);
    }
    function enroll(site) {
      if (!SITES.has(site)) return Promise.resolve('denied');
      const version = revision(site);
      // Must run synchronously in the trusted popup click, before the first await.
      let request;
      try { request = Promise.resolve(api.permissions.request(origins(site))); }
      catch { return Promise.resolve('denied'); }
      // Attach rejection handling immediately, even if another site operation is pending.
      request = request.catch(() => false);
      return serial(site, async () => {
        if (!await request || version !== revision(site) || !await api.permissions.contains(origins(site))) return 'denied';
        const previous = await read(site);
        if (previous && !await retire(site, previous)) return 'denied';
        const nonce = uuid();
        if (!UUID.test(nonce)) return 'denied';
        await write(site, nonce, 'pending');
        if (version !== revision(site) || !await api.permissions.contains(origins(site))) {
          await retire(site, { nonce, state: 'pending' });
          return 'denied';
        }
        const status = await send('enroll', site, nonce);
        if (status !== 'enrolled' || version !== revision(site) || !await api.permissions.contains(origins(site)) ||
            !await matches(site, nonce, 'pending')) {
          await retire(site, { nonce, state: 'pending' });
          return 'denied';
        }
        if (version !== revision(site)) {
          await retire(site, { nonce, state: 'pending' });
          return 'denied';
        }
        lost.delete(site);
        await write(site, nonce, 'enrolled');
        return await inspect(site) ? 'enrolled' : 'denied';
      }).catch(() => 'denied');
    }
    function revoke(site) {
      if (!SITES.has(site)) return Promise.resolve('denied');
      invalidate(site);
      notify();
      return serial(site, async () => {
        let retired = false;
        try {
          const record = await read(site);
          retired = !record || await retire(site, record);
        } catch { /* Keep the revoking record for the next connection. */ }
        let removed = false;
        try {
          await api.permissions.remove(origins(site));
          removed = !await api.permissions.contains(origins(site));
        } catch { /* Local/native denial still applies if Safari removal is unavailable. */ }
        return retired && removed ? 'revoked' : 'denied';
      }).catch(() => 'denied');
    }
    function removedOriginMatches(pattern, site) {
      if (pattern === '<all_urls>') return true;
      const match = /^(\*|https):\/\/(\*\.)?([^/]+)\/.*$/.exec(pattern);
      if (!match) return false;
      const hostname = new URL(site).hostname;
      return match[3] === '*' || hostname === match[3] || (Boolean(match[2]) && hostname.endsWith(`.${match[3]}`));
    }
    api.permissions.onRemoved.addListener(details => {
      const pending = [];
      for (const site of SITES.keys()) {
        if ((details.origins || []).some(pattern => removedOriginMatches(pattern, site))) invalidate(site);
        pending.push(current(site));
      }
      notify();
      return Promise.all(pending);
    });
    api.storage.onChanged.addListener((changes, area) => {
      if (area !== 'local') return;
      let changed = false;
      for (const site of SITES.keys()) {
        const record = changes[key(site)];
        if (!record) continue;
        changed = true;
        // A fresh explicit opt-in from another extension context (the popup)
        // replaces a remembered Safari permission loss for this site. The old
        // record was already retired with its nonce; nothing is revived.
        if (record.newValue?.state === 'enrolled') lost.delete(site);
      }
      if (changed) notify();
    });
    // Startup reconciles native binding and Safari loss; it never requests permission.
    const initialized = Promise.all([...SITES.keys()].map(current));
    return { current, enroll, revoke, initialized, sites: new Map(SITES), subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    } };
  }
  if (typeof module !== 'undefined') module.exports = { createPermissions, SITES, KEY_PREFIX };
  if (typeof browser !== 'undefined') {
    globalThis.flightPermissions = createPermissions({
      permissions: browser.permissions, storage: browser.storage, runtime: flightTransport,
    }, () => crypto.randomUUID());
  }
})();
