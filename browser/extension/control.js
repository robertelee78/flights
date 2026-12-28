'use strict';
let busy = false;
chrome.runtime.onMessage.addListener((message, sender) => {
  if (sender.id === chrome.runtime.id && !sender.tab && typeof message.trialStatus === 'string') {
    document.getElementById('signin-state').textContent = message.trialStatus;
  }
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
