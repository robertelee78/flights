/* One-shot isolated-world expression; its completion value is a Promise.
 * No globals, messages, storage, network, navigation, or event handlers remain.
 * The caller must await the resolved value (Safari MV2 qualification required).
 *
 * LIVE OBSERVED SITE CONTRACT (Delta and Virgin Atlantic, 2026-12-29):
 *   https://www.delta.com/myskymiles/overview
 *     div.skymiles-medallion-banner__details__container__right__skymiles-wrapper
 *       > span.…__title "SKYMILES #"
 *       > span.…__subtitle exactly 10 ASCII digits
 *   https://www.virginatlantic.com/flying-club/account/overview
 *     p[data-testid="membership-number"] "Membership number:" + exactly 10 ASCII digits
 * Search pages remain allowed only to report signed-out authentication markers.
 * No query/fragment, frames, identity pages, expandable menus, hidden or partial
 * references, speculative fallbacks or page discovery. Only the approved
 * label/reference controls are read; digits leave only as a namespaced hash.
 */
(async function observeAccountControl() {
  const unavailable = () => ({ status: 'unavailable' });
  const contracts = {
    'https://www.delta.com': {
      paths: ['/', '/flightsearch/book-a-flight', '/flightsearch/book-a-flight/', '/myskymiles/overview'],
      referencePath: '/myskymiles/overview',
      reference() {
        const base = 'skymiles-medallion-banner__details__container__right__skymiles-wrapper';
        const labels = [...document.querySelectorAll('span')].filter(el => hasClass(el, base + '__title'));
        const matches = [];
        let pending = 0;
        for (const label of labels) {
          if (!visible(label) || label.children.length !== 0) continue;
          if (label.textContent.trim() !== 'SKYMILES #') continue;
          if (!readableLeaf(label)) return unavailable();
          const container = label.parentElement;
          if (!container || container.tagName !== 'DIV' || !hasClass(container, base) ||
              container.children.length !== 2 || !visible(container)) return unavailable();
          const value = container.children[1];
          if (container.children[0] !== label || value.tagName !== 'SPAN' || value.children.length !== 0 ||
              !hasClass(value, base + '__subtitle')) return unavailable();
          const raw = value.textContent.trim();
          if (raw === '') { pending++; continue; }
          if (!readableLeaf(value)) return unavailable();
          matches.push({ label, reference: value, value: raw });
        }
        if (matches.length > 1 || (matches.length && pending)) return { status: 'ambiguous' };
        if (matches.length === 1) {
          if (!/^[0-9]{10}$/.test(matches[0].value)) return unavailable();
          return matches[0];
        }
        if (pending) return { status: 'pending' };
        return null;
      },
    },
    'https://www.virginatlantic.com': {
      paths: ['/', '/en-US', '/en-US/', '/flying-club/account/overview'],
      referencePath: '/flying-club/account/overview',
      reference() {
        const nodes = [...document.querySelectorAll('p[data-testid="membership-number"]')];
        const matches = [];
        let pending = 0;
        for (const node of nodes) {
          if (node.tagName !== 'P' || node.children.length !== 0 || !readableLeaf(node)) return unavailable();
          const text = node.textContent.trim();
          if (/^Membership number:\s*$/.test(text)) { pending++; continue; }
          const match = /^Membership number:\s*([0-9]{10})$/.exec(text);
          if (!match) return unavailable();
          matches.push({ label: node, reference: node, value: match[1] });
        }
        if (matches.length > 1 || (matches.length && pending)) return { status: 'ambiguous' };
        if (matches.length === 1) return matches[0];
        if (pending) return { status: 'pending' };
        return null;
      },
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
    function hasClass(element, name) {
      return (element.getAttribute('class') || '').split(/\s+/).includes(name);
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
      if (!['SPAN', 'P'].includes(element.tagName) || element.children.length !== 0 || !visible(element)) return false;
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
      if (location.pathname !== contract.referencePath) return unavailable();
      const found = contract.reference();
      if (!found) return unavailable();
      if (found.status) return found;
      return { status: 'found', label: found.label, reference: found.reference, value: found.value };
    }

    const first = snapshot();
    if (first.status !== 'found') return first;
    if (typeof TextEncoder !== 'function' || typeof crypto === 'undefined' || !crypto.subtle) return unavailable();
    const bytes = new TextEncoder().encode(`flights:safari-account-control:v1\0${site}\0${first.value}`);
    let digest;
    try {
      digest = await crypto.subtle.digest('SHA-256', bytes);
    } finally {
      bytes.fill(0);
    }
    const last = snapshot();
    if (last.status !== 'found') return last;
    if (last.label !== first.label || last.reference !== first.reference ||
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
