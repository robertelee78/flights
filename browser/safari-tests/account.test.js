const {test} = require('node:test');
const assert = require('node:assert/strict');
const {accountControls} = require('../safari/account.js');
const site = 'https://www.delta.com';
const fingerprint = 'a'.repeat(64);

function fixture() {
  const state = {tab: {id: 12, status: 'complete', active: true, url: site}, nonce: 'confirmed',
    observation: {site, status: 'observed', fingerprint}, reads: [], messages: []};
  const tabs = {
    query: async q => { assert.deepEqual(q, {active: true, currentWindow: true}); return [state.tab]; },
    get: async id => { assert.equal(id, 12); return state.tab; },
    executeScript: async (id, options) => {
      assert.deepEqual(options, {file: 'account-control.js', runAt: 'document_idle'});
      state.reads.push(id);
      state.after?.();
      return [state.sequence ? state.sequence.shift() : state.observation];
    },
  };
  state.control = accountControls(tabs, {sites: new Set([site]), current: async () => state.nonce}, {
    sendNativeMessage: async (_, message) => { state.messages.push(message); return {status: 'bound'}; },
  });
  return state;
}

test('one local action binds only the expected account fingerprint; match does not re-enroll', async () => {
  const s = fixture(); s.observation.extra = 'page-controlled';
  assert.equal(await s.control.remember(site), 'bound');
  assert.deepEqual(s.messages, [{action:'remember', site, nonce:'confirmed', fingerprint}]);
  assert.deepEqual(await s.control.match(12, site, s.nonce), {action: 'observed', fingerprint});
  assert.equal(s.messages.length, 1);
});

test('a pending account page is retried until the reference loads, and remember never binds pending', async () => {
  const s = fixture();
  s.sequence = [{status: 'pending'}, {site, status: 'observed', fingerprint}];
  assert.deepEqual(await s.control.match(12, site, s.nonce), {action: 'observed', fingerprint});
  assert.deepEqual(s.reads, [12, 12]);
  const pending = fixture();
  pending.observation = {status: 'pending'};
  assert.equal(await pending.control.remember(site), 'pending');
  assert.deepEqual(pending.messages, []);
});

test('off-origin, inactive, private or replaced tabs and withdrawn access stop the read', async () => {
  for (const change of [{url: site + '.invalid'}, {active:false}, {incognito:true}, {id:19}]) {
    const s = fixture(); Object.assign(s.tab, change);
    assert.equal((await s.control.match(12, site, s.nonce)).action, 'off-origin');
    assert.deepEqual(s.reads, []);
  }
  for (const after of [s => {s.nonce = null;}, s => {s.tab.url = 'https://www.virginatlantic.com';}, s => {s.tab.id = 13;}]) {
    const s = fixture(); s.after = () => after(s);
    assert.equal(await s.control.remember(site), 'off-origin');
    assert.deepEqual(s.messages, []);
  }
});

test('unrecognized or cross-airline results never reach native storage', async () => {
  for (const observation of [null, {status:'auth-required'}, {status:'ambiguous'}, {status:'observed', fingerprint, site:site+'.invalid'},
      {status:'observed', fingerprint:'not-a-fingerprint', site}]) {
    const s = fixture(); s.observation = observation;
    assert.notEqual(await s.control.remember(site), 'bound');
    assert.deepEqual(s.messages, []);
  }
});
