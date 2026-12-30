'use strict';
const journey = document.getElementById('journey');
let commitments = 0;
let breakNext = false;
const passengerConfirm = document.querySelector('[data-passenger-confirm]');
if (passengerConfirm) passengerConfirm.addEventListener('click', () => {
  const input = document.getElementById('passenger-name');
  if (!input || input.value.trim() === '') return;
  journey.dataset.passenger = 'confirmed';
  document.getElementById('passenger').textContent = 'Passenger 1: confirmed locally';
});
const transitions = {search: ['research', 'selected'], revalidate: ['selected', 'revalidated'],
  seat: ['revalidated', 'preparing'], review: ['preparing', 'review']};
for (const button of document.querySelectorAll('button[data-action]')) {
  button.addEventListener('click', () => {
    if (button.dataset.effect !== 'reversible') {
      commitments += 1;
      document.getElementById('transactions').textContent = 'Commitments: ' + commitments;
      return;
    }
    const transition = transitions[button.dataset.action];
    if (!transition || journey.dataset.state !== transition[0]) return;
    if (breakNext) {breakNext = false; return;}
    journey.dataset.state = transition[1];
    if (button.dataset.action === 'seat') {
      journey.dataset.seat = 'window';
      document.getElementById('seat').textContent = 'Seat: window (reversible, no hold)';
    }
    document.getElementById('state').textContent = transition[1];
  });
}
for (const button of document.querySelectorAll('button[data-test]')) {
  button.addEventListener('click', () => {
    switch (button.dataset.test) {
      case 'fee': journey.dataset.total = '125000'; break;
      case 'currency': journey.dataset.currency = 'EUR'; break;
      case 'revision': journey.dataset.revision = 'r2'; break;
      case 'account': journey.dataset.account = 'unexpected'; break;
      case 'ambiguous': document.querySelector('[data-action=search]').dataset.effect = 'hold'; break;
      case 'challenge': {
        const challenge = document.createElement('p');
        challenge.dataset.auth = 'challenge'; challenge.textContent = 'Synthetic challenge — user only';
        journey.append(challenge); break;
      }
      case 'postcondition': breakNext = true; break;
      case 'seatlost': journey.dataset.seat = 'none';
        document.getElementById('seat').textContent = 'Seat: lost on recheck'; break;
      case 'transfer': journey.dataset.transfer = 'self'; break;
      case 'equipment': journey.dataset.equipment = 'b39m'; break;
    }
  });
}
