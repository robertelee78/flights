const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const script = new vm.Script(readFileSync(require.resolve('../safari/background.js'), 'utf8'));
const delta = 'https://www.delta.com';
const virgin = 'https://www.virginatlantic.com';
const id = '00000000-0000-4000-8000-000000000001';

async function dispatch(site, { granted = ['first', 'first'], claim = site, failure = false, operation = 'open' } = {}) {
  let receive;
  const tabs = [], actions = [], replies = [];
  const browser = {
    runtime: {
      connectNative: () => ({onMessage: {addListener: handler => { receive = handler; }}}),
      async sendNativeMessage(host, message) {
        if (message.action === 'bridge-ready') return {status: 'ready', checks: []};
        assert.equal(message.id, id);
        actions.push(message.action);
        replies.push(message);
        if (message.action === 'resolve') return {status: 'check-permission', site};
        if (message.action === 'claim') return {status: operation, site: claim};
        if (operation === 'inspect') assert.equal(Object.hasOwn(message, 'fingerprint'), false);
      },
    },
    tabs: { async create({url, active}) {
      if (failure) throw new Error('unavailable');
      tabs.push({url, active});
      return {id: 11};
    } },
  };
  const flightPermissions = {current: async origin => { assert.equal(origin, site); return granted.shift(); }};
  const flightAccounts = {match: async () => ({action:'observed', fingerprint:'b'.repeat(64)})};
  script.runInNewContext({ browser, flightPermissions, flightTransport: browser.runtime, flightAccounts });
  await receive({userInfo: {id}});
  return { tabs, actions, replies };
}

test('only a matching current permission opens a new, fixed search page', async () => {
  for (const [site, url] of [[delta, `${delta}/flightsearch/book-a-flight`], [virgin, `${virgin}/`]]) {
    const result = await dispatch(site);
    assert.deepEqual(result.tabs, [{url, active: true}]);
    assert.deepEqual(result.actions, ['resolve', 'claim', 'opened']);
  }
});

test('control qualification reports only visibility, not a match or fingerprint', async () => {
  const result = await dispatch(delta, {operation:'inspect'});
  assert.deepEqual(result.tabs, [{url: `${delta}/myskymiles/overview`, active: true}]);
  assert.deepEqual(result.actions, ['resolve', 'claim', 'control-visible']);
});

test('account matching opens the account overview and passes only the observed fingerprint', async () => {
  const result = await dispatch(delta, {operation:'match'});
  assert.deepEqual(result.tabs, [{url: `${delta}/myskymiles/overview`, active: true}]);
  assert.deepEqual(result.actions, ['resolve', 'claim', 'observed']);
  assert.equal(result.replies.at(-1).fingerprint, 'b'.repeat(64));
});

test('reject changed origin, revoked or replaced permission, and failed tab creation', async () => {
  for (const result of [await dispatch(delta + '.example'), await dispatch(delta, { claim: virgin }),
    await dispatch(delta, { granted: [] }), await dispatch(virgin, { granted: ['first', 'second'] }),
    await dispatch(delta, { failure: true })]) {
    assert.deepEqual(result.tabs, []);
    assert.equal(result.actions.includes('opened'), false);
  }
});
