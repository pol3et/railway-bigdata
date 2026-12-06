"""P9: actual app components, scripted HTTP, headless keyboard and whole-page axe.

The fixtures are synthetic conformance examples, never evaluation evidence.
"""
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright
from railway_engine.widgets.presets import compile_view
from .fixtures import WIDGET_ID, execution, source

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright' / ROOT.name / 'a11y'
SHOTS = Path.home() / 'railway-data/ui-ux-v2/a11y'


@pytest.fixture(scope='module')
def a11y_app():
    assert (Path.home() / 'railway-data/README.md').is_file(), 'T9 must be mounted'
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT/'web/node_modules/.bin/esbuild'), 'web/src/shell/__tests__/a11y-harness.tsx',
        '--bundle', '--format=iife', '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile='+str(SCRATCH/'a11y.js')], cwd=ROOT, check=True, capture_output=True)
    fixtures = json.loads(subprocess.check_output(['node','--import','./web/node_modules/tsx/dist/loader.mjs',
        '--input-type=module','-e', "import {widget,source,answer} from './web/src/board/__tests__/fixtures.ts'; import {hungaryAnswer} from './web/src/conversation/__tests__/summary-fixture.ts'; console.log(JSON.stringify({widget:widget(),source,answer:answer(),gap:hungaryAnswer()}));"],cwd=ROOT,text=True))
    data=source()
    packet=compile_view('line',execution(data),data,widget_id=WIDGET_ID,version=1)
    widget=fixtures['widget']
    widget.update(widgetId=WIDGET_ID,cells=packet['cells'],renderTables=packet['render_tables'])
    widget['spec'].update(id=WIDGET_ID,title='Rail passenger traffic: Austria, 2010–2012',view=packet['view'])
    widget['spec']['sources'][0]['handle']='result1'
    widget['renderTables']['main'][0]['evidence_ids']=['ev1']
    evidence=fixtures['source']
    evidence.update(kind='table_cell',publisher='Eurostat',title='Rail passenger traffic',editionRef='2026')
    widget['cells'][0]['citations']=[dict(evidence_id='ev1',kind='table_cell',publisher='Eurostat',title=evidence['title'],
        edition='2026',known_from=evidence['knownFrom'],locator_summary='Austria 2010',open_route=evidence['publisherUrl'])]
    answer=fixtures['answer']
    answer.update(verdicts=[],limitations=[],widgetRefs=[dict(widgetId=WIDGET_ID,version=1)])
    answer['claims'][0].update(text='Austria in 2010: {v1}.',relation='observed',valueRefs=[dict(ref='v1',handle='result1',rowId='r0',column='value')])
    layout=dict(item_id=WIDGET_ID,widget_version=1,col=0,row=0,width=6,height=7,breakpoint='desktop')
    wire=dict(widget_id=WIDGET_ID,version=1,slot_id=widget['slotId'],state='ready',spec=widget['spec'],
        render_tables=widget['renderTables'],cells=widget['cells'],layout_hints=widget['spec']['layout_hints'],placement=dict(mode='append',anchor_widget_id=None),diagnostics=[])
    snapshot=dict(schema_version=1,report_version=1,layout=[layout],title='Rail passenger traffic',conversation_id='conversation',
        widgets=[wire],feedback=[],user_messages=[],cursors={'run':3},active_run_ids=[],undo_to=None,redo_to=None,
        parts=[dict(run_id='run',seq=i+1,part=dict(type='data-'+kind,id=kind,data=value),display=None)
            for i,(kind,value) in enumerate([('source',evidence),('widget',widget),('answer',answer)])])
    target=dict(run_id='run',evidence_id='ev1',edition_id='edition',reading_id='reading',fetch_id='fetch',artifact_sha='a'*64)
    capture=dict(publisher='Eurostat',title='Rail passenger traffic',requested_uri='https://example.org/rail',
        captured_at='2026-11-16T20:12:45Z',artifact_available=True,source_target=target,
        observation=dict(geo='AT',period_key='2010',value_num='100',unit='MIO_PKM',status='observed'))
    window=dict(schema_version=1,target=target,unavailable=None,window=dict(header=['geo','TIME_PERIOD','OBS_VALUE','OBS_FLAG','unit'],
        rows=[['AT','2010','100','p','MIO_PKM'],['AT','2011','200','unknown','UNKNOWN']],focus=dict(r=0,c=2),source_hash='a'*64,flags_legend={'p':'provisional'}))
    css_paths=['design/tokens.css','design/theme.css','design/components.css','design/shell.css','design/board.css','widgets/widgets.css',
        'board/tile.css','conversation/work.css','design/chips.css','design/brand.css','design/working-line.css','board/history.css',
        'design/toast.css','shell/sidebar.css','shell/report-header.css','design/motion-states.css','evidence/evidence-panel.css','shell/shortcuts.css','board/keyboard-layout.css']
    css='\n'.join((ROOT/'web/src'/path).read_text() for path in css_paths if (ROOT/'web/src'/path).is_file())
    html='<!doctype html><html lang="en"><head><title>Railway accessibility check</title><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body><div id="root"></div><script src="/a11y.js"></script></body></html>'
    with sync_playwright() as p:
        installed=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
        browser=p.chromium.launch(headless=True,executable_path=os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else p.chromium.executable_path))
        yield browser,fixtures,snapshot,wire,capture,window,html
        browser.close()


@pytest.fixture
def app_page(a11y_app):
    browser,fixtures,original,wire,capture,window,html=a11y_app
    snapshot=json.loads(json.dumps(original));saved=[];errors=[]
    page=browser.new_page(viewport={'width':1280,'height':800},reduced_motion='reduce')
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('console',lambda m:errors.append(m.text) if m.type=='error' else None)
    def route_request(route):
        path=urlsplit(route.request.url).path
        if path=='/a11y.js':route.fulfill(path=str(SCRATCH/'a11y.js'),content_type='application/javascript')
        elif path=='/api/configuration':route.fulfill(json={})
        elif path=='/api/capabilities':route.fulfill(json={'examples':['Compare Austria and Hungary rail passengers.']})
        elif path=='/api/reports':route.fulfill(json={'schema_version':1,'items':[],'next_cursor':None})
        elif path.endswith('/layout'):
            payload=route.request.post_data_json;saved.append(payload);snapshot.update(layout=payload['layout'],report_version=snapshot['report_version']+1)
            route.fulfill(json=snapshot)
        elif path.endswith('/versions'):route.fulfill(json={'schema_version':1,'head':snapshot['report_version'],'undo_to':None,'redo_to':None,'items':[
            {'version':snapshot['report_version'],'parent_version':None,'origin':'chat','actor':'assistant','note':'Added rail passenger traffic','created_at':'2026-11-16T20:12:00Z','item_count':1}]})
        elif path.startswith('/api/reports/a11y-fixture'):route.fulfill(json=snapshot)
        elif path=='/api/evidence/ev1':route.fulfill(json={'captures':[capture]})
        elif path.endswith('/window'):route.fulfill(json=window)
        elif path.startswith('/api/widgets/'):route.fulfill(json={'ok':True,'widget':wire,'interaction':{'version':1,'allowed_presets':['line'],'base_periods':[],
            'render_hash':'a'*64,'undo':{'call':{'eligible':False,'code':'NO_PREVIOUS_VERSION','dependencies':[]},'turn':{'eligible':False,'code':'NO_PREVIOUS_VERSION','dependencies':[]}}}})
        elif (path.startswith('/fonts/') or path.endswith('.svg')) and (ROOT/'web/public'/path.lstrip('/')).is_file():route.fulfill(path=str(ROOT/'web/public'/path.lstrip('/')))
        elif route.request.resource_type=='document':route.fulfill(body=html,content_type='text/html')
        else:errors.append('Unscripted request: '+route.request.method+' '+path);route.fulfill(status=404,json={})
    page.route('**/*',route_request)
    yield page,snapshot,saved,fixtures,errors
    page.close()


def test_p9_keyboard_save_cancel_shortcuts_and_focus(app_page):
    page,snapshot,saved,_,errors=app_page
    page.goto('https://a11y.test/r/a11y-fixture')
    handle=page.get_by_role('button',name='Move or resize Rail passenger traffic: Austria, 2010–2012',exact=True)
    expect(handle).to_be_visible();handle.focus()
    for key in ['Enter','ArrowRight','ArrowRight','Shift+ArrowDown','Enter']:page.keyboard.press(key)
    expect(page.locator('.save-state')).to_have_text('Saved')
    assert len(saved)==1
    assert saved[0]['layout'][0]['col']==2 and saved[0]['layout'][0]['height']==8
    expect(page.locator('.tile-layout-announcement')).to_contain_text('row 1, column 3')
    expect(page.locator('.tile-layout-announcement')).to_contain_text('height 8')
    for key in ['Enter','ArrowLeft','Escape']:page.keyboard.press(key)
    assert len(saved)==1
    page.keyboard.press('?');expect(page.get_by_role('dialog',name='Keyboard shortcuts')).to_be_visible()
    expect(page.get_by_role('dialog')).to_contain_text('Ctrl/⌘ Shift Z')
    page.keyboard.press('Escape');expect(handle).to_be_focused()
    page.get_by_role('button',name='Close conversation',exact=True).first.click()
    handle.focus();page.keyboard.press('/')
    expect(page.get_by_role('textbox',name='Ask a follow-up',exact=True)).to_be_focused()
    page.reload();expect(handle).to_be_visible()
    assert snapshot['layout'][0]['col']==2 and snapshot['layout'][0]['height']==8
    assert errors==[],errors


@pytest.mark.parametrize('theme',['light','dark'])
@pytest.mark.parametrize('surface',['start','report','evidence','gap-offers'])
def test_p9_axe_pages(app_page,theme,surface):
    page,snapshot,_,fixtures,errors=app_page
    if surface=='gap-offers':
        snapshot['parts']=[p for p in snapshot['parts'] if p['part']['type']!='data-answer']
        snapshot['parts'].append(dict(run_id='run',seq=4,part=dict(type='data-answer',id='gap-answer',data=fixtures['gap']),display=None))
    page.goto('https://a11y.test/' if surface=='start' else 'https://a11y.test/r/a11y-fixture')
    if surface=='start':expect(page.get_by_role('textbox',name='Ask a railway question')).to_be_visible()
    else:expect(page.locator('.vw-chart[data-ready=true]')).to_have_count(1)
    page.evaluate('theme=>window.a11yProof.theme(theme)',theme)
    if surface=='evidence':
        page.locator('.tile-provenance button').first.click()
        panel=page.get_by_role('region',name='Evidence',exact=True)
        panel.get_by_role('button',name='Open stored copy',exact=True).click()
        expect(panel.get_by_role('cell',name='million passenger-km',exact=True)).to_be_visible()
        expect(panel.get_by_role('cell',name='provisional',exact=True)).to_be_visible()
        expect(panel.get_by_role('cell',name='million passenger-km',exact=True)).to_have_attribute('title','MIO_PKM')
        expect(panel.get_by_role('cell',name='provisional',exact=True)).to_have_attribute('aria-description','Publisher code: p')
    if surface=='gap-offers':expect(page.get_by_role('group',name='Options for Hungary, 2015–2020')).to_be_visible()
    assert page.locator('[role=alert]').evaluate_all('(nodes)=>nodes.every(n=>n.textContent.trim())')
    axe=Path(os.environ.get('RAIL_AXE_SOURCE',str(ROOT/'web/node_modules/axe-core/axe.min.js')))
    assert axe.is_file(),'npm ci provides the pinned axe build; RAIL_AXE_SOURCE supports shared read-only node_modules'
    page.add_script_tag(path=str(axe))
    result=page.evaluate('async()=>{await document.fonts.ready;return await axe.run(document)}')
    (SCRATCH/f'axe-{surface}-{theme}.json').write_text(json.dumps(result,indent=2))
    page.screenshot(path=str(SHOTS/f'{surface}-{theme}-1280x800.png'))
    print(json.dumps({'surface':surface,'theme':theme,'axe':result['testEngine']['version'],'violations':len(result['violations']),'passes':len(result['passes']),'incomplete':[v['id'] for v in result['incomplete']],'screenshot':str(SHOTS/f'{surface}-{theme}-1280x800.png')}))
    assert result['violations']==[],json.dumps([{k:v[k] for k in ('id','help','nodes')} for v in result['violations']],indent=2)
    assert errors==[],errors
