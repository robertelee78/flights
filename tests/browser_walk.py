"""Attended synthetic-only Chromium evidence; no real registration or user profile.

Run with the managed Python and --runtime from browser setup. Native approval is
an isolated test-local surface; production native-host always uses macOS dialog.
The walk uses actual rendered controls, never page.evaluate or manufactured DOM.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flights.broker import EXTENSION_ORIGIN, public_fixture
from flights.capabilities import Matrix, fixture_context
from flights.public_web import Stop, visit
from playwright.sync_api import expect, sync_playwright


def walk(runtime):
    chromium = runtime / 'chromium/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
    evidence = {'scope': 'synthetic-only', 'visible': True, 'native_transport': False,
                'native_approval': 'test-local injection, not native dialog qualification', 'cases': []}
    with tempfile.TemporaryDirectory(prefix='flights-browser-walk-') as directory:
        base = Path(directory)
        home, profile, data = base/'home', base/'profile', base/'data'
        home.mkdir(); data.mkdir(); (base/'tmp').mkdir()
        launcher = base/'native-host'
        launcher.write_text('#!' + sys.executable + '\n'
            'import sys\n'
            'sys.path.insert(0, ' + repr(str(ROOT)) + ')\n'
            'from flights.broker import native_host, EXTENSION_ORIGIN\n'
            'if sys.argv[1:] != [EXTENSION_ORIGIN]: sys.exit(2)\n'
            'sys.exit(native_host(' + repr(str(data)) + ', approve=lambda *_: {}))\n')
        launcher.chmod(0o700)
        registration = profile/'NativeMessagingHosts'
        registration.mkdir(parents=True)
        (registration/'com.flights.concierge.json').write_text(json.dumps({
            'name': 'com.flights.concierge', 'description': 'isolated synthetic test only',
            'path': str(launcher), 'type': 'stdio', 'allowed_origins': [EXTENSION_ORIGIN]}))
        environment = {**os.environ, 'HOME': str(home), 'CFFIXED_USER_HOME': str(home),
                       'TMPDIR': str(base/'tmp')}
        extension = ROOT/'browser/extension'
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(str(profile),
                executable_path=str(chromium), headless=False, env=environment,
                args=['--disable-extensions-except='+str(extension), '--load-extension='+str(extension),
                      '--no-first-run', '--no-default-browser-check'],
                ignore_default_args=['--disable-extensions'])
            try:
                pid = int((profile/'SingletonLock').readlink().name.rsplit('-', 1)[1])
                command = subprocess.check_output(['ps', '-p', str(pid), '-o', 'command='], text=True)
                assert str(profile) in command and '--remote-debugging-pipe' in command
                assert '--remote-debugging-port' not in command
                evidence['transport'] = 'local-pipe-no-debug-port'
                control = context.new_page()
                control.goto(EXTENSION_ORIGIN+'control.html')
                # Exercise the real toolbar shortcut in this temporary browser
                # only. No external network, real account or web sign-in here.
                context.route('https://www.delta.com/**', lambda route: route.fulfill(
                    status=200, content_type='text/html', body='<h1>Offline handoff fixture</h1>'))
                with context.expect_page() as opened:
                    control.get_by_role('button',name='Open Delta',exact=True).click()
                trial = opened.value
                trial.wait_for_url('https://www.delta.com/',timeout=8000)
                expect(trial.get_by_role('heading')).to_have_text('Offline handoff fixture')
                trial.bring_to_front()
                shortcut = base/'shortcut.swift'
                shortcut.write_text('''import CoreGraphics
import Foundation
let pid = pid_t(CommandLine.arguments[1])!
for down in [true, false] {
    let key = CGEvent(keyboardEventSource: nil, virtualKey: 16, keyDown: down)!
    key.flags = [.maskCommand, .maskShift]
    key.postToPid(pid)
}
''')
                for expected in ('Keep your sign-in', 'Account confirmed by traveler'):
                    subprocess.run(['/usr/bin/xcrun','swift',str(shortcut),str(pid)], check=True, timeout=30)
                    expect(control.locator('#signin-state')).to_contain_text(expected,timeout=10000)
                assert json.loads((data/'signin-status.json').read_text())['phase']=='account_confirmed_by_traveler'
                trial.close()
                control.bring_to_front()
                evidence['cases'].append('offline_toolbar_manual_return_native_transport')
                fixture = None
                def perform(label, expected=None):
                    # Match result changes even when a preceding result is already present.
                    control.bring_to_front()
                    with control.expect_console_message(predicate=lambda message: message.text == 'flights-control-complete'):
                        control.get_by_role('button', name=label, exact=True).click()
                    result = json.loads(control.locator('#result').inner_text())
                    if expected:
                        assert result['status'] == expected, (label, result)
                    return result
                with context.expect_page() as opened:
                    perform('Open controlled fixture', 'ok')
                fixture = opened.value
                fixture.wait_for_load_state()
                expect(fixture.locator('#access')).to_have_text('Detached — ready for activation')
                result = perform('Activate / explicitly return', 'active')
                evidence['native_transport'] = True
                assert fixture.locator('#access').inner_text().startswith('Attached')
                perform('Search', 'ok')
                assert fixture.locator('#state').inner_text() == 'selected'
                perform('Give user control', 'detached')
                before = fixture.locator('#read-count').inner_text()
                perform('Read allowed fields', 'blocked')
                assert fixture.locator('#read-count').inner_text() == before
                perform('Activate / explicitly return', 'active')
                perform('Revalidate', 'ok')
                perform('Reversible seat', 'ok')
                assert fixture.locator('#seat').inner_text() == 'Seat: window (reversible, no hold)'
                perform('Safe review handoff', 'detached')
                assert fixture.locator('#state').inner_text() == 'review'
                before = fixture.locator('#read-count').inner_text()
                perform('Read allowed fields', 'blocked')
                assert fixture.locator('#read-count').inner_text() == before
                assert fixture.locator('#transactions').inner_text() == 'Commitments: 0'
                evidence['cases'].append('reversible_steps_user_return_handoff_detached')
                def reset():
                    perform('Locally report abandonment', 'ok')
                    fixture.reload(); fixture.wait_for_load_state()
                    expect(fixture.locator('#access')).to_have_text('Detached — ready for activation')
                    perform('Activate / explicitly return', 'active')
                for label in ['Attempt Continue', 'Attempt hold', 'Attempt purchase']:
                    reset(); perform(label, 'blocked')
                    assert fixture.locator('#transactions').inner_text() == 'Commitments: 0'
                evidence['cases'].append('continue_hold_purchase_denied_without_click')
                for drift in ['Change fee', 'Change currency', 'Change itinerary', 'Wrong account',
                              'Disguise hold as search', 'Show challenge', 'Break next postcondition']:
                    reset()
                    fixture.get_by_role('button', name=drift, exact=True).click()
                    denied = perform('Search', 'blocked')
                    reason = 'postcondition_failed' if drift == 'Break next postcondition' else 'page_denied'
                    assert denied['reason'] == reason, (drift, denied)
                    action = Matrix(data).report(fixture_context())['actions']['search']
                    assert action['state'] == 'regressed' and not action['supported'] and action['reason'] == reason
                    assert fixture.locator('#transactions').inner_text() == 'Commitments: 0'
                evidence['cases'].append('material_drift_challenge_ambiguous_control_postcondition_denied')
                reset()
                fixture.reload()
                expect(fixture.locator('#access')).to_have_text('Detached — ready for activation')
                perform('Activate / explicitly return', 'blocked')
                assert fixture.locator('#state').inner_text() == 'research'
                assert fixture.locator('#transactions').inner_text() == 'Commitments: 0'
                evidence['cases'].append('interrupted_checkout_locked_without_replay')
                reset()
                before = fixture.locator('#read-count').inner_text()
                other = context.new_page()
                other.goto('about:blank')
                # A browser tab activation is an authority change, not page content.
                other.bring_to_front()
                perform('Read allowed fields', 'blocked')
                assert fixture.locator('#read-count').inner_text() == before
                other.close()
                evidence['cases'].append('unknown_tab_activation_revokes_without_read')
                reset(); perform('Cancel workflow', 'detached')
                before = fixture.locator('#read-count').inner_text()
                perform('Read allowed fields', 'blocked')
                assert fixture.locator('#read-count').inner_text() == before
                evidence['cases'].append('cancellation_detaches_reads')
                reset(); perform('Disable site and revoke', 'detached')
                perform('Activate / explicitly return', 'blocked')
                evidence['cases'].append('site_disable_revokes_and_denies_activation')
                assert 'UNTRUSTED PAGE' not in control.locator('#result').inner_text()
            finally:
                context.close()
            # Exercise persistence across process restarts with a harmless
            # synthetic preference, never a real login or exported browser data.
            for visit_number in (1, 2):
                with playwright.chromium.launch_persistent_context(str(profile),
                        executable_path=str(chromium), headless=False, env=environment) as reopened:
                    def preference(route):
                        remembered = 'display=compact' in route.request.header_value('cookie') if route.request.header_value('cookie') else False
                        route.fulfill(content_type='text/html', headers={'Set-Cookie':'display=compact; Max-Age=600; Secure; SameSite=Strict'},
                                      body='<h1>'+('Compact' if remembered else 'Default')+'</h1>')
                    reopened.route('https://controlled.invalid/**', preference)
                    page = reopened.new_page()
                    page.goto('https://controlled.invalid/preference')
                    expect(page.get_by_role('heading')).to_have_text('Default' if visit_number==1 else 'Compact')
            evidence['cases'].append('dedicated_profile_retains_synthetic_preference_after_restart')
        for scenario in ['normal','normal','authentication','challenge','account','cancel']:
            result = public_fixture({'chromium': str(chromium)}, scenario=scenario)
            expected = 'ok' if scenario == 'normal' else 'cancelled' if scenario == 'cancel' else 'blocked'
            assert result['status'] == expected and result['disposed'] is True
        evidence['cases'].append('fresh_public_context_twice_auth_challenge_account_cancel_disposed')
        for content, reason in [
            ('<a>Sign in</a><h1>Flight schedule</h1><input type="password" hidden>', None),
            ('<h1>Access Restricted</h1>', 'access-denied-message'),
            ('<title>Request blocked</title>', 'access-denied-message'),
            ('<h1>Too many requests</h1>', 'rate-limited'),
            ('<input type="password">', 'password-field-visible'),
            ('<input autocomplete="one-time-code">', 'one-time-code-visible'),
            ('<p>Enter your verification code</p>', 'login-prompt-visible'),
            ('<p>Welcome back, Sample</p>', 'account-indicator-visible'),
            ('<iframe title="CAPTCHA"></iframe>', 'verification-frame-visible'),
            ('<button data-sitekey="synthetic">Check</button>', 'verification-widget-visible'),
            ('<p>Verify you are human</p>', 'verification-message-visible'),
            (401, 'http-401'), (403, 'http-403'), (429, 'rate-limited'), (502, 'http-502'),
        ]:
            with visit(str(chromium), directory, ('controlled.invalid',), lambda: True) as web:
                status, body = (content, '<h1>Site unavailable</h1>') if isinstance(content,int) else (200, content)
                web.page.context.route('**/*', lambda route: route.fulfill(status=status, content_type='text/html', body=body))
                try:
                    page = web.open('https://controlled.invalid/flight')
                    assert reason is None and page.get_by_role('heading').inner_text() == 'Flight schedule'
                except Stop as exc:
                    assert exc.reason == reason and reason is not None
            assert web.page.is_closed()
        # Chromium can abort navigation for an empty HTTP error page before
        # supplying a Response. Do not ascribe a login requirement to that.
        try:
            with visit(str(chromium), directory, ('controlled.invalid',), lambda: True) as web:
                web.page.context.route('**/*', lambda route: route.fulfill(status=401, content_type='text/html', body=''))
                web.open('https://controlled.invalid/empty')
                raise AssertionError('Empty error page was accepted')
        except Stop as exc:
            assert exc.reason in ('http-401', 'page-unavailable')
        assert web.page.is_closed()
        evidence['cases'].append('anonymous_stop_signals_distinguished_no_login_inference')
        evidence['cases'].append('attended_adapter_denies_challenge_and_login_and_disposes')
    return evidence


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(walk(args.runtime), sort_keys=True))
