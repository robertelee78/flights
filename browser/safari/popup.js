function mountPopup(document, permissions, accounts) {
  const status = document.getElementById('status');
  const sites = document.getElementById('sites');
  const controls = [];
  let busy = false;
  let rendering = 0;
  async function refresh() {
    const version = ++rendering;
    const values = await Promise.all(controls.map(async row => {
      try { return await permissions.current(row.site); } catch { return null; }
    }));
    if (version !== rendering) return;
    controls.forEach((row, index) => {
      row.label.textContent = values[index] ? 'Site opt-in enabled' : 'Not enrolled';
      row.enable.disabled = busy || Boolean(values[index]);
      // Revoke remains available even when a native check fails or Safari has only a site grant.
      row.revoke.disabled = busy;
      row.remember.hidden = !values[index];
      row.remember.disabled = busy || !values[index];
    });
  }
  async function run(event, site, action) {
    if (!event.isTrusted || busy) return;
    busy = true;
    for (const row of controls) { row.enable.disabled = true; row.revoke.disabled = true; row.remember.disabled = true; }
    try {
      if (action === 'remember') {
        const result = await accounts.remember(site);
        status.textContent = ({
          bound: 'Account remembered on this Mac.',
          matched: 'This is the remembered account.',
          mismatch: 'Different account. Nothing was replaced.',
          'auth-required': 'Finish signing in privately in Safari first.',
          pending: 'Wait for the account page to finish loading, then try again.',
          'off-origin': 'Open the matching airline account overview page in this tab.',
          ambiguous: 'More than one account reference is visible. Nothing saved.',
        })[result] || 'Could not verify a visible membership reference. Nothing saved.';
        return;
      }
      // enroll invokes Safari's permission prompt before any await, preserving the user gesture.
      const result = await permissions[action](site);
      status.textContent = result === 'enrolled'
        ? 'Site opt-in enabled. No account has been verified and no search has run.'
        : result === 'revoked'
          ? 'Site opt-in revoked. This does not sign you out of the airline.'
          : action === 'enroll'
            ? 'Opt-in was not completed. Safari permission and the local Flights app must both agree.'
            : 'Flights access is blocked. Revocation could not be confirmed; reopen the local Flights app and retry.';
    } catch {
      status.textContent = 'Site opt-in is unavailable. No account access or search is authorized.';
    } finally {
      busy = false;
      await refresh();
    }
  }
  for (const [site, name] of permissions.sites) {
    const section = document.createElement('section'); section.className = 'site';
    const title = document.createElement('h2'); title.textContent = name;
    const origin = document.createElement('p'); origin.className = 'origin'; origin.textContent = site;
    const label = document.createElement('p'); label.textContent = 'Checking site opt-in…'; label.setAttribute('role', 'status');
    const enable = document.createElement('button'); enable.type = 'button'; enable.textContent = `Enable ${name}`; enable.disabled = true;
    const revoke = document.createElement('button'); revoke.type = 'button'; revoke.textContent = `Revoke ${name}`; revoke.disabled = true;
    enable.addEventListener('click', event => run(event, site, 'enroll'));
    revoke.addEventListener('click', event => run(event, site, 'revoke'));
    const remember = document.createElement('button');
    remember.type = 'button'; remember.textContent = 'Remember account'; remember.hidden = true;
    remember.addEventListener('click', event => run(event, site, 'remember'));
    controls.push({ site, label, enable, revoke, remember });
    section.append(title, origin, label, enable, revoke, remember);
    sites.append(section);
  }
  permissions.subscribe(() => { void refresh(); });
  return refresh();
}
if (typeof module !== 'undefined') module.exports = { mountPopup };
if (typeof document !== 'undefined') void mountPopup(document, globalThis.flightPermissions, globalThis.flightAccounts);
