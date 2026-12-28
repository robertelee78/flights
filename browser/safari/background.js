// No page listener, tab access, or airline state is needed to check transport.
const host = 'com.flights.concierge';
const port = browser.runtime.connectNative(host);
async function answer(id) {
  if (typeof id !== 'string' || !/^[0-9a-f-]{36}$/i.test(id)) {
    await browser.runtime.sendNativeMessage(host, { action: 'bridge-invalid' });
    return;
  }
  await browser.runtime.sendNativeMessage(host, { action: 'bridge-check', id });
}
port.onMessage.addListener(message => answer(message?.userInfo?.id ?? message?.id ?? message?.message?.id));
browser.runtime.sendNativeMessage(host, { action: 'bridge-ready' }).then(reply => {
  if (reply?.status === 'ready' && Array.isArray(reply.checks)) {
    for (const id of reply.checks) answer(id);
  }
});
