"""P1-web headless flow: real report API and migrated SQL, scripted model only."""
import asyncio
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from railway_engine.api.evidence.reports import ReportService
from railway_engine.api.stream.http import create_app
from tests.engine.ST.test_recovery import db, setup
from tests.engine.RL.support import exercise

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-sidebar'
SHOTS = Path.home() / 'railway-data/ui-ux-v2/sidebar'


def test_sidebar_report_lifecycle_resize_and_mobile(db, monkeypatch):
    assert (Path.home() / 'railway-data/README.md').is_file(), 'T9 must be mounted'
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'), 'web/src/shell/__tests__/sidebar-harness.tsx',
        '--bundle', '--format=iife', '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'sidebar.js')], cwd=ROOT, check=True, capture_output=True)
    store, boot, admission = setup(db)
    events = asyncio.run(exercise(db, admission['context'], request=admission['request']))
    assert events[-1]['data']['status'] == 'completed'
    for event in events[:-1]:
        store.append(admission['context'], event)
    store.finish(admission['context'], events[-1])
    service = ReportService(store)
    rid = boot['report_id']
    head = store.snapshot(rid)['report_version']
    service.rename(rid, dict(expected_head=head, client_request_id=str(uuid4()), title='Rail passengers: Austria and Hungary'))
    for title in ['Rail investment', 'Freight trends', 'Network coverage']:
        store.bootstrap(dict(client_request_id=str(uuid4()), title=title))
    monkeypatch.setenv('RAIL_EVIDENCE_DATABASE_URL', db.info.dsn)
    monkeypatch.setenv('RAIL_WORKSPACE_DATABASE_URL', db.info.dsn)
    client = TestClient(create_app(store, origin='https://sidebar.test'))
    css = '\n'.join((ROOT / path).read_text() for path in (
        'web/src/design/tokens.css', 'web/src/design/theme.css', 'web/src/design/components.css',
        'web/src/design/shell.css', 'web/src/design/board.css', 'web/src/widgets/widgets.css',
        'web/src/board/tile.css', 'web/src/design/brand.css', 'web/src/design/working-line.css',
        'web/src/shell/sidebar.css', 'web/src/shell/report-header.css'))
    html = '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>' + css + '</style></head><body><div id="root"></div><script src="/sidebar.js"></script></body></html>'
    requests = []
    errors = []
    public = ROOT / 'web/public'
    with sync_playwright() as p:
        installed = sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
        executable = os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else p.chromium.executable_path)
        browser = p.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={'width': 1280, 'height': 800}, reduced_motion='reduce')
        dialogs = []
        def confirm_trash(dialog):
            dialogs.append(dialog.message)
            dialog.accept()
        page.on('dialog', confirm_trash)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)

        def route_request(route):
            request = route.request
            url = urlsplit(request.url)
            if url.path.startswith('/api/'):
                requests.append((request.method, url.path, request.post_data_json if request.post_data else None))
                response = client.request(request.method, url.path + ('?' + url.query if url.query else ''),
                    content=request.post_data, headers={k: v for k, v in request.headers.items() if k in ('origin', 'content-type')})
                route.fulfill(status=response.status_code, body=response.content, content_type=response.headers.get('content-type', 'application/json'))
            elif url.path == '/sidebar.js':
                route.fulfill(path=str(SCRATCH / 'sidebar.js'), content_type='application/javascript')
            elif (public / url.path.lstrip('/')).is_file():
                route.fulfill(path=str(public / url.path.lstrip('/')))
            elif request.resource_type == 'document':
                route.fulfill(body=html, content_type='text/html')
            else:
                route.abort()

        page.route('**/*', route_request)
        page.goto(f'https://sidebar.test/r/{rid}')
        expect(page.locator('.sidebar a[aria-current="page"]')).to_have_text('Rail passengers: Austria and Hungary')
        expect(page.locator('.vw-chart[data-ready="true"]')).to_have_count(2)
        assert page.locator('.sidebar-brand img,.report-header img,.start-brand img').count() == 1
        split = page.get_by_role('separator', name='Resize sidebar', exact=True)
        expect(split).to_have_attribute('aria-valuenow', '264')
        page.get_by_role('button', name='Collapse sidebar', exact=True).click()
        expect(page.locator('.sidebar')).to_have_css('width', '56px')
        page.reload()
        expect(page.locator('.sidebar')).to_have_css('width', '56px')
        page.get_by_role('button', name='Expand sidebar', exact=True).click()
        expect(page.locator('.sidebar')).to_have_css('width', '264px')
        box = split.bounding_box()
        page.mouse.move(box['x'] + box['width'] / 2, 300)
        page.mouse.down()
        page.mouse.move(312, 300, steps=8)
        page.mouse.up()
        expect(split).to_have_attribute('aria-valuenow', '312')
        page.reload()
        expect(split).to_have_attribute('aria-valuenow', '312')
        chat = page.get_by_role('separator', name='Resize conversation panel')
        chat.press('ArrowLeft')
        remembered = chat.get_attribute('aria-valuenow')
        page.get_by_role('button', name='Close conversation', exact=True).first.click()
        expect(page.locator('.dock-slot')).to_be_hidden()
        page.get_by_role('button', name='Conversation', exact=True).click()
        expect(chat).to_have_attribute('aria-valuenow', remembered)
        page.get_by_role('button', name='Actions for Rail passengers: Austria and Hungary', exact=True).click()
        page.get_by_role('menuitem', name='Rename', exact=True).click()
        page.get_by_role('textbox', name='Rename report').fill('Passenger comparison')
        page.get_by_role('textbox', name='Rename report').press('Enter')
        expect(page.locator('.report-header h1')).to_have_text('Passenger comparison')
        assert service.list_reports()['items'][0]['title'] == 'Passenger comparison'
        page.locator('.report-header h1 button').click()
        page.get_by_role('textbox', name='Rename report').fill('Passenger comparison report')
        page.get_by_role('textbox', name='Rename report').press('Enter')
        expect(page.locator('.sidebar a[aria-current="page"]')).to_have_text('Passenger comparison report')
        page.get_by_role('button', name='Actions for Passenger comparison report', exact=True).click()
        page.get_by_role('menuitem', name='Move to trash', exact=True).click()
        expect(page.locator('.start-page')).to_be_visible()
        expect(page.locator('.shell-toast')).to_contain_text('Moved to trash')
        page.get_by_role('button', name='Undo', exact=True).click()
        expect(page.locator('.sidebar a').filter(has_text='Passenger comparison report')).to_have_count(1)
        assert next(i for i in service.list_reports()['items'] if i['report_id'] == rid)['status'] == 'active'
        page.locator(f'.sidebar a[href="/r/{rid}"]').click()
        expect(page.locator('.report-header h1')).to_have_text('Passenger comparison report')
        page.get_by_role('button', name='New report', exact=True).click()
        expect(page.locator('.start-page')).to_be_visible()
        assert urlsplit(page.url).path == '/'
        page.locator(f'.sidebar a[href="/r/{rid}"]').click()
        expect(page.locator('.vw-chart[data-ready="true"]')).to_have_count(2)
        page.get_by_role('button', name='Actions for Network coverage', exact=True).click()
        page.get_by_role('menuitem', name='Move to trash', exact=True).click()
        page.get_by_role('button', name='Dismiss notification', exact=True).click()
        page.get_by_role('button', name='Trash', exact=True).click()
        page.get_by_role('button', name='Restore Network coverage', exact=True).click()
        expect(page.locator('.sidebar-scroll')).to_contain_text('Trash is empty.')
        page.get_by_role('button', name='All reports', exact=True).click()
        expect(page.locator('.sidebar-scroll')).to_contain_text('Network coverage')
        split.dblclick()
        expect(split).to_have_attribute('aria-valuenow', '264')
        for theme in ('light', 'dark'):
            page.get_by_role('button', name='Settings', exact=True).click()
            page.get_by_role('radio', name=f'{theme.title()} theme').check()
            page.keyboard.press('Escape')
            expect(page.locator('html')).to_have_attribute('data-theme', theme)
            page.screenshot(path=str(SHOTS / f'sidebar-{theme}-1280x800.png'))
        page.set_viewport_size({'width': 390, 'height': 844})
        expect(page.locator('.sidebar')).to_be_hidden()
        expect(page.locator('.dock-slot')).to_be_hidden()
        menu_box = page.get_by_role('button', name='Open reports', exact=True).bounding_box()
        title_box = page.locator('.report-header h1').bounding_box()
        assert title_box['x'] >= menu_box['x'] + menu_box['width'] + 4, 'Mobile report title must clear the navigation button'
        for theme in ('light', 'dark'):
            page.get_by_role('button', name='Open reports', exact=True).click()
            expect(page.locator('.sidebar')).to_be_visible()
            page.get_by_role('button', name='Settings', exact=True).click()
            page.get_by_role('radio', name=f'{theme.title()} theme').check()
            page.keyboard.press('Escape')
            expect(page.locator('.sidebar')).to_be_visible()
            page.screenshot(path=str(SHOTS / f'sidebar-{theme}-390x844.png'))
            page.keyboard.press('Escape')
            expect(page.get_by_role('button', name='Open reports', exact=True)).to_be_focused()
            page.screenshot(path=str(SHOTS / f'report-{theme}-390x844.png'))
        assert page.locator('body').evaluate('(el) => el.scrollWidth <= innerWidth')
        assert page.locator('.report-header').evaluate('(el) => el.scrollWidth <= el.clientWidth')
        page.get_by_role('button', name='Ask a follow-up', exact=True).click()
        expect(page.locator('.dock-slot')).to_be_visible()
        page.keyboard.press('Escape')
        expect(page.locator('.dock-slot')).to_be_hidden()
        assert errors == [], errors
        assert len([r for r in requests if r[0] == 'PATCH']) == 2
        assert len([r for r in requests if r[1].endswith('/trash')]) == 2
        assert len(dialogs) == 2 and all('trash' in message for message in dialogs)
        assert len([r for r in requests if r[1].endswith('/restore-from-trash')]) == 2
        print(json.dumps({'screenshots': str(SHOTS), 'real_api_mutations': 6, 'scripted_events': len(events), 'console_errors': errors}))
        browser.close()
