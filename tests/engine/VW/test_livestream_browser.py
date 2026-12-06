"""Recorded no-step clarification through real services, transport, store and UI."""
import json
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright
from railway_engine.calculations.contracts import validator
from tests.engine.VW.test_motion_browser import all_css, executable

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-livestream'
SHOTS = Path.home() / 'railway-data/ui-ux-v2/livestream'
RUN = '89c3500d-653a-468b-9892-f99d5b544c78'


@pytest.mark.parametrize('timing', ['before', 'during'])
def test_no_step_terminal_replays_without_display_and_reopens_identically(timing):
    assert (Path.home() / 'railway-data/README.md').is_file(), 'T9 must be mounted'
    recorded = json.loads((ROOT / 'web/src/conversation/__tests__/clarification-turn.json').read_text())
    for part in recorded:
        validator('schema/stream-client.schema.json').validate({k: v for k, v in part.items() if k != 'seq'})
    prompt = recorded[0]['data']['limitations'][0]
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'),
        'web/src/conversation/__tests__/livestream-harness.tsx', '--bundle', '--format=iife',
        '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'livestream.js')], cwd=ROOT, check=True, capture_output=True)
    title = 'Km of rails in austria overtime and why'
    base = dict(schema_version=1, report_version=0, layout=[], widgets=[], feedback=[], title=title,
        conversation_id='clarification-conversation', undo_to=None, redo_to=None,
        user_messages=[dict(id='question', text=title, run_id=RUN, action=None, answer_to=None)])

    def snapshot(completed):
        return dict(base, parts=[dict(run_id=RUN, seq=p['seq'],
            part={k: v for k, v in p.items() if k != 'seq'}, display={'claims': []} if p['type'] == 'data-answer' else None)
            for p in (recorded if completed else [])], cursors={RUN: 2} if completed else {},
            active_run_ids=[] if completed else [RUN])

    replay = ''.join(f'id: {p["seq"]}\ndata: {json.dumps(p)}\n\n' for p in recorded) + 'data: [DONE]\n\n'
    html = '<!doctype html><html><head><style>' + all_css() + '</style></head><body><div id="root"></div></body></html>'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=executable(playwright))
        for theme in ('light', 'dark'):
            page = browser.new_page(viewport={'width': 1280, 'height': 800}, color_scheme=theme)
            errors, streams, display_requests = [], [], []
            state = {'completed': False, 'subscribed': False}
            page.on('pageerror', lambda error: errors.append(str(error)))

            def route_request(route):
                url = urlsplit(route.request.url)
                path = url.path
                if path == f'/api/runs/{RUN}/events':
                    state['subscribed'] = True
                    assert url.query == 'after_seq=0'
                    if timing == 'before':
                        assert state['completed'], 'run must finish before client subscribes'
                        route.fulfill(body=replay, content_type='text/event-stream')
                    else:
                        assert not state['completed']
                        streams.append(route)
                elif path == f'/api/runs/{RUN}/display':
                    display_requests.append(path)
                    route.fulfill(status=503, json={'error': 'Display temporarily unavailable'})
                elif path == '/api/reports/livestream-report':
                    route.fulfill(json=snapshot(state['completed']))
                elif path == '/api/reports/livestream-report/versions':
                    route.fulfill(json=dict(schema_version=1, head=0, undo_to=None, redo_to=None, items=[]))
                elif path == '/api/reports/livestream-report/versions/0':
                    # WorkspaceRoute waits for this request before starting subscribe().
                    pending = snapshot(False)
                    if timing == 'before':
                        state['completed'] = True
                    route.fulfill(json=pending)
                elif path == '/api/reports':
                    route.fulfill(json=dict(schema_version=1, next_cursor=None, items=[dict(report_id='livestream-report',
                        conversation_id='clarification-conversation', title=title, created_at='2026-11-18T10:53:00Z',
                        updated_at='2026-11-18T10:53:05Z', status='active', running=False, report_version=0)]))
                elif path.startswith('/fonts/') or path in ('/mark.svg', '/lockup.svg'):
                    route.fulfill(path=str(ROOT / 'web/public' / path.lstrip('/')))
                elif route.request.resource_type == 'document':
                    route.fulfill(body=html, content_type='text/html')
                else:
                    route.abort()

            page.route('**/*', route_request)
            page.goto('https://livestream.test/r/livestream-report')
            page.add_script_tag(path=str(SCRATCH / 'livestream.js'))
            if timing == 'during':
                expect(page.get_by_role('button', name='Stop', exact=True)).to_be_visible()
                expect(page.locator('.save-state')).to_have_text('Updating report…')
                assert len(streams) == 1
                state['completed'] = True
                streams.pop().fulfill(body=replay, content_type='text/event-stream')
            expect(page.locator('.conversation-history')).to_contain_text(prompt)
            assert state['subscribed']
            expect(page.get_by_role('button', name='Send question', exact=True)).to_be_visible()
            expect(page.locator('.save-state')).to_have_text('Saved')
            expect(page.locator('.question-card > strong')).to_have_text(prompt)
            text = page.locator('.conversation-history').inner_text()
            assert text.count(prompt) == 1
            for absent in ('Checked 0', 'Request refused', 'did not finish', 'Unable to answer', 'Retry'):
                assert absent not in text
            assert page.locator('.working-line-runner').count() == 0
            assert 'Working · you can keep typing' not in page.locator('body').inner_text()
            assert display_requests == []
            page.wait_for_function('document.getAnimations().length === 0')
            page.screenshot(path=str(SHOTS / f'{timing}-{theme}-1280x800.png'))
            page.reload()
            page.add_script_tag(path=str(SCRATCH / 'livestream.js'))
            expect(page.locator('.question-card > strong')).to_have_text(prompt)
            expect(page.get_by_role('button', name='Send question', exact=True)).to_be_visible()
            expect(page.locator('.save-state')).to_have_text('Saved')
            assert page.locator('.conversation-history').inner_text() == text
            assert page.locator('[data-live]').count() == 0
            assert page.get_by_role('button', name='Stop', exact=True).count() == 0
            page.wait_for_function('document.getAnimations().length === 0')
            page.screenshot(path=str(SHOTS / f'{timing}-reopen-{theme}-1280x800.png'))
            assert errors == [], errors
            page.close()
        browser.close()
