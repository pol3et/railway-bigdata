"""P6 browser through the real API/SQL with the existing scripted model boundary."""
import asyncio
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from railway_engine.api.stream.http import create_app
from tests.engine.ST.test_recovery import db, setup
from tests.engine.RL.support import exercise

ROOT=Path(__file__).resolve().parents[3]
SCRATCH=Path.home()/'.cache/agents/playwright/eng-ux-evidence'


def test_evidence_from_persisted_scripted_report(db,monkeypatch):
    store,boot,admission=setup(db)
    events=asyncio.run(exercise(db,admission['context'],request=admission['request']))
    assert events[-1]['data']['status']=='completed'
    for event in events[:-1]: store.append(admission['context'],event)
    store.finish(admission['context'],events[-1])
    monkeypatch.setenv('RAIL_EVIDENCE_DATABASE_URL',db.info.dsn)
    monkeypatch.setenv('RAIL_WORKSPACE_DATABASE_URL',db.info.dsn)
    monkeypatch.setenv('RAIL_MODEL_PROFILE','scripted')
    client=TestClient(create_app(store,origin='https://evidence.test'))
    SCRATCH.mkdir(parents=True,exist_ok=True)
    subprocess.run([str(ROOT/'web/node_modules/.bin/esbuild'),'web/src/evidence/evidence-browser.tsx',
        '--bundle','--format=iife','--platform=browser','--define:process.env.NODE_ENV="production"',
        '--outfile='+str(SCRATCH/'evidence-api.js')],cwd=ROOT,check=True,capture_output=True)
    css='\n'.join((ROOT/'web/src'/path).read_text() for path in ('design/tokens.css','design/theme.css',
        'design/components.css','design/shell.css','design/board.css','widgets/widgets.css','board/tile.css',
        'conversation/work.css','design/chips.css','board/history.css','shell/report-header.css','evidence/evidence-panel.css'))
    html='<!doctype html><html><head><style>'+css+'</style></head><body><div id="root" style="height:100dvh;overflow:hidden"></div><script src="/evidence.js"></script></body></html>'
    requests=[];errors=[]
    with sync_playwright() as p:
        installed=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
        browser=p.chromium.launch(headless=True,executable_path=os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else p.chromium.executable_path))
        page=browser.new_page(viewport={'width':1280,'height':800},reduced_motion='reduce')
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.on('console',lambda message:errors.append(message.text) if message.type=='error' else None)
        def route_request(route):
            request=route.request;url=urlsplit(request.url)
            if url.path.startswith('/api/'):
                requests.append((request.method,url.path))
                response=client.request(request.method,url.path+('?' +url.query if url.query else ''),content=request.post_data,
                    headers={key:value for key,value in request.headers.items() if key in ('origin','content-type')})
                route.fulfill(status=response.status_code,body=response.content,content_type=response.headers.get('content-type','application/json'))
            elif url.path=='/evidence.js': route.fulfill(path=str(SCRATCH/'evidence-api.js'),content_type='application/javascript')
            elif request.resource_type=='document': route.fulfill(body=html,content_type='text/html')
            else: route.abort()
        page.route('**/*',route_request)
        page.goto('https://evidence.test/?report='+boot['report_id'])
        expect(page.locator('.vw-chart[data-ready=true]').first).to_be_visible()
        tile=page.locator('.tile-provenance button').first
        tile.click()
        panel=page.get_by_role('region',name='Evidence',exact=True)
        expect(panel).to_be_visible();expect(panel.locator('.evidence-number')).to_be_visible()
        expect(page.locator('.vw-selected-mark').first).to_be_visible()
        assert 'million passenger-km' in panel.inner_text()
        page.keyboard.press('Escape');expect(tile).to_be_focused()
        page.locator('.work-trigger').first.click()
        page.locator('.work-data summary').filter(has_text='Checked values').first.click()
        citation=page.locator('.citation-chip:visible').first
        citation.click();expect(panel).to_be_visible()
        expect(page.locator('.vw-selected-mark').first).to_be_visible()
        page.keyboard.press('Escape');expect(citation).to_be_focused()
        assert sum(path.startswith('/api/evidence/') for _,path in requests)>=2
        assert not any(method=='POST' for method,_ in requests),requests
        assert errors==[],errors
        print(json.dumps({'boundary':'scripted model; real API and SQL','evidence_reads':sum(path.startswith('/api/evidence/') for _,path in requests),'browser_posts':0,'console_errors':errors}))
        browser.close()
