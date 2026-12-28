// Safari separates extension instances by profile but shares site permissions.
// Use only the extension's own local identifier, never a page or account URL.
(() => {
  const base = new URL(browser.runtime.getURL('/'));
  const instance = base.protocol === 'safari-web-extension:' && !browser.extension.inIncognitoContext
    ? base.hostname : null;
  globalThis.flightTransport = {
    sendNativeMessage(host, message) {
      return browser.runtime.sendNativeMessage(host, { ...message, instance });
    },
  };
})();
