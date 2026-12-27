"""Session-owned, offline comparison window, with no action channel from the page."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import threading
import time

from flights import browser_setup, manager, private, snapshots
from flights.public_search import _enrolled
from flights.public_web import Stop
from flights.storage import Storage


@contextmanager
def window(chromium, home, document):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chromium, headless=False,
            env=browser_setup.launch_environment({'home': home}), args=['--disable-extensions'])
        try:
            with browser.new_context(offline=True, accept_downloads=False, service_workers='block') as context:
                page = context.new_page()
                context.on('page', lambda extra: extra.close())
                page.set_content(document, wait_until='load')
                page.get_by_role('heading', level=1).first.wait_for(timeout=5000)
                yield page
        finally:
            browser.close()


def worker():
    chromium, document = json.loads(sys.stdin.buffer.readline())
    with window(chromium, Path.home(), document) as page:
        print('displayed', flush=True)
        # The browser has no callbacks into the broker. Closing the host pipe
        # disposes the window even when the launcher exits unexpectedly.
        closed = threading.Event()
        def wait_for_parent():
            os.read(0, 1)
            closed.set()
        threading.Thread(target=wait_for_parent, daemon=True).start()
        from playwright.sync_api import Error
        try:
            while not closed.is_set() and not page.is_closed():
                page.wait_for_timeout(250)
        except Error:
            if not page.is_closed():
                raise


class BoardSession:
    def __init__(self):
        self.process = None
        self.directory = None

    def close(self):
        if self.process:
            child, self.process = self.process, None
            child.stdin.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            child.stdout.close()
        if self.directory:
            self.directory.cleanup()
            self.directory = None

    def _show(self, paths, document):
        self.close()
        self.directory = tempfile.TemporaryDirectory(dir=paths['data'], prefix='comparison-')
        home = Path(self.directory.name)
        (home / 'tmp').mkdir(mode=0o700)
        env = browser_setup.launch_environment({'home':home})
        command = [paths['python'], '-IB', '-c',
                   'import sys;sys.path.insert(0,sys.argv[1]);from flights.board import worker;worker()',
                   str(manager.ROOT)]
        try:
            self.process = subprocess.Popen(command, cwd=home, env=env, stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.process.stdin.write(json.dumps([paths['chromium'], document]).encode() + b'\n')
            self.process.stdin.flush()
            with selectors.DefaultSelector() as poller:
                poller.register(self.process.stdout, selectors.EVENT_READ)
                if not poller.select(20) or self.process.stdout.readline(64) != b'displayed\n':
                    raise Stop('board-display-failed')
        except (OSError, Stop):
            self.close()
            raise

    def open(self, request, current):
        from flights.board_view import render
        payload = request['payload']
        if payload.keys() != {'snapshot_id'}:
            raise Stop('board-snapshot-required')
        with manager.mutation_lock():
            if not current():
                raise Stop('qualified-session-required')
            paths = _enrolled()
            def load():
                try:
                    with Storage() as store:
                        return snapshots.load(store, request['run_id'], request['revision'],
                                              payload['snapshot_id'], int(time.time()))
                except snapshots.SnapshotError:
                    raise Stop('refresh-comparison') from None
            snapshot = load()
            message = (f"Comparison: {snapshot['id']}\nRevision: {snapshot['revision']} · {len(snapshot['rows'])} rows\n"
                       'Visible on this screen. Offline and read-only.\nThis will replace the previous comparison window.')
            if private.dialog('Show the private comparison?', message) is None:
                raise Stop('board-cancelled')
            if not current():
                raise Stop('qualified-session-required')
            snapshot = load()
            self._show(paths, render(snapshot))
            return dict(state='observed', snapshot_id=snapshot['id'], revision=snapshot['revision'],
                        total=len(snapshot['rows']), expires_at=snapshot['expires_at'], authority='read-only')
