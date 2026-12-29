/* One-shot isolated-world expression; its completion value is a Promise.
 * No globals, messages, storage, network, navigation, or event handlers remain.
 * The caller must await the resolved value (Safari MV2 qualification required).
 *
 * UNQUALIFIED SITE CONTRACT, exercised ONLY with synthetic DOM fixtures:
 *   https://www.delta.com: / or /flightsearch/book-a-flight (optional final /)
 *     header button[aria-label="SkyMiles account"]
 *     direct, visible leaf spans: "SkyMiles number", then exactly 10 ASCII digits
 *   https://www.virginatlantic.com: /, /en-US or /en-US/
 *     header button[aria-label="Flying Club account"]
 *     direct, visible leaf spans: "Flying Club number", then exactly 10 ASCII digits
 * No query/fragment, frames, identity pages, expandable menus or other layouts.
 * These are conservative semantic contracts, NOT claims of actual site markup,
 * complete reference formats, or live support. A mismatch is unavailable; never
 * add speculative selector fallbacks or collect a page to discover a reference.
 * Authentication markers below are presence/visibility checks only. Neither
 * inputs, credential fields, links' targets nor dialog contents are read.
 */
(async function observeAccountControl() {
  const unavailable = () => ({ status: 'unavailable' });
  const contracts = {
    'https://www.delta.com': {
      paths: ['/', '/flightsearch/book-a-flight', '/flightsearch/book-a-flight/'],
      control: 'button[aria-label="SkyMiles account"]',
      label: 'SkyMiles number',
    },
    'https://www.virginatlantic.com': {
      paths: ['/', '/en-US', '/en-US/'],
      control: 'button[aria-label="Flying Club account"]',
      label: 'Flying Club number',
    },
  };
  const authSelector = [
    'button[aria-label="Sign in"]', 'button[aria-label="Log in"]',
    'a[aria-label="Sign in"]', 'a[aria-label="Log in"]',
    'form[aria-label="Sign in"]', 'form[aria-label="Log in"]',
    'form[aria-label="Verify your identity"]',
    'button[aria-label="Log in, opens in new popup"]', 'button[aria-label="Open logged out menu"]',
  ].join(', ');
  const overlaySelector = 'dialog[open], [role="dialog"], [aria-modal="true"], iframe';

  try {
    const site = location.origin;
    if (!Object.hasOwn(contracts, site)) return { status: 'off-origin' };
    const contract = contracts[site];
    const page = location.pathname;
    const initialDocument = document;
    function currentPage() {
      if (location.origin !== site) return { status: 'off-origin' };
      if (window.top !== window || document !== initialDocument ||
          location.pathname !== page || !contract.paths.includes(page) ||
          location.search !== '' || location.hash !== '' ||
          document.contentType !== 'text/html' || document.visibilityState !== 'visible' ||
          !['interactive', 'complete'].includes(document.readyState)) return unavailable();
      return null;
    }

    // Metadata only: never read ancestor text, body, inputs, or page HTML.
    function visible(element) {
      if (!element.isConnected) return false;
      for (let node = element; node; node = node.parentElement) {
        const style = getComputedStyle(node);
        if (node.hidden || node.inert || node.getAttribute('aria-hidden') === 'true' ||
            style.display === 'none' || style.visibility === 'hidden' ||
            style.visibility === 'collapse' || style.contentVisibility === 'hidden' ||
            Number(style.opacity) !== 1 || style.filter && style.filter !== 'none' ||
            style.maskImage && style.maskImage !== 'none' ||
            style.webkitMaskImage && style.webkitMaskImage !== 'none') return false;
      }
      const rect = element.getBoundingClientRect();
      return [rect.left, rect.top, rect.right, rect.bottom, rect.width, rect.height].every(Number.isFinite) &&
        rect.width > 0 && rect.height > 0 && rect.left >= 0 && rect.top >= 0 &&
        rect.right <= window.innerWidth && rect.bottom <= window.innerHeight;
    }

    function readableLeaf(element) {
      if (element.tagName !== 'SPAN' || element.children.length !== 0 || !visible(element)) return false;
      const style = getComputedStyle(element);
      if (element.scrollWidth > element.clientWidth || element.scrollHeight > element.clientHeight ||
          Number.parseFloat(style.fontSize) <= 0 || style.color === 'transparent' ||
          style.color === 'rgba(0, 0, 0, 0)' || style.webkitTextFillColor === 'transparent' ||
          style.webkitTextFillColor === 'rgba(0, 0, 0, 0)' ||
          style.webkitTextSecurity && style.webkitTextSecurity !== 'none' ||
          style.webkitLineClamp && !['none', '0'].includes(style.webkitLineClamp) ||
          style.clipPath && style.clipPath !== 'none' ||
          style.clip && style.clip !== 'auto' ||
          style.textIndent && Number.parseFloat(style.textIndent) !== 0) return false;
      for (const pseudo of ['::before', '::after']) {
        const content = getComputedStyle(element, pseudo).content;
        if (content && !['none', 'normal', '""', "''"].includes(content)) return false;
      }
      const rect = element.getBoundingClientRect();
      // Reject occlusion rather than accepting text underneath another control.
      return [[rect.left + rect.width / 2, rect.top + rect.height / 2],
        [rect.left + 1, rect.top + 1], [rect.right - 1, rect.bottom - 1]]
        .every(([x, y]) => {
          const hit = document.elementFromPoint(x, y);
          return hit === element || element.contains(hit);
        });
    }

    function snapshot() {
      const stopped = currentPage();
      if (stopped) return stopped;
      if ([...document.querySelectorAll(authSelector)].some(visible)) return { status: 'auth-required' };
      // An unknown visible modal is unsupported, not evidence that signing in helps.
      if ([...document.querySelectorAll(overlaySelector)].some(visible)) return unavailable();
      const headers = [...document.querySelectorAll('header')].filter(visible);
      if (headers.length > 1) return { status: 'ambiguous' };
      if (headers.length !== 1) return unavailable();
      const controls = headers[0].querySelectorAll(contract.control);
      if (controls.length > 1) return { status: 'ambiguous' };
      if (controls.length !== 1) return unavailable();
      const control = controls[0];
      if (!visible(control) || control.disabled || control.getAttribute('aria-disabled') === 'true' ||
          control.children.length !== 2 ||
          [...control.childNodes].some(node => node.nodeType !== 1 &&
            (node.nodeType !== 3 || node.nodeValue.trim() !== ''))) return unavailable();
      const [label, reference] = control.children;
      if (!readableLeaf(label) || !readableLeaf(reference)) return unavailable();
      // Only these two approved leaf spans are read. Reject hidden nested text,
      // masked/partial references, punctuation, grouping and alternate formats.
      if (label.textContent.trim() !== contract.label) return unavailable();
      const value = reference.textContent.trim();
      if (!/^[0-9]{10}$/.test(value)) return unavailable();
      return { control, label, reference, value };
    }

    const first = snapshot();
    if (first.status) return first;
    if (typeof TextEncoder !== 'function' || typeof crypto === 'undefined' || !crypto.subtle) return unavailable();
    const bytes = new TextEncoder().encode(`flights:safari-account-control:v1\0${site}\0${first.value}`);
    let digest;
    try {
      digest = await crypto.subtle.digest('SHA-256', bytes);
    } finally {
      bytes.fill(0);
    }
    const last = snapshot();
    if (last.status) return last;
    if (last.control !== first.control || last.label !== first.label || last.reference !== first.reference ||
        last.value !== first.value) return { status: 'ambiguous' };
    const fingerprint = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
    if (!/^[0-9a-f]{64}$/.test(fingerprint)) return unavailable();
    return { status: 'observed', site, fingerprint };
  } catch {
    // DOM transitions and unavailable crypto deny access; exceptions can contain
    // private page data and must never cross the isolated-world boundary.
    return unavailable();
  }
})()
