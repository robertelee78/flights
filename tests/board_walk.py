"""Offline smoke of the actual board with synthetic rows only. Use the pinned interpreter."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flights import board, board_view, ranking, snapshots
from flights.storage import Storage
from test_ranking import research
from test_storage import IsolatedProtection
from playwright.sync_api import expect


def walk(runtime, preview=None):
    executable = runtime/'chromium/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
    now = int(time.time())
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp).resolve()
        (home/'tmp').mkdir()
        with Storage(root=home/'state', protection=IsolatedProtection()) as store:
            rows, coverage, order = ranking.build(research(now), now)
            rows[-1]['reasons'].append('</summary><img src="https://example.invalid/" onerror="alert(1)">')
            rows[-1]['dates'] = ['2033-05-20']
            snapshot = snapshots.save(store, 'sample', 1, 'request', rows, coverage, order, now)
            chat = snapshots.view(snapshot, {'snapshot_id':snapshot['id']})
        winner = chat['rows'][0]
        ids = [r['id'] for r in chat['rows']]
        document = board_view.render(snapshot)
        with board.window(str(executable), home, document) as page:
            page.set_default_timeout(4500)
            def visible():
                return [r.get_attribute('data-offer-id') for r in page.locator('.offer:visible').all()]
            assert sorted(visible()) == sorted(ids)
            assert not page.locator('img, iframe, form, a[href]').count()
            row = page.locator(f'.offer[data-offer-id="{winner["id"]}"]')
            expect(row.locator('.offer-id')).to_contain_text(winner['id'])
            money = row.locator('.offer-total').inner_text()
            assert str(winner['total_minor']//100) in money.replace(',', ''), money
            row.locator('summary').first.click()
            expect(row.locator('.seat-diagram')).to_have_count(2)
            for seat in ('1A','1D','1G','1K','2D','2G','3D','3G'):
                assert seat in row.inner_text()
            if preview:
                page.screenshot(path=str(preview), full_page=True)
            choices = page.locator('#sort-by option').all()
            for choice in choices:
                page.locator('#sort-by').select_option(value=choice.get_attribute('value'))
                assert sorted(visible()) == sorted(ids)
                assert row.locator('.offer-total').inner_text() == money
            page.locator('#filter-date').select_option('2033-05-20')
            assert visible() == [ids[-1]]
            expect(page.locator('#hidden-count')).to_have_text('2')
            page.locator('#reset-filters').click()
            page.locator('#filter-status').select_option('lead')
            assert len(visible()) == 1 and winner['id'] not in visible()
            page.locator('#reset-filters').click()
            page.locator('#filter-price').fill('1')
            assert winner['id'] not in visible()
            page.locator('#filter-price').fill('')
            assert len(visible()) == len(ids)
            print('Matched chat rows, totals, seat details, sort and price filter:',len(ids),flush=True)
            page.clock.install(time=now)
            page.set_content(document)
            page.clock.fast_forward(901000)
            expect(row.locator('.offer-status')).to_contain_text('As observed only')
            expect(page.locator('#snapshot-status')).to_contain_text('Snapshot expired')
            page.clock.fast_forward(86400000)
            expect(row.locator('.offer-status')).to_have_text('Expired')
            print('Current → as observed → expired clocks passed.',flush=True)
        with tempfile.TemporaryDirectory(dir=home) as data:
            session = board.BoardSession()
            try:
                session._show({'data':data,'python':sys.executable,'chromium':str(executable)},document)
                assert session.process.poll() is None
            finally:
                session.close()
            assert not list(Path(data).iterdir())
        print('Isolated worker display and session cleanup passed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--preview',type=Path)
    options = parser.parse_args()
    walk(options.runtime, options.preview)
