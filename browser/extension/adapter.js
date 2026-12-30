'use strict';
// This adapter is shipped with the dedicated extension; DOM strings are data,
// never selectors, commands, approval, extraction instructions or grant sources.
(() => {
  const states = ['research', 'selected', 'revalidated', 'preparing', 'review'];
  const controls = {
    search: ['Search synthetic flights', 'research', 'selected'],
    revalidate: ['Revalidate exact itinerary', 'selected', 'revalidated'],
    seat: ['Choose reversible window seat', 'revalidated', 'preparing'],
    review: ['View non-binding review', 'preparing', 'review']
  };
  let reads = 0;
  let attached = false;
  const root = document.getElementById('journey');
  const snapshot = () => {
    reads += 1;
    document.getElementById('read-count').textContent = String(reads);
    if (!root || !states.includes(root.dataset.state)) throw new Error('unknown_page');
    if (document.querySelector('[data-auth],input[type=password],iframe,form')) {
      throw new Error('human_control_required');
    }
    return {state: root.dataset.state, revision: root.dataset.revision,
      party: Number(root.dataset.party), total: Number(root.dataset.total),
      currency: root.dataset.currency, seat: root.dataset.seat, account: root.dataset.account,
      passenger: root.dataset.passenger, transfer: root.dataset.transfer,
      equipment: root.dataset.equipment};
  };
  const port = chrome.runtime.connect({name: 'controlled-fixture'});
  chrome.tabs.getCurrent().then(tab => port.postMessage({kind: 'identity', tab: tab.id}));
  port.onMessage.addListener(message => {
    if (message.kind === 'ready') {
      document.getElementById('access').textContent = 'Detached — ready for activation';
      return;
    }
    if (message.kind === 'detach') {
      attached = false;
      document.getElementById('access').textContent = 'Detached — user controls this page';
      port.postMessage({kind: 'detached', id: message.id});
      return;
    }
    if (message.kind === 'probe') {
      // Only an explicit activation on the trusted control surface requests this.
      try { port.postMessage({kind: 'result', id: message.id, snapshot: snapshot()}); }
      catch (_) { port.postMessage({kind: 'error', id: message.id}); }
      return;
    }
    if (message.kind !== 'command') return;
    if (!attached && message.action !== 'attach') {
      port.postMessage({kind: 'error', id: message.id}); return;
    }
    if (message.action === 'attach') {
      attached = true;
      document.getElementById('access').textContent = 'Attached — reversible synthetic steps only';
      port.postMessage({kind: 'attached', id: message.id}); return;
    }
    try {
      const before = snapshot();
      if (before.state !== message.state || before.revision !== 'r1' || before.total !== 120000
          || before.currency !== 'USD' || before.party !== 2 || before.account !== 'anonymous') {
        throw new Error('changed_selection');
      }
      if (message.action === 'passenger') {
        // The value comes only from the native local dialog, never from page text.
        const input = document.querySelector('#passenger-name');
        const confirm = document.querySelector('[data-passenger-confirm]');
        if (!input || !confirm || before.state !== 'revalidated' || before.passenger !== 'none'
            || typeof message.name !== 'string' || !message.name.trim() || message.name.length > 120) {
          throw new Error('action_denied');
        }
        input.value = message.name;
        confirm.click();
      } else if (message.action !== 'read') {
        const rule = controls[message.action];
        if (!rule || before.state !== rule[1]) throw new Error('action_denied');
        const buttons = [...document.querySelectorAll('button')].filter(b => b.textContent === rule[0]);
        if (buttons.length !== 1 || buttons[0].dataset.effect !== 'reversible'
            || buttons[0].disabled || buttons[0].hidden || buttons[0].getClientRects().length !== 1) {
          throw new Error('ambiguous_control');
        }
        buttons[0].click();
        // The page itself owns state. Never manufacture a successful postcondition.
      }
      port.postMessage({kind: 'result', id: message.id, snapshot: snapshot()});
    } catch (_) {
      attached = false;
      document.getElementById('access').textContent = 'Detached — unsupported or changed page';
      port.postMessage({kind: 'error', id: message.id});
    }
  });
  port.onDisconnect.addListener(() => {
    attached = false;
    document.getElementById('access').textContent = 'Detached — connection closed';
  });
})();
