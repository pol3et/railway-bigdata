"""P4: real report API, scripted course data, persisted PostgreSQL undo/redo."""
import asyncio
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from railway_engine.api.evidence.reports import ReportService
from railway_engine.api.stream.http import create_app
from tests.engine.ST.test_recovery import fixtures, setup
from tests.engine.RL.support import exercise

db = fixtures.db
ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-history'
SHOTS = Path.home() / 'railway-data/ui-ux-v2/history'


def test_history_add_resize_remove_back_forward_reload(db):
    assert (Path.home() / 'railway-data/README.md').is_file(), 'T9 must be mounted'
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'), 'web/src/board/__tests__/history-harness.tsx',
        '--bundle', '--format=iife', '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'history.js')], cwd=ROOT, check=True, capture_output=True)
    store, boot, admission = setup(db)
    events = asyncio.run(exercise(db, admission['context'], request=admission['request']))
    assert events[-1]['data']['status'] == 'completed'
    rid = boot['report_id']
    service = ReportService(store)
    client = TestClient(create_app(store, origin='https://history.test'))
    writes = []
    added = []
    css = '\n'.join((ROOT / path).read_text() for path in (
        'web/src/design/tokens.css', 'web/src/design/theme.css', 'web/src/design/components.css',
        'web/src/design/shell.css', 'web/src/design/board.css', 'web/src/widgets/widgets.css',
        'web/src/board/tile.css', 'web/src/board/history.css', 'web/src/design/toast.css',
        'web/src/shell/report-header.css', 'web/src/board/keyboard-layout.css'))
    css += '\nbody{margin:0;background:var(--page);font-family:var(--font-ui)}.history-proof-actions{height:42px;display:flex;align-items:center;gap:18px;padding:0 16px;color:var(--ink-2);font-size:12px}.workspace-shell.shell-workspace{height:calc(100dvh - 42px)}'
    html = '<!doctype html><html><head><style>' + css + '</style></head><body><div id="root"></div></body></html>'

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if url.path == '/fixture/add':
            assert not added
            for event in events[:-1]:
                store.append(admission['context'], event)
            store.finish(admission['context'], events[-1])
            added.append(store.snapshot(rid))
            route.fulfill(json={'ok': True})
        elif url.path.startswith('/api/'):
            body = request.post_data_json if request.post_data else None
            if request.method != 'GET':
                writes.append({'path': url.path, 'body': body})
            response = client.request(request.method, url.path + ('?' + url.query if url.query else ''),
                json=body, headers={'origin': 'https://history.test'})
            route.fulfill(status=response.status_code, body=response.content, content_type='application/json')
        elif url.path in ('/mark.svg', '/lockup.svg'):
            route.fulfill(path=str(ROOT / 'web/public' / url.path.lstrip('/')), content_type='image/svg+xml')
        elif request.resource_type == 'document':
            route.fulfill(body=html, content_type='text/html')
        else:
            route.abort()

    with sync_playwright() as playwright:
        installed = sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
        executable = os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else playwright.chromium.executable_path)
        browser = playwright.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={'width': 1280, 'height': 800})
        dialogs = []
        def confirm_removal(dialog):
            dialogs.append(dialog.message)
            dialog.accept()
        page.on('dialog', confirm_removal)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('console', lambda message: errors.append(message.text) if message.type in ('error', 'warning') else None)
        page.route('**/*', handle)

        def mount():
            page.add_script_tag(path=str(SCRATCH / 'history.js'))
            page.evaluate('(id) => window.historyProof.mount(id)', rid)
            expect(page.get_by_role('button', name=re.compile(r'^Report versions: (Version \d+|No changes yet|Initial report|Loading history…|History unavailable)$'))).to_be_visible()

        def wait_head(head):
            try:
                page.wait_for_function('(head) => window.historyProof.state().head === head', arg=head, timeout=10000)
            except Exception:
                page.screenshot(path=str(SHOTS / 'history-failure.png'))
                print(json.dumps({'wanted_head':head,'state':page.evaluate('window.historyProof.state()'),'writes':writes,'errors':errors}))
                raise
            expect(page.get_by_role('button', name=re.compile(r'^Report versions: Version \d+$'))).to_be_enabled()

        page.goto('https://history.test')
        mount()
        expect(page.get_by_role('button', name='Back', exact=True)).to_be_disabled()
        page.get_by_role('button', name='Add results', exact=True).click()
        expect(page.locator('.react-grid-item[data-widget-id]')).to_have_count(3)
        before = store.snapshot(rid)
        assert before['report_version'] == 3
        expect(page.locator('.save-state')).to_have_text('Saved')
        first = page.locator('.react-grid-item[data-widget-id]').first
        wid = first.get_attribute('data-widget-id')
        first.scroll_into_view_if_needed()
        grip = first.locator('.tile-resize-s').bounding_box()
        assert grip
        page.mouse.move(grip['x'] + grip['width'] / 2, grip['y'] + grip['height'] / 2)
        page.mouse.down()
        page.mouse.move(grip['x'] + grip['width'] / 2, grip['y'] + grip['height'] / 2 + 84, steps=8)
        page.mouse.up()
        wait_head(4)
        resized = store.snapshot(rid)
        assert resized['layout'][0]['height'] > before['layout'][0]['height']
        page.evaluate("""() => {
          window.historyMotions = [];
          new MutationObserver(() => document.querySelectorAll('[data-motion] > .tile').forEach(tile => {
            window.historyMotions.push({moment: tile.parentElement.dataset.motion, animation: getComputedStyle(tile).animationName});
          })).observe(document.querySelector('.board-region'), {subtree:true, attributes:true, attributeFilter:['data-motion']});
        }""")
        first.get_by_role('button', name='Widget menu', exact=True).click()
        first.get_by_role('button', name='Remove from report', exact=True).click()
        wait_head(5)
        assert len(dialogs) == 1 and 'Remove' in dialogs[0]
        expect(page.locator('.react-grid-item[data-widget-id]')).to_have_count(2)
        expect(page.locator('.history-toast')).to_contain_text('Removed')
        assert {'moment':'tile-exit','animation':'tile-exit'} in page.evaluate('window.historyMotions')
        expect(page.get_by_role('button', name='Removed from the board · Restore', exact=True).first).to_be_visible()
        for head in (6, 7, 8):
            page.locator('.history-controls').get_by_role('button', name='Back', exact=True).click()
            wait_head(head)
        assert store.snapshot(rid)['layout'] == service.preview(rid, 2)['layout']
        for head in (9, 10):
            page.locator('.history-controls').get_by_role('button', name='Forward', exact=True).click()
            wait_head(head)
        assert store.snapshot(rid)['layout'] == resized['layout']
        assert store.snapshot(rid)['widgets'] == resized['widgets']
        chat = store.snapshot(rid)['parts']
        assert chat == before['parts']
        page.reload()
        mount()
        assert page.evaluate('window.historyProof.state().layout') == resized['layout']
        expect(page.locator('.react-grid-item[data-widget-id]')).to_have_count(3)
        expect(page.locator('.history-controls').get_by_role('button', name='Forward', exact=True)).to_be_enabled()
        for theme in ('light', 'dark'):
            page.evaluate('(theme) => window.historyProof.theme(theme)', theme)
            page.get_by_role('button', name=re.compile(r'^Report versions: Version \d+$')).click()
            expect(page.locator('.history-menu')).to_be_visible()
            page.screenshot(path=str(SHOTS / f'history-{theme}-1280x800.png'))
            page.keyboard.press('Escape')
        # Preview is non-mutating and remains visibly marked until explicitly restored.
        count = len(writes)
        page.get_by_role('button', name=re.compile(r'^Report versions: Version \d+$')).click()
        page.locator('[data-history-version="3"]').click()
        expect(page.get_by_role('region', name='Version preview')).to_contain_text('Viewing version 3')
        page.screenshot(path=str(SHOTS / 'history-preview-dark-1280x800.png'))
        page.get_by_role('button', name='Back to latest', exact=True).click()
        expect(page.get_by_role('region', name='Version preview')).to_have_count(0)
        assert len(writes) == count
        assert errors == [], errors
        assert len([w for w in writes if w['path'].endswith('/layout')]) == 1
        assert [w['body']['mode'] for w in writes if w['path'].endswith('/restore')] == ['undo'] * 3 + ['redo'] * 2
        evidence = {'head': 10, 'widgets': 3, 'layout_commits': 1, 'back': 3, 'forward': 2, 'reload': True,
            'conversation_unchanged': True, 'console_errors': errors, 'screenshots': str(SHOTS), 'removed_widget': wid}
        (SHOTS / 'history-browser.json').write_text(json.dumps(evidence, indent=2) + '\n')
        print(json.dumps(evidence))
        browser.close()
