/* User-level site opt-in only. This popup never reads a Safari tab or account. */
function mountPopup(document, permissions) {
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
    });
  }
  async function run(event, site, action) {
    if (!event.isTrusted || busy) return;
    busy = true;
    for (const row of controls) { row.enable.disabled = true; row.revoke.disabled = true; }
    try {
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
    controls.push({ site, label, enable, revoke });
    section.append(title, origin, label, enable, revoke);
    sites.append(section);
  }
  permissions.subscribe(() => { void refresh(); });
  return refresh();
}
if (typeof module !== 'undefined') module.exports = { mountPopup };
if (typeof document !== 'undefined') void mountPopup(document, globalThis.flightPermissions);
