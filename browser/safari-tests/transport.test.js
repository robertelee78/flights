const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { randomUUID } = require('node:crypto');
const vm = require('node:vm');
const script = new vm.Script(readFileSync(require.resolve('../safari/transport.js'), 'utf8'));
const host = 'com.flights.concierge';

function load(store, { incognito = false } = {}) {
  const sent = [];
  const browser = {
    extension: { inIncognitoContext: incognito },
    storage: { local: {
      async get(name) { return Object.hasOwn(store, name) ? { [name]: store[name] } : {}; },
      async set(entries) { Object.assign(store, entries); },
    } },
    runtime: {
      async sendNativeMessage(target, message) { sent.push({ target, message }); return { status: 'ok' }; },
    },
  };
  const context = vm.createContext({ browser, crypto: { randomUUID } });
  script.runInContext(context);
  return { transport: context.flightTransport, sent };
}

test('one persisted identifier is attached to every native message across contexts and restarts', async () => {
  const store = {};
  const first = load(store);
  await first.transport.sendNativeMessage(host, { action: 'status', site: 'https://www.delta.com', nonce: 'x' });
  await first.transport.sendNativeMessage(host, { action: 'revoke' });
  const restarted = load(store);
  await restarted.transport.sendNativeMessage(host, { action: 'status' });
  assert.equal(first.sent.length, 2);
  assert.equal(restarted.sent.length, 1);
  const instances = [...first.sent, ...restarted.sent].map(entry => entry.message.instance);
  assert.match(instances[0], /^[0-9a-f-]{36}$/);
  assert.equal(new Set(instances).size, 1);
  assert.equal(restarted.sent[0].target, host);
  assert.equal(restarted.sent[0].message.action, 'status');
  assert.equal(restarted.sent[0].message.instance, instances[0]);
});

test('a malformed stored identifier is replaced, and incognito keeps no instance', async () => {
  const store = { flightInstance: 'page-controlled-value' };
  const first = load(store);
  await first.transport.sendNativeMessage(host, { action: 'status' });
  const assigned = first.sent[0].message.instance;
  assert.match(assigned, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
  assert.equal(store.flightInstance, assigned);
  const privateWindow = load({}, { incognito: true });
  await privateWindow.transport.sendNativeMessage(host, { action: 'status' });
  assert.equal(privateWindow.sent[0].message.instance, null);
});
