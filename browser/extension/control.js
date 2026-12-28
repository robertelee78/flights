'use strict';
let busy = false;
// The page opened by the launcher is an exercise. Only a toolbar invocation
// can receive activeTab, and no origin or account detail is shown here.
chrome.tabs.getCurrent().then(tab => {
  document.getElementById('selected').hidden = Boolean(tab);
  document.getElementById('exercise').hidden = !tab;
});
for (const button of document.querySelectorAll('button[data-operation]')) {
  button.addEventListener('click', async event => {
    if (!event.isTrusted) return;
    const operation = button.dataset.operation;
    const stops = ['user_control', 'cancel', 'disable', 'interrupt', 'selected-cancel'];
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
