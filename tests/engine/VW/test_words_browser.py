"""Rendered-text guard: actual API/SQL, scripted model, live SSE then reopened UI."""
import asyncio
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from railway_engine.api.stream.http import create_app
from tests.engine.RL.support import exercise
from tests.engine.ST.test_recovery import db, setup

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-fix-words'
SHOTS = Path.home() / 't9/<user>/data/RAILWAY/ui-ux-v2/words'
# Shape checking belongs only in this test, never in query understanding or rendering.
CODE = re.compile(r'\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b|'
                  r'\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b|\b(?:EUR|PKM|TKM|KM|NR|PC)\b|'
                  r'\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b|'
                  r'\bv\d+(?:\.\d+)*\b|https?://\S+')


@pytest.mark.parametrize('code', ['rail_pa_total', 'rail.passenger_km', 'MIO_PKM', 'THS_T', 'EUR',
    'not_observed', '00000000-0000-4000-8000-000000000001', 'v0', 'https://example.org/table'])
def test_visible_code_shape_guard_detects_codes(code):
    assert CODE.search(code)


def test_start_live_reopened_report_and_expanded_chat_have_no_visible_codes(db, monkeypatch):
    assert (Path.home() / 't9/README.md').is_file(), 'T9 must be mounted'
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'), 'web/src/shell/__tests__/sidebar-harness.tsx',
        '--bundle', '--format=iife', '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'words.js')], cwd=ROOT, check=True, capture_output=True)
    store, boot, admission = setup(db)
    monkeypatch.setenv('RAIL_EVIDENCE_DATABASE_URL', db.info.dsn)
    monkeypatch.setenv('RAIL_WORKSPACE_DATABASE_URL', db.info.dsn)
    client = TestClient(create_app(store, origin='https://words.test'))
    # Use the same stylesheet inventory as the actual application.
    css_paths = re.findall(r"import '([^']+\.css)'", (ROOT / 'web/app/layout.tsx').read_text())
    css = '\n'.join((ROOT / 'web/app' / path).read_text() for path in css_paths)
    html = '<!doctype html><html><head><meta charset="utf-8"><style>' + css + '</style></head><body><div id="root"></div><script src="/words.js"></script></body></html>'
    pending, errors, scans = [], [], {}
    finished = False

    def api(route):
        request = route.request
        url = urlsplit(request.url)
        response = client.request(request.method, url.path + ('?' + url.query if url.query else ''),
            content=request.post_data, headers={k: v for k, v in request.headers.items() if k in ('origin', 'content-type')})
        route.fulfill(status=response.status_code, body=response.content,
            content_type=response.headers.get('content-type', 'application/json'))

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if url.path.endswith('/events') and not finished:
            pending.append(route)  # Hold the real SSE request while the fresh screen is inspected.
        elif url.path.startswith('/api/'):
            api(route)
        elif url.path == '/words.js':
            route.fulfill(path=str(SCRATCH / 'words.js'), content_type='application/javascript')
        elif url.path in ('/mark.svg', '/lockup.svg'):
            route.fulfill(path=str(ROOT / 'web/public' / url.path.lstrip('/')), content_type='image/svg+xml')
        elif request.resource_type == 'font' and (ROOT / 'web/public' / url.path.lstrip('/')).is_file():
            route.fulfill(path=str(ROOT / 'web/public' / url.path.lstrip('/')))
        elif request.resource_type == 'document':
            route.fulfill(body=html, content_type='text/html')
        else:
            route.abort()

    with sync_playwright() as p:
        installed = sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
        executable = os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else p.chromium.executable_path)
        browser = p.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={'width': 1280, 'height': 800}, reduced_motion='reduce')
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
        page.route('**/*', handle)

        def scan(name):
            # innerText ignores collapsed details and hidden tooltips, unlike textContent.
            page.mouse.move(0, 0)
            text = page.locator('body').inner_text()
            scans[name] = text
            assert CODE.findall(text) == [], f'{name}: {CODE.findall(text)}\n{text}'

        def screenshots(name):
            for theme in ('light', 'dark'):
                page.get_by_role('button', name='Settings', exact=True).click()
                page.get_by_role('radio', name=f'{theme.capitalize()} theme', exact=True).check()
                page.keyboard.press('Escape')
                expect(page.locator('html')).to_have_attribute('data-theme', theme)
                page.screenshot(path=str(SHOTS / f'{name}-{theme}-1280x800.png'), animations='disabled')

        page.goto('https://words.test/')
        expect(page.locator('.start-page')).to_be_visible()
        expect(page.locator('.example-questions button').first).to_be_visible()
        scan('start')
        screenshots('start')
        page.locator(f'.sidebar a[href="/r/{boot["report_id"]}"]').click()
        expect(page.locator('.report-header')).to_be_visible()
        scan('fresh')
        expect(page.locator('.history-version')).to_contain_text('No changes yet')
        expect(page.locator('.save-state')).to_have_text('Updating report…')
        screenshots('fresh')

        # Playwright's synchronous facade already owns this thread's event loop.
        with ThreadPoolExecutor(max_workers=1) as worker:
            events = worker.submit(lambda: asyncio.run(exercise(db, admission['context'], request=admission['request']))).result()
        assert events[-1]['data']['status'] == 'completed'
        for event in events[:-1]:
            store.append(admission['context'], event)
        store.finish(admission['context'], events[-1])
        finished = True
        assert pending, 'The report must follow its live SSE stream'
        for route in pending:
            api(route)
        expect(page.locator('.tile')).to_have_count(3)
        expect(page.locator('.vw-chart[data-ready="true"]')).to_have_count(2)
        expect(page.locator('.save-state')).to_have_text('Saved')
        scan('live')
        screenshots('live')
        board_left = page.locator('.workspace-main').bounding_box()['x']
        trigger = page.locator('.work-trigger').first
        if trigger.get_attribute('aria-expanded') != 'true':
            trigger.click()
        expect(page.locator('.work-body').first).to_be_visible()
        page.get_by_text('Checked values (12)', exact=True).click()
        expect(page.locator('.checked-values tbody tr')).to_have_count(12)
        expect(page.locator('.checked-values')).not_to_contain_text('undefined')
        expect(page.locator('.checked-values')).not_to_contain_text('Value unavailable')
        expect(page.locator('.checked-values .value-chip')).to_have_count(12)
        expect(page.locator('.checked-values .value-chip').first).to_contain_text('million passenger-km')
        assert page.locator('.workspace-main').bounding_box()['x'] == board_left, 'Work details must scroll inside chat without shifting the board'
        expect(page.locator('.work .source-chip').first).to_contain_text('Passengers transported')
        scan('chat')
        screenshots('chat')
        page.reload()
        expect(page.locator('.vw-chart[data-ready="true"]')).to_have_count(2)
        expect(page.locator('.history-version')).to_contain_text('Version 3')
        scan('reopened')
        page.get_by_role('button', name='Report versions: Version 3', exact=True).click()
        scan('history')
        screenshots('reopened')
        assert errors == [], errors
        (SHOTS / 'words-browser.json').write_text(json.dumps({'screens': list(scans), 'console_errors': errors,
            'live_sse': True, 'database': 'isolated migrated test database', 'model': 'scripted'}, indent=2) + '\n')
        print(json.dumps({'screens': list(scans), 'console_errors': errors, 'screenshots': str(SHOTS)}))
        browser.close()
