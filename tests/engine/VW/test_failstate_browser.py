"""Recorded model-unavailable turn through production transport, store and components."""
import json
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from railway_engine.api.stream.projection import client_part, sse
from tests.engine.VW.test_motion_browser import all_css, executable

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-failstate'
SHOTS = Path.home() / 'railway-data/ui-ux-v2/failstate'
RUN = '50680471-f4d7-48e4-a9f4-eb83f02d95f7'
CAUSE = 'The analysis model is unavailable. Saved options do not need the model.'


def test_recorded_failed_turn_is_single_stopped_idle_and_reopenable():
    assert (Path.home() / 'railway-data/README.md').is_file(), 'T9 must be mounted'
    events = json.loads((Path(__file__).with_name('failed-turn-events.json')).read_text())
    # Validate canonical and client contracts; keep component and browser fixtures identical.
    parts = [dict(client_part(event), seq=event['seq']) for event in events]
    assert parts == json.loads((ROOT / 'web/src/conversation/__tests__/failed-turn.json').read_text())
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'),
        'web/src/conversation/__tests__/failstate-harness.tsx', '--bundle', '--format=iife',
        '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'failstate.js')], cwd=ROOT, check=True, capture_output=True)
    title = 'Failed statistics · recorded turn'
    base = dict(schema_version=1, report_version=0, layout=[], widgets=[], feedback=[], title=title,
        conversation_id='failure-conversation', undo_to=None, redo_to=None,
        user_messages=[dict(id='question', text='Compare rail passengers in Austria and Hungary.',
            run_id=RUN, action=None, answer_to=None)])
    snapshot = lambda completed: dict(base, parts=[dict(run_id=RUN, seq=p['seq'],
        part={k: v for k, v in p.items() if k != 'seq'}, display=None) for p in (parts if completed else parts[:1])],
        cursors={RUN: 4 if completed else 1}, active_run_ids=[] if completed else [RUN])
    html = '<!doctype html><html><head><style>' + all_css() + '</style></head><body><div id="root"></div></body></html>'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=executable(playwright))
        for theme in ('light', 'dark'):
            page = browser.new_page(viewport={'width': 1280, 'height': 800}, color_scheme=theme)
            errors, streams = [], []
            state = {'completed': False}
            page.on('pageerror', lambda error: errors.append(str(error)))

            def route_request(route):
                path = urlsplit(route.request.url).path
                if path == f'/api/runs/{RUN}/events':
                    streams.append(route)  # Deliver the failure after observing the working UI.
                elif path == f'/api/runs/{RUN}/display':
                    route.fulfill(json={'claims': []})
                elif path == '/api/reports/failed-report':
                    route.fulfill(json=snapshot(state['completed']))
                elif path == '/api/reports/failed-report/versions':
                    route.fulfill(json=dict(schema_version=1, head=0, undo_to=None, redo_to=None, items=[]))
                elif path == '/api/reports/failed-report/versions/0':
                    route.fulfill(json=snapshot(state['completed']))
                elif path == '/api/reports':
                    route.fulfill(json=dict(schema_version=1, next_cursor=None, items=[dict(report_id='failed-report',
                        conversation_id='failure-conversation', title=title, created_at='2026-11-18T10:00:00Z',
                        updated_at='2026-11-18T10:00:00Z', status='active', running=False, report_version=0)]))
                elif path.startswith('/fonts/') or path in ('/mark.svg', '/lockup.svg'):
                    route.fulfill(path=str(ROOT / 'web/public' / path.lstrip('/')))
                elif route.request.resource_type == 'document':
                    route.fulfill(body=html, content_type='text/html')
                else:
                    route.abort()

            page.route('**/*', route_request)
            page.goto('https://failstate.test/r/failed-report')
            page.add_script_tag(path=str(SCRATCH / 'failstate.js'))
            expect(page.get_by_role('button', name='Stop', exact=True)).to_be_visible()
            expect(page.locator('.save-state')).to_have_text('Updating report…')
            assert len(streams) == 1
            state['completed'] = True
            streams.pop().fulfill(body=''.join(sse(e) for e in events[1:]) + 'data: [DONE]\n\n',
                content_type='text/event-stream')
            expect(page.locator('.run-status')).to_contain_text(CAUSE)
            expect(page.get_by_role('button', name='Send question', exact=True)).to_be_visible()
            expect(page.locator('.save-state')).to_have_text('Saved')
            assert page.locator('.conversation-history').inner_text().count(CAUSE) == 1
            expect(page.get_by_role('button', name='Retry', exact=True)).to_be_visible()
            expect(page.locator('.work-timeline [role=img][aria-label=Failed]')).to_be_visible()
            assert page.locator('.work-timeline path[d="m4 10 4 4 8-8"]').count() == 0
            assert page.locator('.working-line-runner').count() == 0
            assert 'Working · you can keep typing' not in page.locator('body').inner_text()
            page.screenshot(path=str(SHOTS / f'failed-{theme}-1280x800.png'))
            page.reload()
            page.add_script_tag(path=str(SCRATCH / 'failstate.js'))
            expect(page.get_by_role('button', name='Send question', exact=True)).to_be_visible()
            expect(page.locator('.save-state')).to_have_text('Saved')
            expect(page.locator('.work-trigger')).to_have_attribute('aria-expanded', 'false')
            assert page.locator('.conversation-history').inner_text().count(CAUSE) == 1
            assert page.locator('[data-live]').count() == 0
            assert page.locator('.working-line-runner').count() == 0
            assert page.get_by_role('button', name='Stop', exact=True).count() == 0
            page.screenshot(path=str(SHOTS / f'reopen-{theme}-1280x800.png'))
            assert errors == [], errors
            page.close()
        browser.close()
