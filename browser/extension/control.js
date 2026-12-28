'use strict';
let busy = false;
chrome.tabs.getCurrent().then(tab => {
  document.getElementById('exercise').hidden = !tab;
  document.getElementById('signin').hidden = Boolean(tab);
});
for (const button of document.querySelectorAll('button[data-operation]')) {
  button.addEventListener('click', async event => {
    if (!event.isTrusted) return;
    const operation = button.dataset.operation;
    const stops = ['user_control', 'cancel', 'disable', 'interrupt'];
    if (busy && !stops.includes(operation)) return;
    busy = true;
    try {
      const result = await chrome.runtime.sendMessage({operation});
      document.getElementById('result').textContent = JSON.stringify(result);
    } catch (_) {
      document.getElementById('result').textContent = '{"status":"blocked","reason":"native_unavailable"}';
    } finally { busy = false; console.info('flights-control-complete'); }
  });
}
