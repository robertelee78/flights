const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createPermissions, KEY_PREFIX } = require('../safari/permissions.js');
const { mountPopup } = require('../safari/popup.js');

const delta = 'https://www.delta.com';
const virgin = 'https://www.virginatlantic.com';
const nonce1 = '00000000-0000-4000-8000-000000000001';
const nonce2 = '00000000-0000-4000-8000-000000000002';
const key = site => KEY_PREFIX + site;
const origin = site => `${site}/*`;
function event() {
  const listeners = new Set();
  return {
    addListener: listener => listeners.add(listener),
    emit: (...args) => Promise.all([...listeners].map(listener => listener(...args))),
    clear: () => listeners.clear(),
  };
}
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}
function fixture() {
  let state = {};
  let count = 0;
  let accepts = true;
  let disconnected = false;
  let brokenStorage = false;
  let hook;
  const allowed = new Set();
  const native = new Map();
  const retired = new Set();
  const calls = [];
  const requests = [];
  const onRemoved = event();
  const onChanged = event();
  const replies = new Map();
  const api = {
    permissions: {
      contains: async ({ origins }) => origins.every(value => allowed.has(value)),
      request: ({ origins }) => {
        requests.push(origins);
        return Promise.resolve(accepts).then(accepted => {
          if (accepted) for (const value of origins) allowed.add(value);
          return accepted;
        });
      },
      remove: async ({ origins }) => {
        for (const value of origins) allowed.delete(value);
        // Real WebExtension events do not block the permission API on their listeners.
        void onRemoved.emit({ origins });
        return true;
      },
      onRemoved,
    },
    storage: {
      local: {
        get: async name => {
          if (brokenStorage) throw new Error('storage unavailable');
          return structuredClone({ [name]: state[name] });
        },
        set: async records => {
          if (brokenStorage) throw new Error('storage unavailable');
          const previous = Object.fromEntries(Object.keys(records).map(name => [name, state[name]]));
          Object.assign(state, structuredClone(records));
          void onChanged.emit(Object.fromEntries(Object.keys(records).map(name =>
            [name, { oldValue: previous[name], newValue: structuredClone(records[name]) }])), 'local');
        },
        remove: async name => {
          if (brokenStorage) throw new Error('storage unavailable');
          const previous = state[name];
          delete state[name];
          void onChanged.emit({ [name]: { oldValue: previous, newValue: undefined } }, 'local');
        },
      },
      onChanged,
    },
    runtime: { sendNativeMessage: async (host, message) => {
      calls.push({ host, message: structuredClone(message) });
      if (hook) await hook(message);
      if (disconnected) throw new Error('native unavailable');
      if (replies.has(message.action)) return { status: replies.get(message.action) };
      const { action, site, nonce } = message;
      if (action === 'enroll') {
        if (retired.has(nonce)) return { status: 'denied' };
        native.set(site, nonce);
        return { status: 'enrolled' };
      }
      if (action === 'revoke') {
        retired.add(nonce);
        if (native.get(site) === nonce) native.delete(site);
        return { status: 'revoked' };
      }
      return { status: native.get(site) === nonce ? 'enrolled' : 'denied' };
    } },
  };
  return {
    api, allowed, native, retired, calls, requests, replies,
    controller: () => createPermissions(api, () => `00000000-0000-4000-8000-${String(++count).padStart(12, '0')}`),
    restart: () => { onRemoved.clear(); onChanged.clear(); },
    snapshot: () => structuredClone(state),
    seed: (site, value) => { state[key(site)] = value; },
    clearLocal: () => { state = {}; },
    accept: value => { accepts = value; },
    disconnect: value => { disconnected = value; },
    failStorage: value => { brokenStorage = value; },
    nativeHook: value => { hook = value; },
    lose: site => { allowed.delete(origin(site)); return onRemoved.emit({ origins: [origin(site)] }); },
    removePattern: pattern => onRemoved.emit({ origins: [pattern] }),
  };
}
async function ready(f) {
  const permissions = f.controller();
  await permissions.initialized;
  return permissions;
}

test('startup, status and an existing Safari grant never request or create enrollment', async () => {
  const f = fixture();
  f.allowed.add(origin(delta));
  const p = await ready(f);
  assert.equal(await p.current(delta), null);
  assert.equal(await p.current(virgin), null);
  assert.deepEqual(f.requests, []);
  assert.deepEqual(f.calls, []);
  assert.deepEqual(f.snapshot(), {});
});

test('explicit opt-in requests the exact site synchronously and stores only a fresh UUID and state', async () => {
  const f = fixture();
  const p = await ready(f);
  const enrolling = p.enroll(delta);
  assert.deepEqual(f.requests, [[origin(delta)]]);
  assert.equal(await enrolling, 'enrolled');
  assert.equal(await p.current(delta), nonce1);
  assert.deepEqual(f.snapshot(), { [key(delta)]: { nonce: nonce1, state: 'enrolled' } });
  assert.deepEqual(f.calls[0], {
    host: 'com.flights.concierge', message: { action: 'enroll', site: delta, nonce: nonce1 },
  });
  assert.ok(f.calls.every(call => ['enroll', 'status', 'revoke'].includes(call.message.action)));
});

test('cancelled or failed Safari prompt cannot enroll or send native approval', async () => {
  for (const rejected of [false, true]) {
    const f = fixture();
    const p = await ready(f);
    f.accept(rejected ? Promise.reject(new Error('cancelled')) : false);
    assert.equal(await p.enroll(delta), 'denied');
    assert.equal(await p.current(delta), null);
    assert.deepEqual(f.snapshot(), {});
    assert.deepEqual(f.calls, []);
  }
  const f = fixture();
  const p = await ready(f);
  f.api.permissions.request = () => { throw new Error('not available'); };
  assert.equal(await p.enroll(delta), 'denied');
});

test('both airline choices remain independent under concurrent opt-in', async () => {
  const f = fixture();
  const p = await ready(f);
  assert.deepEqual(await Promise.all([p.enroll(delta), p.enroll(virgin)]), ['enrolled', 'enrolled']);
  assert.equal(await p.current(delta), nonce1);
  assert.equal(await p.current(virgin), nonce2);
  assert.equal(await p.revoke(delta), 'revoked');
  assert.equal(await p.current(delta), null);
  assert.equal(await p.current(virgin), nonce2);
  assert.equal(f.allowed.has(origin(delta)), false);
  assert.equal(f.allowed.has(origin(virgin)), true);
});

test('native denial, malformed replies and status mismatch fail closed and retire the UUID', async () => {
  for (const status of ['denied', 'revoked', 'pending', undefined]) {
    const f = fixture();
    const p = await ready(f);
    f.replies.set('enroll', status);
    assert.equal(await p.enroll(delta), 'denied');
    assert.equal(await p.current(delta), null);
    assert.equal(f.retired.has(nonce1), true);
    assert.deepEqual(f.snapshot(), {});
  }
  const f = fixture();
  const p = await ready(f);
  await p.enroll(delta);
  f.native.set(delta, nonce2);
  assert.equal(await p.current(delta), null);
  assert.equal(f.native.get(delta), nonce2, 'stale revocation must not remove a newer native enrollment');
  assert.equal(f.retired.has(nonce1), true);
  assert.deepEqual(f.requests, [[origin(delta)]]);
});

test('native installation or Safari profile mismatch cannot reuse the local UUID', async () => {
  const f = fixture();
  const p = await ready(f);
  await p.enroll(delta);
  f.native.clear();
  assert.equal(await p.current(delta), null);
  assert.deepEqual(f.snapshot(), {});
  assert.equal(f.retired.has(nonce1), true);
  assert.equal(f.requests.length, 1);
});

test('explicit revoke removes Safari permission and next opt-in uses a new UUID', async () => {
  const f = fixture();
  const p = await ready(f);
  await p.enroll(delta);
  assert.equal(await p.revoke(delta), 'revoked');
  assert.equal(await p.current(delta), null);
  assert.equal(f.native.has(delta), false);
  assert.equal(f.allowed.has(origin(delta)), false);
  assert.deepEqual(f.snapshot(), {});
  assert.equal(await p.enroll(delta), 'enrolled');
  assert.equal(await p.current(delta), nonce2);
  assert.equal(f.retired.has(nonce1), true);
});

test('another extension context accepts an explicit re-enrollment after revocation', async () => {
  const f = fixture();
  const popup = await ready(f);
  const background = await ready(f);
  await popup.enroll(delta);
  assert.equal(await popup.revoke(delta), 'revoked');
  assert.equal(await background.current(delta), null);
  assert.equal(await popup.enroll(delta), 'enrolled');
  assert.equal(await background.current(delta), nonce2);
  assert.equal(f.native.get(delta), nonce2);
});

test('Safari permission loss revokes enrollment and permission regrant never revives it', async () => {
  const f = fixture();
  const p = await ready(f);
  await p.enroll(delta);
  await f.lose(delta);
  f.allowed.add(origin(delta));
  assert.equal(await p.current(delta), null);
  assert.equal(f.native.has(delta), false);
  assert.equal(f.retired.has(nonce1), true);
  assert.equal(f.requests.length, 1);
});

test('a transient permission loss is remembered even when Safari permission is immediately restored', async () => {
  const f = fixture();
  const p = await ready(f);
  await p.enroll(delta);
  const lost = f.lose(delta);
  f.allowed.add(origin(delta));
  await lost;
  assert.equal(await p.current(delta), null);
  assert.equal(f.native.has(delta), false);
});

test('unrelated permission loss does not revoke the other airline; broad loss is handled', async () => {
  const f = fixture();
  const p = await ready(f);
  await p.enroll(delta);
  await p.enroll(virgin);
  await f.lose(virgin);
  assert.equal(await p.current(delta), nonce1);
  assert.equal(await p.current(virgin), null);
  await f.removePattern('https://*.delta.com/*');
  assert.equal(await p.current(delta), null);
});

test('a missing permission without an event is detected on the next status check', async () => {
  const f = fixture();
  const p = await ready(f);
  await p.enroll(delta);
  f.allowed.delete(origin(delta));
  assert.equal(await p.current(delta), null);
  assert.equal(f.retired.has(nonce1), true);
});

test('valid enrollment survives restart without another permission request or enroll message', async () => {
  const f = fixture();
  let p = await ready(f);
  await p.enroll(delta);
  f.restart();
  p = await ready(f);
  assert.equal(await p.current(delta), nonce1);
  assert.equal(f.requests.length, 1);
  assert.equal(f.calls.filter(call => call.message.action === 'enroll').length, 1);
  assert.ok(f.calls.some(call => call.message.action === 'status'));
});

test('restart retires incomplete enrollment and permission loss that happened while Safari was stopped', async () => {
  for (const pending of [true, false]) {
    const f = fixture();
    let p = await ready(f);
    await p.enroll(delta);
    if (pending) f.seed(delta, { nonce: nonce1, state: 'pending' });
    else f.allowed.delete(origin(delta));
    f.restart();
    p = await ready(f);
    assert.equal(await p.current(delta), null);
    assert.equal(f.native.has(delta), false);
    assert.equal(f.retired.has(nonce1), true);
    assert.equal(f.requests.length, 1);
  }
});

test('cleared local storage cannot rediscover or automatically restore native enrollment', async () => {
  const f = fixture();
  let p = await ready(f);
  await p.enroll(delta);
  f.clearLocal();
  f.restart();
  p = await ready(f);
  assert.equal(await p.current(delta), null);
  assert.equal(f.requests.length, 1);
  assert.equal(await p.enroll(delta), 'enrolled');
  assert.equal(await p.current(delta), nonce2);
});

test('offline revoke remains denied across restart and is retried without requesting permission', async () => {
  const f = fixture();
  let p = await ready(f);
  await p.enroll(delta);
  f.disconnect(true);
  assert.equal(await p.revoke(delta), 'denied');
  assert.equal(await p.current(delta), null);
  assert.equal(f.allowed.has(origin(delta)), false);
  assert.deepEqual(f.snapshot()[key(delta)], { nonce: nonce1, state: 'revoking' });
  f.allowed.add(origin(delta));
  f.restart();
  p = await ready(f);
  assert.equal(await p.current(delta), null);
  f.disconnect(false);
  assert.equal(await p.current(delta), null);
  assert.equal(f.native.has(delta), false);
  assert.deepEqual(f.snapshot(), {});
  assert.equal(f.requests.length, 1);
});

test('native or storage failure cannot return an enrollment UUID', async () => {
  const f = fixture();
  const p = await ready(f);
  await p.enroll(delta);
  f.disconnect(true);
  assert.equal(await p.current(delta), null);
  f.disconnect(false);
  f.failStorage(true);
  assert.equal(await p.current(delta), null);
  assert.equal(await p.enroll(delta), 'denied');
});

test('unknown origins, UUIDs and malformed records cannot authorize a site', async () => {
  const f = fixture();
  const p = await ready(f);
  for (const site of ['http://www.delta.com', 'https://delta.com', `${delta}/`, 'https://www.delta.com.evil.test', 'https://sub.www.delta.com']) {
    assert.equal(await p.current(site), null);
    assert.equal(await p.enroll(site), 'denied');
    assert.equal(await p.revoke(site), 'denied');
  }
  assert.deepEqual(f.requests, []);
  assert.deepEqual(f.calls, []);
  for (const record of [{ nonce: 'not-a-uuid', state: 'enrolled' }, { nonce: nonce1, state: 'approved' }]) {
    f.seed(delta, record);
    assert.equal(await p.current(delta), null);
  }
  const invalid = createPermissions(f.api, () => 'not-a-random-uuid');
  await invalid.initialized;
  assert.equal(await invalid.enroll(delta), 'denied');
  assert.deepEqual(f.calls, []);
});

test('permission loss during an in-flight native opt-in cannot publish or resurrect enrollment', async () => {
  const f = fixture();
  const p = await ready(f);
  const started = deferred();
  const resume = deferred();
  f.nativeHook(async message => {
    if (message.action === 'enroll') { started.resolve(); await resume.promise; }
  });
  const enrolling = p.enroll(delta);
  await started.promise;
  const lost = f.lose(delta);
  f.allowed.add(origin(delta));
  resume.resolve();
  assert.equal(await enrolling, 'denied');
  await lost;
  assert.equal(await p.current(delta), null);
  assert.equal(f.native.has(delta), false);
  assert.equal(f.retired.has(nonce1), true);
});

test('revoke immediately invalidates an opt-in waiting on the native application', async () => {
  const f = fixture();
  const p = await ready(f);
  const started = deferred();
  const resume = deferred();
  f.nativeHook(async message => {
    if (message.action === 'enroll') { started.resolve(); await resume.promise; }
  });
  const enrolling = p.enroll(delta);
  await started.promise;
  const revoking = p.revoke(delta);
  resume.resolve();
  assert.equal(await enrolling, 'denied');
  assert.equal(await revoking, 'revoked');
  assert.equal(await p.current(delta), null);
  assert.equal(f.native.has(delta), false);
});

function popupDocument() {
  function element(tagName) {
    const handlers = new Map();
    return {
      tagName, children: [], textContent: '', disabled: false, hidden: false,
      append(...children) { this.children.push(...children); },
      setAttribute() {},
      addEventListener(type, handler) { handlers.set(type, handler); },
      click(trusted) { return handlers.get('click')({ isTrusted: trusted }); },
    };
  }
  const sites = element('div');
  const status = element('p');
  return { sites, status, createElement: element, getElementById: id => ({ sites, status })[id] };
}

test('popup opens without a prompt and ignores untrusted clicks; explicit buttons enable and revoke only their site', async () => {
  const f = fixture();
  const p = await ready(f);
  const document = popupDocument();
  await mountPopup(document, p);
  const deltaRow = document.sites.children[0];
  const virginRow = document.sites.children[1];
  const enable = deltaRow.children[3];
  const revoke = deltaRow.children[4];
  assert.deepEqual(f.requests, []);
  assert.equal(deltaRow.children[2].textContent, 'Not enrolled');
  await enable.click(false);
  assert.deepEqual(f.requests, []);
  await enable.click(true);
  assert.equal(deltaRow.children[2].textContent, 'Site opt-in enabled');
  assert.equal(virginRow.children[2].textContent, 'Not enrolled');
  assert.equal(enable.disabled, true);
  assert.match(document.status.textContent, /No account has been verified and no search has run/);
  await revoke.click(true);
  assert.equal(deltaRow.children[2].textContent, 'Not enrolled');
  assert.equal(enable.disabled, false);
  assert.equal(await p.current(delta), null);
  assert.match(document.status.textContent, /does not sign you out/);
});

test('popup hides account remembering until enrollment and reports only local status', async () => {
  const f = fixture();
  const p = await ready(f);
  const document = popupDocument();
  const remembered = [];
  const accounts = { remember: async site => { remembered.push(site); return 'mismatch'; } };
  await mountPopup(document, p, accounts);
  const deltaRow = document.sites.children[0];
  const remember = deltaRow.children[5];
  assert.equal(remember.hidden, true);
  await deltaRow.children[3].click(true);
  assert.equal(remember.hidden, false);
  assert.equal(document.sites.children[1].children[5].hidden, true);
  await remember.click(false);
  assert.deepEqual(remembered, []);
  await remember.click(true);
  assert.deepEqual(remembered, [delta]);
  assert.match(document.status.textContent, /Different account\. Nothing was replaced/);
  assert.equal(remember.disabled, false);
  assert.equal(remember.hidden, false);
});
