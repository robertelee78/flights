const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createHash, webcrypto } = require('node:crypto');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const script = new vm.Script(readFileSync(require.resolve('../safari/account-control.js'), 'utf8'));
const delta = 'https://www.delta.com';
const virgin = 'https://www.virginatlantic.com';
// Entirely invented values and DOM; no captured airline pages or account data.
const syntheticReference = '0000000042';
const changedReference = '0000000043';
const labels = new Map([[delta, ['SkyMiles account', 'SkyMiles number']],
  [virgin, ['Flying Club account', 'Flying Club number']]]);
const defaults = { display: 'block', visibility: 'visible', opacity: '1', contentVisibility: 'visible',
  fontSize: '16px', color: 'rgb(0, 0, 0)', webkitTextFillColor: 'rgb(0, 0, 0)',
  webkitTextSecurity: 'none', webkitLineClamp: 'none', clipPath: 'none', clip: 'auto' };
const forbidden = () => { throw new Error('Forbidden private or unrelated browser read'); };

class Element {
  constructor(tag, attrs = {}, text = '', rect = [0, 0, 400, 60]) {
    this.tagName = tag.toUpperCase();
    this.attrs = attrs;
    this.text = text;
    this.rect = rect;
    this.style = { ...defaults };
    this.children = [];
    this.childNodes = [];
    this.nodeType = 1;
    this.parentElement = null;
    this.hidden = false;
    this.inert = false;
    this.disabled = false;
    this.scrollWidth = this.clientWidth = rect[2];
    this.scrollHeight = this.clientHeight = rect[3];
  }
  append(child) {
    child.parentElement = this;
    this.children.push(child);
    this.childNodes.push(child);
    return child;
  }
  get isConnected() {
    let node = this;
    while (node.parentElement) node = node.parentElement;
    return node.tagName === 'HTML';
  }
  get textContent() {
    if (this.tagName !== 'SPAN') return forbidden();
    return this.text;
  }
  get innerHTML() { return forbidden(); }
  get value() { return forbidden(); }
  getAttribute(name) {
    if (!['aria-hidden', 'aria-disabled'].includes(name)) return forbidden();
    return this.attrs[name] ?? null;
  }
  getBoundingClientRect() {
    const [left, top, width, height] = this.rect;
    return { left, top, width, height, right: left + width, bottom: top + height };
  }
  contains(other) {
    for (let node = other; node; node = node.parentElement) if (node === this) return true;
    return false;
  }
  querySelectorAll(selector) {
    const selectors = [];
    let current = '', quoted = false;
    for (const char of selector) {
      if (char === '"') quoted = !quoted;
      if (char === ',' && !quoted) { selectors.push(current.trim()); current = ''; }
      else current += char;
    }
    selectors.push(current.trim());
    const result = [];
    function visit(node) {
      for (const child of node.children) {
        if (selectors.some(part => matches(child, part))) result.push(child);
        visit(child);
      }
    }
    visit(this);
    return result;
  }
}

function matches(element, selector) {
  const parsed = /^([a-z]+)?(?:\[([a-z-]+)(?:="([^"]*)")?\])?$/.exec(selector);
  assert.ok(parsed, 'Synthetic selector grammar must remain narrow');
  const [, tag, attr, value] = parsed;
  return (!tag || element.tagName === tag.toUpperCase()) &&
    (!attr || Object.hasOwn(element.attrs, attr) && (value === undefined || element.attrs[attr] === value));
}

function fixture({ site = delta, path = '/', reference = syntheticReference } = {}) {
  const root = new Element('html', {}, '', [0, 0, 800, 600]);
  const body = root.append(new Element('body', {}, '', [0, 0, 800, 600]));
  const header = body.append(new Element('header'));
  const [accountLabel, referenceLabel] = labels.get(site) || labels.get(delta);
  const control = header.append(new Element('button', { 'aria-label': accountLabel }, '', [10, 10, 260, 35]));
  const label = control.append(new Element('span', {}, referenceLabel, [15, 15, 110, 20]));
  const value = control.append(new Element('span', {}, reference, [130, 15, 120, 20]));
  const reads = [];
  const location = { origin: site, pathname: path, search: '', hash: '' };
  Object.defineProperty(location, 'href', { get: forbidden });
  const window = { innerWidth: 800, innerHeight: 600 };
  window.top = window;
  const document = {
    contentType: 'text/html', visibilityState: 'visible', readyState: 'complete',
    querySelectorAll(selector) {
      reads.push(selector);
      if (/body|input|password|\*/i.test(selector)) return forbidden();
      return root.querySelectorAll(selector);
    },
    elementFromPoint(x, y) {
      let hit = null;
      function visit(node) {
        if (node.hidden || node.inert || node.attrs['aria-hidden'] === 'true' ||
            node.style.display === 'none' || node.style.visibility !== 'visible') return;
        const r = node.getBoundingClientRect();
        if (x < r.left || x >= r.right || y < r.top || y >= r.bottom) return;
        hit = node;
        node.children.forEach(visit);
      }
      visit(root);
      return hit;
    },
  };
  for (const property of ['body', 'cookie', 'activeElement', 'forms', 'links', 'title']) {
    Object.defineProperty(document, property, { get: forbidden });
  }
  const context = { location, window, document, TextEncoder, crypto: webcrypto,
    getComputedStyle: (element, pseudo) => pseudo ? { content: element.pseudoContent || 'none' } : element.style,
    console: { log: forbidden, error: forbidden, warn: forbidden }, fetch: forbidden };
  for (const property of ['localStorage', 'sessionStorage', 'browser', 'chrome', 'navigator']) {
    Object.defineProperty(context, property, { get: forbidden });
  }
  const run = async () => {
    const completion = script.runInNewContext(context);
    assert.equal(typeof completion.then, 'function', 'Injected expression must complete with a Promise');
    return JSON.parse(JSON.stringify(await completion));
  };
  return { root, body, header, control, label, value, reads, location, window, document, context, run };
}

function fingerprint(site, reference = syntheticReference) {
  return createHash('sha256').update(`flights:safari-account-control:v1\0${site}\0${reference}`).digest('hex');
}
function auth(f, tag = 'button', label = 'Sign in') {
  return f.body.append(new Element(tag, { 'aria-label': label }, '', [400, 0, 100, 40]));
}
function duplicate(f) {
  const control = f.header.append(new Element('button', { ...f.control.attrs }, '', [10, 60, 260, 35]));
  control.append(new Element('span', {}, f.label.text, [15, 65, 110, 20]));
  control.append(new Element('span', {}, f.value.text, [130, 65, 120, 20]));
  return control;
}
function duringDigest(f, change) {
  f.context.crypto = { subtle: { async digest(algorithm, bytes) {
    const result = await webcrypto.subtle.digest(algorithm, bytes);
    change();
    return result;
  } } };
}

test('self-contained injected expression returns only an origin and namespaced lowercase fingerprint', async () => {
  for (const [site, path] of [[delta, '/'], [delta, '/flightsearch/book-a-flight'],
    [delta, '/flightsearch/book-a-flight/'], [virgin, '/'], [virgin, '/en-US'], [virgin, '/en-US/']]) {
    const result = await fixture({ site, path }).run();
    assert.deepEqual(result, { status: 'observed', site, fingerprint: fingerprint(site) });
    assert.match(result.fingerprint, /^[0-9a-f]{64}$/);
    assert.equal(JSON.stringify(result).includes(syntheticReference), false);
  }
  assert.notEqual(fingerprint(delta), fingerprint(virgin));
  assert.notEqual(fingerprint(delta), fingerprint(delta, changedReference));
});

test('off-origin and unsupported pages stop before querying any DOM', async () => {
  for (const site of ['http://www.delta.com', 'https://delta.com', 'https://www.delta.com.example',
    'https://www.delta.com:8443', 'https://www.virginatlantic.com.example', 'https://identity.virginatlantic.com']) {
    const f = fixture({ site });
    assert.deepEqual(await f.run(), { status: 'off-origin' });
    assert.deepEqual(f.reads, []);
  }
  for (const site of [delta, virgin]) {
    for (const path of ['/login', '/myprofile', '/account', '/checkout', '/book/payment', '/identity', '/flightsearch/unknown']) {
      const f = fixture({ site, path });
      assert.deepEqual(await f.run(), { status: 'unavailable' });
      assert.deepEqual(f.reads, []);
    }
  }
  const f = fixture({ site: virgin, path: '/flightsearch/book-a-flight' });
  assert.deepEqual(await f.run(), { status: 'unavailable' });
});

test('queries, fragments, frames, hidden or loading documents cannot qualify', async () => {
  for (const change of [f => { f.location.search = '?session=synthetic'; }, f => { f.location.hash = '#account'; },
    f => { f.window.top = {}; }, f => { f.document.visibilityState = 'hidden'; },
    f => { f.document.readyState = 'loading'; }, f => { f.document.contentType = 'application/xhtml+xml'; }]) {
    const f = fixture();
    change(f);
    assert.deepEqual(await f.run(), { status: 'unavailable' });
    assert.deepEqual(f.reads, []);
  }
});

test('visible explicit authentication markers stop without reading form or link contents', async () => {
  for (const [tag, label] of [['button', 'Sign in'], ['button', 'Log in'], ['a', 'Sign in'], ['a', 'Log in'],
    ['form', 'Sign in'], ['form', 'Log in'], ['form', 'Verify your identity'],
    ['button', 'Log in, opens in new popup'], ['button', 'Open logged out menu']]) {
    const f = fixture();
    const marker = auth(f, tag, label);
    Object.defineProperty(marker, 'textContent', { get: forbidden });
    assert.deepEqual(await f.run(), { status: 'auth-required' });
  }
  const f = fixture();
  auth(f).hidden = true;
  assert.equal((await f.run()).status, 'observed');
});

test('unknown visible dialogs stop as unsupported rather than claiming sign-in will help', async () => {
  for (const [tag, attrs] of [['dialog', { open: '' }], ['section', { role: 'dialog' }],
    ['section', { 'aria-modal': 'true' }], ['iframe', {}]]) {
    const f = fixture();
    f.body.append(new Element(tag, attrs, '', [400, 0, 100, 40]));
    assert.deepEqual(await f.run(), { status: 'unavailable' });
  }
});

test('requires a unique visible header and exactly one approved airline account button', async () => {
  for (const change of [f => { f.header.hidden = true; }, f => { f.control.attrs['aria-label'] = 'Other account'; },
    f => { f.control.disabled = true; }, f => { f.control.attrs['aria-disabled'] = 'true'; },
    f => { f.label.text = 'Account number'; }, f => { f.label.text = 'Flying Club number'; },
    f => { f.control.children.pop(); f.control.childNodes.pop(); }]) {
    const f = fixture();
    change(f);
    assert.deepEqual(await f.run(), { status: 'unavailable' });
  }
  for (const change of [f => { duplicate(f); }, f => { duplicate(f).hidden = true; },
    f => { f.body.append(new Element('header', {}, '', [400, 0, 100, 40])); }]) {
    const f = fixture();
    change(f);
    assert.deepEqual(await f.run(), { status: 'ambiguous' });
  }
  const f = fixture();
  f.body.append(new Element('header')).hidden = true;
  assert.equal((await f.run()).status, 'observed');
});

test('rejects masked, incomplete, grouped, non-ASCII, absent and alternate reference formats', async () => {
  for (const reference of ['', '000000042', '00000000042', '******0042', '••••••0042', '000 000 0042',
    '0000000042 suffix', 'Synthetic person', '００００００００４２', '00000\n00042']) {
    assert.deepEqual(await fixture({ reference }).run(), { status: 'unavailable' });
  }
  const f = fixture({ reference: `  ${syntheticReference}  ` });
  f.label.text = '  SkyMiles number  ';
  assert.equal((await f.run()).fingerprint, fingerprint(delta));
});

test('rejects hidden, clipped, masked, disabled, offscreen, occluded or nested reference text', async () => {
  for (const change of [f => { f.value.hidden = true; }, f => { f.header.inert = true; },
    f => { f.header.attrs['aria-hidden'] = 'true'; }, f => { f.control.style.display = 'none'; },
    f => { f.value.style.visibility = 'hidden'; }, f => { f.header.style.opacity = '0'; },
    f => { f.header.style.opacity = '0.01'; }, f => { f.header.style.filter = 'opacity(0)'; },
    f => { f.value.style.maskImage = 'linear-gradient(transparent, transparent)'; },
    f => { f.value.style.textIndent = '-10000px'; }, f => { f.value.pseudoContent = '"******0042"'; },
    f => { f.value.style.contentVisibility = 'hidden'; }, f => { f.value.style.webkitTextSecurity = 'disc'; },
    f => { f.value.style.webkitLineClamp = '1'; }, f => { f.value.style.clipPath = 'inset(90%)'; },
    f => { f.value.style.fontSize = '0px'; }, f => { f.value.style.color = 'transparent'; },
    f => { f.value.style.webkitTextFillColor = 'rgba(0, 0, 0, 0)'; },
    f => { f.value.scrollWidth = f.value.clientWidth + 1; },
    f => { f.value.scrollHeight = f.value.clientHeight + 1; }, f => { f.value.rect[0] = -1; },
    f => { f.value.rect[2] = 0; }, f => { f.value.rect[0] = 790; },
    f => { f.value.append(new Element('span', {}, syntheticReference)); },
    f => { f.body.append(new Element('section', {}, '', [130, 15, 120, 20])); },
    f => { f.control.append(new Element('span', {}, changedReference)); },
    f => { f.control.childNodes.push({ nodeType: 3, nodeValue: changedReference }); }]) {
    const f = fixture();
    change(f);
    assert.deepEqual(await f.run(), { status: 'unavailable' });
  }
});

test('does not discover references from page text, arbitrary fields, links, attributes or storage', async () => {
  const f = fixture();
  f.value.text = 'unavailable';
  f.body.append(new Element('input', { value: syntheticReference }));
  f.body.append(new Element('a', { href: `/account/${syntheticReference}` }));
  f.body.append(new Element('span', { 'data-account': syntheticReference }, syntheticReference));
  f.body.append(new Element('input', { type: 'password' }));
  assert.deepEqual(await f.run(), { status: 'unavailable' });
});

test('rechecks origin, page, control, authentication and reference after asynchronous hashing', async () => {
  const changes = [
    [f => { f.location.origin = virgin; }, 'off-origin'],
    [f => { f.location.pathname = '/account'; }, 'unavailable'],
    [f => { f.location.search = '?changed'; }, 'unavailable'],
    [f => { f.value.text = changedReference; }, 'ambiguous'],
    [f => { duplicate(f); }, 'ambiguous'],
    [f => { auth(f); }, 'auth-required'],
    [f => { f.control.hidden = true; }, 'unavailable'],
    [f => { const old = f.value; const next = new Element('span', {}, old.text, [...old.rect]);
      next.parentElement = f.control; f.control.children[1] = next; f.control.childNodes[1] = next; }, 'ambiguous'],
  ];
  for (const [change, status] of changes) {
    const f = fixture();
    duringDigest(f, () => change(f));
    assert.deepEqual(await f.run(), { status });
  }
});

test('hash failures and DOM errors remain sanitized; temporary encoded reference bytes are cleared', async () => {
  for (const crypto of [undefined, {}, { subtle: { digest: async () => { throw new Error(syntheticReference); } } },
    { subtle: { digest: async () => new ArrayBuffer(2) } }]) {
    const f = fixture();
    f.context.crypto = crypto;
    assert.deepEqual(await f.run(), { status: 'unavailable' });
  }
  const f = fixture();
  f.value.getBoundingClientRect = () => { throw new Error(syntheticReference); };
  assert.deepEqual(await f.run(), { status: 'unavailable' });
  const success = fixture();
  let temporary;
  success.context.crypto = { subtle: { digest: (algorithm, bytes) => {
    temporary = bytes;
    return webcrypto.subtle.digest(algorithm, bytes);
  } } };
  assert.equal((await success.run()).status, 'observed');
  assert.ok(temporary.every(byte => byte === 0));
});
