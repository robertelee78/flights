"""Short-lived, visible, anonymous browser. Only installed adapters receive a Web."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit

from flights import browser_setup, private

MAX_ACTIONS = 80
MAX_SECONDS = 180


class Stop(Exception):
    """Payload-free exit. Never send browser exception strings to the caller."""

    def __init__(self, reason):
        self.reason = reason if re.fullmatch('[a-z][a-z0-9_-]{0,79}', reason) else 'unrecognized-state'
        super().__init__(self.reason)


_CHALLENGE = re.compile(r'^(?:access denied|access restricted|request blocked|security check|just a moment[.…]*|'
                        r'verify (?:that )?you (?:are|[’\']re) (?:a )?human|are you a robot\??|'
                        r'unusual traffic|please complete the security check|too many requests)\b', re.I)
_AUTH = re.compile(r'^(?:log ?out|sign out|welcome back, .+|my profile|enter (?:a |your )?(?:password|verification code))$', re.I)
_COOKIE = re.compile(r'^(?:accept|allow)(?: all)?(?: cookies)?$', re.I)
_GATE_CONTROLS = (
    ('input[type=password]:visible', 'password-field-visible'),
    ('input[autocomplete=one-time-code]:visible', 'one-time-code-visible'),
    ('iframe[title*="challenge" i]:visible, iframe[title*="captcha" i]:visible', 'verification-frame-visible'),
    ('[data-sitekey]:visible', 'verification-widget-visible'),
)
_GATE_SELECTOR = ', '.join(selector for selector, _ in _GATE_CONTROLS)
_DENIAL = re.compile(r'^(?:access denied|access restricted|request blocked)\b', re.I)
_LIMIT = re.compile(r'^too many requests\b', re.I)
_PROMPT = re.compile(r'^(?:enter (?:a |your )?(?:password|verification code))$', re.I)


def allowed(url, hosts):
    try:
        parsed = urlsplit(url)
        return parsed.scheme == 'https' and parsed.netloc in hosts and not re.search(
            r'/(?:login|log-in|sign-in|signin|account|authentication|checkout|payment|captcha|challenge)(?:/|$)',
            parsed.path, re.I)
    except ValueError:
        return False


class Web:
    def __init__(self, page, hosts, active, *, confirm=None):
        self.page = page
        self.hosts = hosts
        self.active = active
        # Resolve the operator dialog at call time so a supervised run can
        # supply its own confirmation surface.
        self.confirm = confirm if confirm is not None else private.dialog
        self.actions = 0
        self.action_limit = MAX_ACTIONS
        self.end = time.monotonic() + MAX_SECONDS
        self.stopped = None
        self.cookie_prompts = set()
        page.context.on('page', lambda _: self._stop('unexpected-window'))
        page.on('download', lambda _: self._stop('unexpected-download'))
        page.on('dialog', self._dialog)
        page.on('framenavigated', self._navigated)

    def _stop(self, reason):
        self.stopped = self.stopped or reason

    def _dialog(self, dialog):
        self._stop('unexpected-dialog')
        dialog.dismiss()

    def _navigated(self, frame):
        if frame == self.page.main_frame and not allowed(frame.url, self.hosts):
            self._stop('navigation-denied')

    def _guard(self):
        if self.stopped:
            raise Stop(self.stopped)
        if self.page.is_closed() or not self.active():
            raise Stop('cancelled')
        remaining = self.end - time.monotonic()
        if remaining <= 0:
            raise Stop('time-budget')
        self.page.set_default_timeout(max(1, min(12000, int(remaining * 1000))))

    def _charge(self):
        self._guard()
        if self.actions >= self.action_limit:
            raise Stop('action-budget')
        self.actions += 1

    def open(self, url):
        self._charge()
        if not allowed(url, self.hosts):
            raise Stop('navigation-denied')
        response = self.page.goto(url, wait_until='domcontentloaded')
        if not response:
            raise Stop('navigation-response-missing')
        if response.status >= 400:
            raise Stop('rate-limited' if response.status == 429 else f'http-{response.status}')
        return self.check()

    def check(self):
        self._guard()
        page = self.page
        if not allowed(page.url, self.hosts) or len(page.context.pages) != 1:
            raise Stop('navigation-denied')
        # Emit the signal, not an inferred cause. Never copy prompt text,
        # account identifiers, page URLs or form values into diagnostics.
        if page.locator(_GATE_SELECTOR).count():
            for selector, reason in _GATE_CONTROLS:
                if page.locator(selector).count():
                    raise Stop(reason)
            raise Stop('verification-control-changed')
        title = page.title().strip()
        if _CHALLENGE.search(title) or page.get_by_text(_CHALLENGE).filter(visible=True).count():
            for pattern, reason in ((_DENIAL, 'access-denied-message'), (_LIMIT, 'rate-limited')):
                if pattern.search(title) or page.get_by_text(pattern).filter(visible=True).count():
                    raise Stop(reason)
            raise Stop('verification-message-visible')
        if page.get_by_text(_AUTH).filter(visible=True).count():
            if page.get_by_text(_PROMPT).filter(visible=True).count():
                raise Stop('login-prompt-visible')
            raise Stop('account-indicator-visible')
        self._guard()
        return page

    def act(self, locator, action='click', value=None):
        page = self.check()
        if locator.page != page or locator.count() != 1 or not locator.is_visible():
            raise Stop('ambiguous-control')
        self._charge()
        if action == 'click' and value is None:
            locator.click()
        elif action in ('fill', 'press', 'select_option') and isinstance(value, str):
            getattr(locator, action)(value)
        else:
            raise Stop('unknown-action')
        return self.check()

    def consent(self, locator, *, privacy_notice=False):
        """The operator, not a request field, makes this one cookie decision."""
        self.check()
        if locator.count() != 1 or not locator.is_visible():
            raise Stop('cookie-choice-required')
        label = locator.inner_text().strip()
        origin = urlsplit(self.page.url).netloc
        if privacy_notice:
            if origin != 'www.condor.com' or label != 'OK':
                raise Stop('privacy-choice-required')
            detail = 'Privacy Information: OK (cookie and data choices)\nReview the site notice and privacy switch first.'
        elif _COOKIE.fullmatch(label):
            detail = f'Button: {label}'
        else:
            raise Stop('cookie-choice-required')
        if not self.page.get_by_text(re.compile(r'\bcookies\b', re.I)).filter(visible=True).count():
            raise Stop('cookie-choice-required')
        # The booking results can show a second, differently labelled notice.
        # A fresh gesture applies only to that page, never to a repeated loop.
        scope = (origin, urlsplit(self.page.url).path)
        if scope in self.cookie_prompts or len(self.cookie_prompts) >= (2 if privacy_notice else 1):
            raise Stop('cookie-choice-required')
        self.cookie_prompts.add(scope)
        if self.confirm('Accept cookies for this search?',
                        f'{origin}\n{detail}\nOptional tracking may be included.\n'
                        'Cancel to stop. This is not a booking agreement.') is None:
            raise Stop('cookie-choice-declined')
        self.check()
        current = urlsplit(self.page.url)
        if (current.netloc, current.path) != scope or locator.inner_text().strip() != label:
            raise Stop('cookie-choice-changed')
        return self.act(locator)


@contextmanager
def visit(chromium, directory, hosts, active):
    from playwright.sync_api import Error, TimeoutError, sync_playwright
    try:
        with tempfile.TemporaryDirectory(dir=directory) as folder, sync_playwright() as playwright:
            (Path(folder) / 'tmp').mkdir()
            browser = playwright.chromium.launch(executable_path=chromium, headless=False,
                env=browser_setup.launch_environment({'home': folder}), args=['--disable-extensions'])
            try:
                with browser.new_context(accept_downloads=False, service_workers='block',
                                         locale='en-US') as context:
                    yield Web(context.new_page(), hosts, active)
            finally:
                browser.close()
    except TimeoutError:
        raise Stop('timeout') from None
    except Error:
        raise Stop('page-unavailable') from None
