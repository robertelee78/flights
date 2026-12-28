const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createHandoffs } = require('../safari/popup.js');

const delta = 'https://www.delta.com';
const virgin = 'https://www.virginatlantic.com';
function fixture() {
  let state = {};
  let tab = { id: 17, url: `${delta}/` };
  let response = 'pending';
  let failure = false;
  const calls = [];
  const api = {
    tabs: { query: async query => { assert.deepEqual(query, { active: true, currentWindow: true }); return tab ? [tab] : []; } },
    storage: { session: {
      get: async () => structuredClone(state),
      set: async value => { state = structuredClone(value); },
    } },
    runtime: { sendNativeMessage: async (host, message) => {
      calls.push({ host, message });
      if (failure) throw new Error('disconnected');
      return { status: response };
    } },
  };
  return { api, calls, setTab: value => { tab = value; }, reply: value => { response = value; }, fail: value => { failure = value; } };
}
function controller(f) {
  const handoff = createHandoffs(f.api, () => 'nonce-1');
  return { ...handoff, start: async () => handoff.start(await handoff.activeTab()) };
}

test('approval cannot switch tabs and a wrong account ends the handoff', async () => {
  const f = fixture();
  const h = createHandoffs(f.api, () => 'nonce-1');
  const approved = await h.activeTab();
  f.setTab({ id: 18, url: delta });
  assert.equal(await h.start(approved), 'invalid-tab');
  assert.equal(f.calls.length, 0);
  await controller(f).start();
  f.reply('mismatch');
  assert.equal(await h.finish(delta, 'mismatch'), 'mismatch');
  assert.equal(f.calls[1].message.action, 'mismatch');
  assert.equal(await h.finish(delta, 'confirm'), 'missing');
});

test('explicit start and detached return survive popup recreation and cannot replay', async () => {
  const f = fixture();
  assert.equal(await controller(f).start(), 'pending');
  assert.deepEqual(f.calls[0], { host: 'com.flights.concierge', message: { action: 'start', site: delta, tab: 17, nonce: 'nonce-1' } });
  assert.equal(await controller(f).start(), 'already-pending');
  f.reply('confirmed');
  assert.equal(await controller(f).finish(delta, 'confirm'), 'confirmed');
  assert.deepEqual(f.calls[1].message, { action: 'confirm', site: delta, tab: 17, nonce: 'nonce-1' });
  assert.equal(await controller(f).finish(delta, 'confirm'), 'missing');
  assert.equal(f.calls.length, 2);
});

test('wrong tab or origin is reported as mismatch with the original binding', async () => {
  for (const tab of [{ id: 18, url: delta }, { id: 17, url: virgin }, { id: 17, url: 'https://www.delta.com.evil.test/' }, null]) {
    const f = fixture(); await controller(f).start(); f.setTab(tab); f.reply('mismatch');
    assert.equal(await controller(f).finish(delta, 'confirm'), 'mismatch');
    assert.deepEqual(f.calls[1].message, { action: 'mismatch', site: delta, tab: 17, nonce: 'nonce-1' });
    assert.equal(await controller(f).finish(delta, 'confirm'), 'missing');
  }
});

test('cancel, expiry, native busy and rejected starts never leave replayable returns', async () => {
  for (const [action, result] of [['cancel', 'cancelled'], ['confirm', 'expired'], ['confirm', 'denied']]) {
    const f = fixture(); await controller(f).start(); f.reply(result);
    assert.equal(await controller(f).finish(delta, action), result);
    assert.equal(await controller(f).finish(delta, action), 'missing');
  }
  const f = fixture(); f.reply('busy');
  assert.equal(await controller(f).start(), 'busy');
  assert.equal(await controller(f).finish(delta, 'confirm'), 'missing');
});

test('uncertain native failure retains start binding but consumes terminal return', async () => {
  const f = fixture(); f.fail(true);
  await assert.rejects(controller(f).start());
  assert.equal(await controller(f).start(), 'already-pending');
  await assert.rejects(controller(f).finish(delta, 'cancel'));
  assert.equal(await controller(f).finish(delta, 'cancel'), 'missing');
});

test('only exact supported origins and positive tab IDs start; separate sites coexist', async () => {
  const f = fixture();
  for (const tab of [{ id: 17, url: 'http://www.delta.com/' }, { id: 17, url: 'https://delta.com/' }, { id: 0, url: delta }, null]) {
    f.setTab(tab); assert.equal(await controller(f).start(), 'invalid-tab');
  }
  assert.equal(f.calls.length, 0);
  f.setTab({ id: 17, url: delta }); await controller(f).start();
  f.setTab({ id: 18, url: virgin }); await controller(f).start();
  assert.deepEqual(Object.keys(await controller(f).read()).sort(), [delta, virgin].sort());
});
