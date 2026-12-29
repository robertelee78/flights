/* One-shot isolated-world expression; its completion value is the plain result.
 * Safari's executeScript does not await a Promise completion value, so the
 * digest is computed synchronously without WebCrypto.
 * No globals, messages, storage, network, navigation, or event handlers remain.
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
(function observeAccountControl() {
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

    function sha256Hex(message) {
      // Synchronous SHA-256 (FIPS 180-4). Callers restrict the input to ASCII.
      const bytes = [];
      for (let i = 0; i < message.length; i++) {
        const code = message.charCodeAt(i);
        if (code > 0x7f) return null;
        bytes.push(code);
      }
      const bits = bytes.length * 8;
      bytes.push(0x80);
      while (bytes.length % 64 !== 56) bytes.push(0);
      const high = Math.floor(bits / 0x100000000);
      const low = bits >>> 0;
      bytes.push((high >>> 24) & 0xff, (high >>> 16) & 0xff, (high >>> 8) & 0xff, high & 0xff,
        (low >>> 24) & 0xff, (low >>> 16) & 0xff, (low >>> 8) & 0xff, low & 0xff);
      const K = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
      ];
      const state = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
      const rotr = (value, count) => (value >>> count) | (value << (32 - count));
      const w = new Array(64);
      for (let offset = 0; offset < bytes.length; offset += 64) {
        for (let i = 0; i < 16; i++) {
          w[i] = ((bytes[offset + i * 4] << 24) | (bytes[offset + i * 4 + 1] << 16) |
            (bytes[offset + i * 4 + 2] << 8) | bytes[offset + i * 4 + 3]) | 0;
        }
        for (let i = 16; i < 64; i++) {
          const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
          const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
          w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
        }
        let [a, b, c, d, e, f, g, h] = state;
        for (let i = 0; i < 64; i++) {
          const s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
          const choose = (e & f) ^ (~e & g);
          const t1 = (h + s1 + choose + K[i] + w[i]) | 0;
          const s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
          const majority = (a & b) ^ (a & c) ^ (b & c);
          const t2 = (s0 + majority) | 0;
          h = g; g = f; f = e; e = (d + t1) | 0;
          d = c; c = b; b = a; a = (t1 + t2) | 0;
        }
        state[0] = (state[0] + a) | 0; state[1] = (state[1] + b) | 0;
        state[2] = (state[2] + c) | 0; state[3] = (state[3] + d) | 0;
        state[4] = (state[4] + e) | 0; state[5] = (state[5] + f) | 0;
        state[6] = (state[6] + g) | 0; state[7] = (state[7] + h) | 0;
      }
      return state.map(word => (word >>> 0).toString(16).padStart(8, '0')).join('');
    }

    const first = snapshot();
    if (first.status !== 'found') return first;
    const fingerprint = sha256Hex(`flights:safari-account-control:v1\0${site}\0${first.value}`);
    if (!/^[0-9a-f]{64}$/.test(fingerprint || '')) return unavailable();
    return { status: 'observed', site, fingerprint };
  } catch {
    // DOM transitions and unexpected state deny access; exceptions can contain
    // private page data and must never cross the isolated-world boundary.
    return unavailable();
  }
})()
