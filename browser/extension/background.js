'use strict';
const FIXTURE = chrome.runtime.getURL('fixture.html');
const CONTROL = chrome.runtime.getURL('control.html');
const SCHEMA = 'flights-browser/v1';
let native = null;
let nativeWait = null;
let chain = Promise.resolve();
let fixture = null;
let fixtureTab = null;
let grant = null;
let state = 'stopped';
let epoch = 0;
let sequence = 0;
const pending = new Map();

function connect() {
  if (native) return;
  native = chrome.runtime.connectNative('com.flights.concierge');
  native.onMessage.addListener(message => {
    if (nativeWait) { const reply = nativeWait; nativeWait = null; reply.resolve(message); }
  });
  native.onDisconnect.addListener(() => {
    const missing = chrome.runtime.lastError && chrome.runtime.lastError.message.includes('not found');
    native = null;
    if (nativeWait) {
      nativeWait.reject(new Error(missing ? 'native_host_missing' : 'native_disconnected'));
      nativeWait = null;
    }
    detach();
  });
}
function request(operation, fields = {}, schema = SCHEMA) {
  const run = async () => {
    connect();
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        nativeWait = null;
        if (native) native.disconnect();
        native = null;
        detach();
        reject(new Error('native_timeout'));
      }, 120000); // Native local dialog can wait for its human.
      nativeWait = {resolve: value => {clearTimeout(timer); resolve(value);},
        reject: error => {clearTimeout(timer); reject(error);}};
      native.postMessage({schema, operation, ...fields});
    });
  };
  const result = chain.then(run, run);
  chain = result.catch(() => {});
  return result;
}
function page(kind, fields = {}) {
  if (!fixture) return Promise.reject(new Error('no_fixture'));
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {pending.delete(id); reject(new Error('page_timeout'));}, 3000);
    pending.set(id, {resolve: result => {clearTimeout(timer); resolve(result);},
      reject: () => {clearTimeout(timer); reject(new Error('page_denied'));}});
    fixture.postMessage({kind, id, ...fields});
  });
}
function detach() {
  epoch += 1;
  grant = null;
  for (const waiter of pending.values()) waiter.reject();
  pending.clear();
  if (fixture) fixture.postMessage({kind: 'detach', id: ++sequence});
}
chrome.runtime.onConnect.addListener(port => {
  if (port.name !== 'controlled-fixture' || port.sender.url !== FIXTURE || fixture) {
    port.disconnect(); return;
  }
  fixture = port;
  fixtureTab = port.sender.tab ? port.sender.tab.id : null;
  if (fixtureTab !== null) port.postMessage({kind: 'ready'});
  port.onMessage.addListener(message => {
    if (message.kind === 'identity' && fixtureTab === null && Number.isInteger(message.tab)) {
      // Verify the tab with the browser, never take an asserted URL as authority.
      chrome.tabs.get(message.tab).then(tab => {
        if (tab.url === FIXTURE) {
          fixtureTab = tab.id;
          port.postMessage({kind: 'ready'});
        }
      });
      return;
    }
    const waiter = pending.get(message.id);
    if (!waiter) return;
    pending.delete(message.id);
    if (['result', 'attached', 'detached'].includes(message.kind)) waiter.resolve(message);
    else waiter.reject();
  });
  port.onDisconnect.addListener(() => {
    if (fixture === port) {
      fixture = null; fixtureTab = null; detach(); request('interrupt').catch(() => {});
    }
  });
});

const selectedSchema = 'flights-selected/v1';
const airlines = new Set(['https://www.delta.com', 'https://www.virginatlantic.com']);
let selectedTab = null;
let selectedEpoch = 0;
function stopSelected() {
  selectedEpoch += 1;
  if (selectedTab) request('interrupt', selectedTab, selectedSchema).catch(() => {});
  selectedTab = null;
}
async function selected(operation) {
  if (!['start', 'return', 'cancel', 'abandon'].includes(operation)) throw new Error('operation_denied');
  const [tab] = await chrome.tabs.query({active: true, lastFocusedWindow: true});
  // activeTab is granted by the user's toolbar gesture. Never send a full
  // URL, query, title, DOM, login field, cookie or identity to the native host.
  const url = tab?.url && new URL(tab.url);
  const origin = url && !url.username && !url.password && url.origin;
  if (!airlines.has(origin) || tab.pendingUrl || tab.status !== 'complete') {
    stopSelected();
    return {status: 'blocked', reason: 'approved_airline_tab_required'};
  }
  if (operation === 'return' && (!selectedTab || tab.id !== selectedTab.tab || origin !== selectedTab.origin)) {
    stopSelected();
    return {status: 'blocked', reason: 'return_tab_mismatch'};
  }
  if (operation === 'start') {
    detach();
    selectedTab = {tab: tab.id, origin};
  }
  const generation = ++selectedEpoch;
  const reply = await request(operation, {tab: tab.id, origin}, selectedSchema);
  const [active] = await chrome.tabs.query({active: true, lastFocusedWindow: true});
  if (generation !== selectedEpoch || active?.id !== tab.id || active?.pendingUrl ||
      !active?.url || new URL(active.url).origin !== origin) {
    stopSelected();
    throw new Error('interrupted');
  }
  if (operation !== 'start' || reply.state !== 'user_control') selectedTab = null;
  return {status: reply.status, state: reply.state, reason: reply.reason};
}

async function control(operation) {
  if (operation === 'open') {
    if (fixture) throw new Error('one_fixture_only');
    await chrome.tabs.create({url: FIXTURE});
    return {status: 'ok', state};
  }
  if (['user_control', 'cancel', 'disable', 'interrupt', 'abandon'].includes(operation)) {
    detach(); // Drop all readers and queued step continuations BEFORE user control.
    const result = await request(operation);
    state = result.state;
    return result;
  }
  if (operation === 'status') return request('status');
  if (operation === 'activate') {
    detach();
    if (!fixture || fixtureTab === null) throw new Error('no_fixture');
    const generation = epoch;
    const observed = await page('probe');
    if (generation !== epoch) throw new Error('interrupted');
    const result = await request('activate', {tab: fixtureTab, url: FIXTURE,
      version: chrome.runtime.getManifest().version, snapshot: observed.snapshot});
    if (generation !== epoch) throw new Error('interrupted');
    state = result.state;
    if (result.status === 'active') {
      grant = result.grant;
      await page('command', {action: 'attach'});
    }
    // The model/control result never receives a bearer token.
    return {status: result.status, state, reason: result.reason};
  }
  if (!['search', 'revalidate', 'seat', 'review', 'read', 'Continue', 'hold', 'purchase'].includes(operation)) {
    throw new Error('action_denied');
  }
  if (!grant) return {status: 'blocked', reason: 'detached', state};
  const generation = epoch;
  const scope = {grant, tab: fixtureTab, url: FIXTURE, revision: 'r1'};
  const command = await request('action', {...scope, action: operation});
  if (generation !== epoch) throw new Error('interrupted');
  if (command.status !== 'command') {detach(); state = command.state; return command;}
  try {
    const observed = await page('command', {action: command.action, state: command.state});
    if (generation !== epoch) throw new Error('interrupted');
    const result = await request('complete', {...scope, step: command.step, snapshot: observed.snapshot});
    if (generation !== epoch) throw new Error('interrupted');
    state = result.state;
    if (result.status === 'blocked' || result.status === 'detached') detach();
    return result;
  } catch (_) {
    const interrupted = generation !== epoch;
    detach();
    if (interrupted) {
      await request('interrupt');
      return {status: 'blocked', state: 'stopped', reason: 'interrupted'};
    }
    const result = await request('refuse', {...scope, step: command.step});
    state = result.state;
    return result;
  }
}
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.url !== CONTROL || !message || Object.keys(message).join(',') !== 'operation') return false;
  const op = message.operation;
  if (typeof op !== 'string') return false;
  const result = op.startsWith('selected-') && !sender.tab
    ? selected(op.slice('selected-'.length)) : control(op);
  result.then(result => respond(result), error => {
    detach(); request('interrupt').catch(() => {});
    const reason = ['native_host_missing', 'native_disconnected', 'no_fixture', 'page_timeout',
      'page_denied'].includes(error.message) ? error.message : 'connection_or_page_unavailable';
    respond({status: 'blocked', reason, state: 'stopped'});
  });
  return true;
});
// Navigation/closure revokes metadata-only access; no DOM listener or page read.
chrome.tabs.onUpdated.addListener((tab, change) => {
  if (tab === fixtureTab && (change.status === 'loading' || change.url && change.url !== FIXTURE)) {
    detach(); request('interrupt').catch(() => {});
  }
});
chrome.tabs.onRemoved.addListener(tab => {
  if (selectedTab?.tab === tab) stopSelected();
  if (tab === fixtureTab) {detach(); request('interrupt').catch(() => {});}
});
chrome.tabs.onActivated.addListener(async info => {
  if (selectedTab && info.tabId !== selectedTab.tab) stopSelected();
  if (!grant || info.tabId === fixtureTab) return;
  try {
    const tab = await chrome.tabs.get(info.tabId);
    if (tab.url !== CONTROL) {detach(); await request('interrupt');}
  } catch (_) {detach(); request('interrupt').catch(() => {});}
});
