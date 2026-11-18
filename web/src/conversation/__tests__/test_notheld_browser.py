"""SELECT-captured turn, production HTTP/SSE client and a wholly scripted backend.

Run from the repository root with PYTHONPATH=$PWD/src .venv/bin/python -m pytest
web/src/conversation/__tests__/test_notheld_browser.py -q.
"""
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright
from railway_engine.api.stream.projection import client_part, sse

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from tests.engine.VW.test_motion_browser import all_css, executable

SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-notheld'
SHOTS = Path.home() / 't9/<user>/data/RAILWAY/ui-ux-v2/notheld'
RUN = '2af1c1d0-50df-4a75-8318-6178b1c6ea7f'
REPORT = 'notheld-report'
CONVERSATION = 'notheld-conversation'


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_notheld_live_consent_search_keep_and_history(theme):
    assert (Path.home() / 't9/README.md').is_file(), 'T9 must be mounted'
    events = json.loads(Path(__file__).with_name('notheld-events.json').read_text())
    parts = [dict(client_part(e), seq=e['seq']) for e in events]
    assert parts == json.loads(Path(__file__).with_name('notheld-turn.json').read_text())
    answer, question = events[3]['data'], events[2]['data']
    action = answer['next_actions'][0]
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'),
        'web/src/conversation/__tests__/notheld-harness.tsx', '--bundle', '--format=iife',
        '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'notheld.js')], cwd=ROOT, check=True, capture_output=True)
    title = 'Recorded coverage answer'
    base = dict(schema_version=1, report_version=0, layout=[], widgets=[], feedback=[], title=title,
        conversation_id=CONVERSATION, undo_to=None, redo_to=None,
        user_messages=[dict(id='question', text='Km of rails in austria overtime and why',
            run_id=RUN, action=None, answer_to=None)])
    snapshot = lambda completed: dict(base, parts=[dict(run_id=RUN, seq=p['seq'],
        part={k: v for k, v in p.items() if k != 'seq'}, display=None) for p in (parts if completed else parts[:1])],
        cursors={RUN: 5 if completed else 1}, active_run_ids=[] if completed else [RUN])
    receipt = dict(attempt_id='scripted-attempt', status='ok', error=None,
        usage=dict(reported_credits=0, reserved_credits=0, usage_known=True), leads=[
            dict(lead_id='scripted-lead', title='Scripted railway source', publisher='Example publisher',
                url='https://example.org/railway', snippet='A scripted lead, not a checked causal finding.',
                published_at=None, date_basis='unknown')])
    view = dict(offer=dict(offer_id=action['ref'], offer_version=3, source_run_id=RUN,
        answer_hash='scripted-hash', query=dict(query='kilometres of railway track in Austria and explanations',
            preferred_domains=[], start_date=None, end_date=None), policy_sha256='scripted-policy'),
        availability='available', attempts=[], keeps=[], budget=dict(session_remaining=3,
            campaign_remaining=50, reserved_credits=0, provider='duckduckgo', call_credits=0,
            campaign_searches_remaining=50))
    html = '<!doctype html><html><head><style>' + all_css() + '</style></head><body><div id="root"></div></body></html>'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=executable(playwright))
        page = browser.new_page(viewport={'width': 1280, 'height': 800}, color_scheme=theme)
        # Exercise the real pane preferences to fit the whole answer in the screenshot.
        page.add_init_script("localStorage.setItem('railway.sidebar', JSON.stringify({width:264,collapsed:true}));localStorage.setItem('railway.chat', JSON.stringify({width:620,collapsed:false}));")
        errors, streams, posts, reads = [], [], [], []
        state = {'completed': False}
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route_request(route):
            url = urlsplit(route.request.url)
            path = url.path
            if route.request.method == 'POST':
                posts.append((path, route.request.post_data_json))
            if path == f'/api/runs/{RUN}/events':
                streams.append(route)
            elif path == f'/api/reports/{REPORT}':
                route.fulfill(json=snapshot(state['completed']))
            elif path == f'/api/reports/{REPORT}/versions':
                route.fulfill(json=dict(schema_version=1, head=0, undo_to=None, redo_to=None, items=[]))
            elif path == f'/api/reports/{REPORT}/versions/0':
                route.fulfill(json=snapshot(state['completed']))
            elif path == '/api/reports':
                route.fulfill(json=dict(schema_version=1, next_cursor=None, items=[dict(report_id=REPORT,
                    conversation_id=CONVERSATION, title=title, created_at='2026-11-18T10:00:00Z',
                    updated_at='2026-11-18T10:00:00Z', status='active', running=False, report_version=0)]))
            elif path == f"/api/web-search/offers/{action['ref']}":
                reads.append(parse_qs(url.query))
                route.fulfill(json=view)
            elif path == '/api/web-search':
                view['attempts'] = [receipt]
                route.fulfill(json=receipt)
            elif path == '/api/web-search/keep':
                keep = dict(keep_id='scripted-keep', state='pending_capture', fetch_request_id=None, error=None)
                view['keeps'] = [dict(keep, lead_id='scripted-lead')]
                route.fulfill(json=keep)
            elif path.startswith('/fonts/') or path in ('/mark.svg', '/lockup.svg'):
                route.fulfill(path=str(ROOT / 'web/public' / path.lstrip('/')))
            elif route.request.resource_type == 'document':
                route.fulfill(body=html, content_type='text/html')
            else:
                route.abort()

        page.route('**/*', route_request)
        page.goto(f'https://notheld.test/r/{REPORT}')
        page.add_script_tag(path=str(SCRATCH / 'notheld.js'))
        expect(page.get_by_role('button', name='Stop', exact=True)).to_be_visible()
        assert len(streams) == 1
        state['completed'] = True
        streams.pop().fulfill(body=''.join(sse(e) for e in events[1:]) + 'data: [DONE]\n\n', content_type='text/event-stream')
        card = page.get_by_role('article', name='Assistant answer', exact=True)
        expect(card).to_be_visible()
        expect(page.locator('.work-trigger')).to_have_attribute('aria-expanded', 'false')
        text = card.inner_text()
        expected = [answer['coverage'][0]['detail'], question['text'],
            *[o['label'] for o in question['options']], action['label'], answer['limitations'][1]]
        assert [text.index(line) for line in expected] == sorted(text.index(line) for line in expected)
        assert all(text.count(line) == 1 for line in expected)
        assert card.locator('.gap-callout').count() == 0
        assert page.get_by_role('button', name='Retry', exact=True).count() == 0
        assert 'Partial:' not in page.locator('.conversation-history').inner_text()
        expect(page.locator('.save-state')).to_have_text('Saved')
        assert posts == [] and reads == []
        page.screenshot(path=str(SHOTS / f'notheld-{theme}-1280x800.png'))

        # Reload before searching: the content and stored offer are unchanged.
        page.reload()
        page.add_script_tag(path=str(SCRATCH / 'notheld.js'))
        expect(card).to_be_visible()
        expect(page.locator('.work-trigger')).to_have_attribute('aria-expanded', 'false')
        assert card.inner_text() == text
        assert page.locator('[data-live]').count() == 0
        assert page.locator('.working-line-runner').count() == 0
        assert posts == [] and reads == []
        page.screenshot(path=str(SHOTS / f'reopen-{theme}-1280x800.png'))

        page.get_by_role('button', name=action['label'], exact=True).click()
        consent = page.get_by_role('group', name='Web search consent', exact=True)
        confirm = consent.get_by_role('button', name='Search the web', exact=True)
        expect(confirm).to_be_enabled()
        assert reads == [{'conversation_id': [CONVERSATION], 'report_id': [REPORT]}]
        assert posts == []
        page.get_by_role('button', name='Close web search', exact=True).click()
        assert posts == []
        page.get_by_role('button', name=action['label'], exact=True).click()
        expect(confirm).to_be_enabled()
        confirm.evaluate('(button)=>{button.click();button.click();}')
        expect(consent.get_by_text('Scripted railway source', exact=True)).to_be_visible()
        assert len(posts) == 1
        path, body = posts[0]
        assert path == '/api/web-search'
        assert {k: body[k] for k in ('conversation_id', 'report_id', 'offer_id', 'offer_version')} == dict(
            conversation_id=CONVERSATION, report_id=REPORT, offer_id=action['ref'], offer_version=3)
        assert body['client_request_id']
        expect(consent.get_by_text('Live web leads — not stored evidence', exact=True)).to_be_visible()
        expect(consent.get_by_text('These links do not change the checked numbers or establish a cause.', exact=True)).to_be_visible()
        consent.get_by_role('button', name='Keep', exact=True).click()
        expect(consent.get_by_text('Saved reference; capture pending.', exact=True)).to_be_visible()
        assert len(posts) == 2 and posts[1][0] == '/api/web-search/keep'
        assert posts[1][1]['lead_id'] == 'scripted-lead'
        assert posts[1][1]['report_id'] == REPORT and posts[1][1]['conversation_id'] == CONVERSATION

        page.reload()
        page.add_script_tag(path=str(SCRATCH / 'notheld.js'))
        page.get_by_role('button', name=action['label'], exact=True).click()
        expect(consent.get_by_text('Saved reference; capture pending.', exact=True)).to_be_visible()
        assert confirm.count() == 0 and len(posts) == 2
        assert errors == [], errors
        page.close()
        browser.close()
