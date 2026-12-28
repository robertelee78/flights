/* The popup never accesses page content or listens for page messages. */
const HOST = 'com.flights.concierge';
const KEY = 'handoffs';
const SITES = new Map([
  ['https://www.delta.com', 'Delta'],
  ['https://www.virginatlantic.com', 'Virgin Atlantic'],
]);
const TERMINAL = new Set(['confirmed', 'mismatch', 'cancelled', 'expired', 'denied']);

function createHandoffs(api, uuid) {
  async function read() {
    return (await api.storage.session.get(KEY))[KEY] || {};
  }
  async function save(records) {
    await api.storage.session.set({ [KEY]: records });
  }
  async function activeTab() {
    const tabs = await api.tabs.query({ active: true, currentWindow: true });
    const tab = tabs[0];
    let site;
    try { site = new URL(tab.url).origin; } catch { return null; }
    return Number.isSafeInteger(tab.id) && tab.id > 0 && SITES.has(site)
      ? { tab: tab.id, site } : null;
  }
  async function send(action, binding) {
    const response = await api.runtime.sendNativeMessage(HOST, { action, ...binding });
    return response && typeof response.status === 'string' ? response.status : 'denied';
  }
  return {
    read,
    activeTab,
    async start(approved) {
      const current = await activeTab();
      if (!current || !approved || current.tab !== approved.tab || current.site !== approved.site) return 'invalid-tab';
      const records = await read();
      if (records[current.site]) return 'already-pending';
      const binding = { site: current.site, tab: current.tab, nonce: uuid() };
      // Store before sending so closing the popup cannot lose a successful start.
      records[current.site] = binding;
      await save(records);
      const status = await send('start', binding);
      if (status !== 'pending') { delete records[current.site]; await save(records); }
      return status;
    },
    async finish(site, action) {
      const records = await read();
      const binding = records[site];
      if (!binding || !SITES.has(site)) return 'missing';
      if (!['confirm', 'cancel', 'mismatch'].includes(action)) return 'denied';
      if (action === 'confirm') {
        const current = await activeTab();
        if (!current || current.tab !== binding.tab || current.site !== binding.site) action = 'mismatch';
      }
      // Consume locally before sending: even a lost native reply cannot replay a return.
      delete records[site];
      await save(records);
      return send(action, binding);
    },
  };
}

if (typeof module !== 'undefined') module.exports = { createHandoffs, SITES, TERMINAL };
if (typeof document !== 'undefined') {
  const handoffs = createHandoffs(browser, () => crypto.randomUUID());
  const status = document.getElementById('status');
  const pending = document.getElementById('pending');
  const start = document.getElementById('start');
  let busy = false;
  const messages = {
    pending: 'Already signed in? Check the account and confirm below. Otherwise, sign in with Safari and reopen Flights on this tab.',
    confirmed: 'Account confirmed. The handoff is complete and detached.',
    mismatch: 'Account, tab or site mismatch. The handoff ended.',
    cancelled: 'Handoff cancelled.', expired: 'Handoff expired. Start again to continue.',
    busy: 'Another handoff is already active for this site.', denied: 'Handoff denied.',
    'invalid-tab': 'Open the Delta or Virgin Atlantic site in the active tab first.',
    'already-pending': 'This site already has a pending handoff.',
    missing: 'This handoff is no longer pending.',
  };
  async function render() {
    const records = await handoffs.read();
    pending.replaceChildren();
    for (const [site, name] of SITES) {
      if (!records[site]) continue;
      const row = document.createElement('div'); row.className = 'pending';
      const label = document.createElement('strong'); label.textContent = name;
      row.append(label, document.createElement('br'));
      for (const [action, text] of [['confirm', 'Confirm intended account'], ['mismatch', 'Wrong account'], ['cancel', 'Cancel']]) {
        const button = document.createElement('button'); button.type = 'button'; button.textContent = text;
        button.addEventListener('click', event => run(event, () => handoffs.finish(site, action)));
        row.append(button);
      }
      pending.append(row);
    }
    if (!pending.childElementCount) pending.textContent = 'None';
  }
  async function run(event, operation) {
    if (!event.isTrusted || busy) return;
    busy = true; start.disabled = true;
    for (const button of pending.querySelectorAll('button')) button.disabled = true;
    try { const result = await operation(); status.textContent = messages[result] || 'Handoff unavailable.'; }
    catch { status.textContent = 'The local Flights handoff is unavailable. Cancel any pending handoff before starting again.'; }
    finally { busy = false; await refresh(); }
  }
  let approved;
  async function refresh() {
    start.disabled = true;
    try {
      approved = await handoffs.activeTab();
      await render();
      start.textContent = approved ? `Approve ${SITES.get(approved.site)} on this tab` : messages['invalid-tab'];
      start.disabled = !approved;
    } catch { status.textContent = 'Safari handoff unavailable.'; }
  }
  start.addEventListener('click', event => run(event, () => handoffs.start(approved)));
  refresh();
}
