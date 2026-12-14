"""P6 full UI with scripted HTTP and compiled synthetic VW data; no model calls."""
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from railway_engine.widgets.presets import compile_view
from .fixtures import WIDGET_ID, execution, source as source_fixture

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-evidence'
SHOTS = Path.home() / 'railway-data/ui-ux-v2/evidence'


def test_evidence_entries_highlights_escape_and_themes():
    assert (Path.home() / 'railway-data/README.md').is_file(), 'T9 must be mounted'
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'), 'web/src/evidence/evidence-browser.tsx',
        '--bundle', '--format=iife', '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'evidence.js')], cwd=ROOT, check=True, capture_output=True)
    fixtures = json.loads(subprocess.check_output(['node', '--import', './web/node_modules/tsx/dist/loader.mjs',
        '--input-type=module', '-e', "import {widget,source,answer} from './web/src/board/__tests__/fixtures.ts'; console.log(JSON.stringify({widget:widget(),source,answer:answer()}));"], cwd=ROOT, text=True))
    data = source_fixture()
    packet = compile_view('line', execution(data), data, widget_id=WIDGET_ID, version=1)
    packet['render_tables']['main'][0]['evidence_ids'] = ['ev1']
    widget = fixtures['widget']
    widget.update(widgetId=WIDGET_ID, cells=packet['cells'], renderTables=packet['render_tables'])
    widget['spec'].update(id=WIDGET_ID, title='Rail passenger traffic: Austria, 2010–2012', view=packet['view'])
    widget['spec']['sources'][0]['handle'] = 'result1'
    source = fixtures['source']
    source.update(kind='table_cell', publisher='Eurostat', title='Rail passenger traffic', editionRef='2026')
    widget['cells'][0]['citations'] = [dict(evidence_id='ev1', kind='table_cell', publisher=source['publisher'],
        title=source['title'], edition='2026', known_from=source['knownFrom'], locator_summary='Austria 2010', open_route=source['publisherUrl'])]
    answer = fixtures['answer']
    answer.update(verdicts=[], limitations=[], widgetRefs=[dict(widgetId=WIDGET_ID, version=1)])
    answer['claims'][0].update(text='Austria in 2010: {v1}.', relation='observed', valueRefs=[dict(ref='v1', handle='result1', rowId='r0', column='value')])
    layout = dict(item_id=WIDGET_ID, widget_version=1, col=0, row=0, width=12, height=7, breakpoint='desktop')
    wire_widget=dict(widget_id=WIDGET_ID,version=1,slot_id=widget['slotId'],state='ready',spec=widget['spec'],
        render_tables=widget['renderTables'],cells=widget['cells'],layout_hints=widget['spec']['layout_hints'],
        placement=dict(mode='append',anchor_widget_id=None),diagnostics=[])
    snapshot = dict(report_version=1, layout=[layout], title=widget['spec']['title'], conversation_id='conversation',
        widgets=[wire_widget], feedback=[], user_messages=[], cursors={'run':3}, active_run_ids=[], parts=[
            dict(run_id='run',seq=i+1,part=dict(type='data-'+kind,id=kind,data=value),display=None)
            for i,(kind,value) in enumerate([('source',source),('widget',widget),('answer',answer)])])
    target = dict(run_id='run',evidence_id='ev1',edition_id='edition',reading_id='reading',fetch_id='fetch',artifact_sha='a'*64)
    capture = dict(publisher='Eurostat',title='Rail passenger traffic',requested_uri='https://example.org/rail',
        captured_at='2026-11-16T20:12:45Z',record_id='record',reading_id='reading',fetch_id='fetch',artifact_available=True,source_target=target,
        observation=dict(geo='AT',period_key='2010',value_num='100',unit='MIO_PKM',status='observed'))
    # Enough rows and columns to verify actual two-axis scroll centring.
    source_window = dict(schema_version=1,target=target,unavailable=None,window=dict(
        header=['geo','TIME_PERIOD','OBS_VALUE','OBS_FLAG','unit','freq','dataset'],
        rows=[['AT',str(2000+i),str(i*10),'p','MIO_PKM','A','rail_pa_total'] for i in range(30)],
        focus=dict(r=10,c=2),source_hash='a'*64,flags_legend={'p':'Provisional'}))
    css_paths = ['design/tokens.css','design/theme.css','design/components.css','design/shell.css','design/board.css',
        'widgets/widgets.css','board/tile.css','conversation/work.css','design/chips.css','design/brand.css',
        'design/working-line.css','board/history.css','design/toast.css','shell/report-header.css','evidence/evidence-panel.css']
    css = '\n'.join((ROOT/'web/src'/path).read_text() for path in css_paths if (ROOT/'web/src'/path).is_file())
    html = '<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body><div id="root" style="height:100dvh;overflow:hidden"></div><script src="/evidence.js"></script></body></html>'
    with sync_playwright() as p:
        installed = sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
        browser = p.chromium.launch(headless=True,executable_path=os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else p.chromium.executable_path))
        page = browser.new_page(viewport={'width':1280,'height':800},reduced_motion='reduce')
        errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.on('console',lambda message:errors.append(message.text) if message.type=='error' else None)
        def route_request(route):
            path=urlsplit(route.request.url).path
            if path=='/evidence.js': route.fulfill(path=str(SCRATCH/'evidence.js'),content_type='application/javascript')
            elif path=='/api/configuration': route.fulfill(json={})
            elif path=='/api/reports/evidence-fixture': route.fulfill(json=snapshot)
            elif path=='/api/reports/evidence-fixture/approvals': route.fulfill(json={'items':[]})
            elif path.endswith('/versions'): route.fulfill(json={'schema_version':1,'head':1,'undo_to':None,'redo_to':None,'items':[
                {'version':1,'parent_version':None,'origin':'chat','actor':'Assistant','note':'Added rail passenger traffic','created_at':'2026-11-16T20:12:00Z','item_count':1}]})
            elif path.endswith('/versions/1'): route.fulfill(json=snapshot|{'schema_version':1,'undo_to':None,'redo_to':None})
            elif path=='/api/evidence/ev1': route.fulfill(json={'captures':[capture]})
            elif path.endswith('/window'): route.fulfill(json=source_window)
            elif path.startswith('/api/widgets/'):
                route.fulfill(json={'ok':True,'widget':wire_widget,'interaction':{'version':1,'allowed_presets':['line'],'base_periods':[],
                    'render_hash':'a'*64,'undo':{'call':{'eligible':False,'code':'NO_PREVIOUS_VERSION','dependencies':[]},'turn':{'eligible':False,'code':'NO_PREVIOUS_VERSION','dependencies':[]}}}})
            elif path.startswith('/fonts/') and (ROOT/'web/public'/path.lstrip('/')).is_file():
                route.fulfill(path=str(ROOT/'web/public'/path.lstrip('/')))
            elif route.request.resource_type=='document': route.fulfill(body=html,content_type='text/html')
            else:
                errors.append('Unscripted request: '+route.request.method+' '+path)
                route.fulfill(status=404,json={})
        page.route('**/*',route_request)
        page.goto('https://evidence.test')
        expect(page.locator('.vw-chart[data-ready=true]')).to_have_count(1)
        page.locator('.work-trigger').click()
        page.locator('.work-data summary').filter(has_text='Checked values').click()
        citation=page.locator('.citation-chip').first
        citation.click()
        panel=page.get_by_role('region',name='Evidence',exact=True)
        expect(panel).to_be_visible()
        expect(panel.locator('h2')).to_be_focused()
        assert page.locator('#conversation-panel [role=region][aria-label=Evidence]').count()==1
        assert page.locator('.inspector-scrim,[aria-modal=true]').count()==0
        expect(page.locator('.vw-selected-mark').first).to_be_visible()
        page.keyboard.press('Escape')
        expect(panel).to_have_count(0)
        expect(citation).to_be_focused()
        expect(page.locator('.vw-selected-mark')).to_have_count(0)
        board=page.locator('.board-region')
        board.evaluate('(el)=>el.scrollTop=el.scrollHeight')
        assert page.locator('.tile').bounding_box()['y']<board.bounding_box()['y']
        value=page.locator('.value-chip').first
        value.click()
        expect(panel).to_be_visible()
        expect(panel.locator('h2')).to_be_focused()
        assert page.locator('.tile').bounding_box()['y']>=board.bounding_box()['y']
        expect(page.locator('.vw-selected-mark').first).to_be_visible()
        page.keyboard.press('Escape')
        expect(value).to_be_focused()
        tile_chip=page.locator('.tile-provenance button').first
        tile_chip.click()
        expect(panel).to_be_visible()
        panel.get_by_role('button',name='Open stored copy',exact=True).click()
        cited=panel.get_by_role('cell',name='Cited cell',exact=True)
        expect(cited).to_be_visible()
        expect(cited).to_have_text('100')
        assert panel.locator('.evidence-content').evaluate('(el)=>el.scrollTop')==0, 'Opening rows must not scroll the value card behind the panel header'
        centre=cited.evaluate('(el)=>{const c=el.getBoundingClientRect(),v=el.closest(".source-window-rows").getBoundingClientRect();return {dx:Math.abs(c.x+c.width/2-v.x-v.width/2),dy:Math.abs(c.y+c.height/2-v.y-v.height/2)}}')
        assert centre['dx']<4 and centre['dy']<4,centre
        for theme in ('light','dark'):
            page.evaluate('theme=>window.evidenceProof.theme(theme)',theme)
            expect(page.locator('.vw-selected-mark').first).to_be_visible()
            assert not re.search(r'https?://',panel.inner_text())
            page.screenshot(path=str(SHOTS/f'evidence-{theme}-1280x800.png'))
        # Board controls remain clickable while evidence is open.
        page.get_by_role('button',name=re.compile(r'^Show values and sources: \d+ values?$')).click()
        expect(page.locator('.vw-data-body')).to_be_visible()
        expect(page.locator('.vw-data-body tr[data-evidence-highlight=true]')).to_have_count(1)
        panel.locator('h2').focus()
        page.keyboard.press('Escape')
        expect(tile_chip).to_be_focused()
        row=page.locator('.vw-data-body .vw-source').first
        row.click();expect(panel).to_be_visible()
        page.keyboard.press('Escape');expect(row).to_be_focused()
        page.get_by_role('button',name='Close conversation',exact=True).first.click()
        tile_chip.click();expect(panel).to_be_visible()
        assert panel.bounding_box()['width']>=390
        page.keyboard.press('Escape');expect(tile_chip).to_be_focused()
        page.set_viewport_size({'width':390,'height':800})
        tile_chip.click();expect(panel).to_be_visible()
        assert panel.bounding_box()['width']==390
        page.keyboard.press('Escape');expect(tile_chip).to_be_focused()
        page.locator('.chat-toggle').click()
        expect(citation).to_be_visible()
        citation.click();expect(panel).to_be_visible()
        page.keyboard.press('Escape');expect(citation).to_be_focused()
        expect(page.locator('.conversation-dock')).to_be_visible()
        assert errors==[],errors
        print(json.dumps({'entries':['citation','value','tile','row'],'centre':centre,'screenshots':str(SHOTS),'console_errors':errors}))
        browser.close()
