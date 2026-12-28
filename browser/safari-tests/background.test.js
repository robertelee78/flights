const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const script = new vm.Script(readFileSync(require.resolve('../safari/background.js'), 'utf8'));
const delta = 'https://www.delta.com';
const virgin = 'https://www.virginatlantic.com';
const id = '00000000-0000-4000-8000-000000000001';

async function dispatch(site, { granted = ['first', 'first'], claim = site, failure = false } = {}) {
  let receive;
  const tabs = [], actions = [];
  const browser = {
    runtime: {
      connectNative: () => ({onMessage: {addListener: handler => { receive = handler; }}}),
      async sendNativeMessage(host, message) {
        if (message.action === 'bridge-ready') return {status: 'ready', checks: []};
        assert.equal(message.id, id);
        actions.push(message.action);
        if (message.action === 'resolve') return {status: 'check-permission', site};
        if (message.action === 'claim') return {status: 'open', site: claim};
      },
    },
    tabs: { async create({url, active}) {
      if (failure) throw new Error('unavailable');
      tabs.push({url, active});
      return {id: 11};
    } },
  };
  const flightPermissions = {current: async origin => { assert.equal(origin, site); return granted.shift(); }};
  script.runInNewContext({ browser, flightPermissions, flightTransport: browser.runtime });
  await receive({userInfo: {id}});
  return { tabs, actions };
}

test('only a matching current permission opens a new, fixed search page', async () => {
  for (const [site, url] of [[delta, `${delta}/flightsearch/book-a-flight`], [virgin, `${virgin}/`]]) {
    assert.deepEqual(await dispatch(site), { tabs: [{url, active: true}], actions: ['resolve', 'claim', 'opened'] });
  }
});

test('reject changed origin, revoked or replaced permission, and failed tab creation', async () => {
  for (const result of [await dispatch(delta + '.example'), await dispatch(delta, { claim: virgin }),
    await dispatch(delta, { granted: [] }), await dispatch(virgin, { granted: ['first', 'second'] }),
    await dispatch(delta, { failure: true })]) {
    assert.deepEqual(result.tabs, []);
    assert.equal(result.actions.includes('opened'), false);
  }
});
