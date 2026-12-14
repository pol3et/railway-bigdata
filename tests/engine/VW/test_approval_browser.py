"""Consent card shows exact country/period changes before any person acts."""
import json
import os
from pathlib import Path
import subprocess

from playwright.sync_api import expect, sync_playwright
from tests.engine.VW.test_motion_browser import ROOT, executable, all_css


def test_chart_scope_preview_and_explicit_human_decisions(tmp_path):
    bundle = tmp_path / 'approval.js'
    subprocess.run([str(ROOT/'web/node_modules/.bin/esbuild'),
        'web/src/conversation/__tests__/approval-browser.tsx','--bundle','--format=iife',
        '--platform=browser','--define:process.env.NODE_ENV="production"','--outfile='+str(bundle)],
        cwd=ROOT,check=True,capture_output=True)
    fixture = next(e['instance'] for e in json.loads((ROOT/'contracts/examples/manifest.json').read_text())['examples']
                   if e['name']=='approval-pending-synthetic')
    preview=fixture['preview']
    preview['before']['view']['preset']='line'
    preview['after']['view']['preset']='bar'
    preview['before_scope']=dict(series=['CZ','DE'],period_from='2015',period_to='2019')
    preview['after_scope']=dict(series=['CZ','AT'],period_from='2018',period_to='2018')
    for field in ('before','after'):
        preview[field]['view']['slots'].update(x='geo',series='geo',y='value',decimals=1)
    preview['before_rows']=[dict(row_id='before',values=dict(geo='DE',period='2018',value='98161'),cells={},evidence_ids=[])]
    preview['rows']=[dict(row_id='after',values=dict(geo='AT',period='2018',value='12765.25'),cells={},evidence_ids=[])]
    preview['row_count']=2
    shots=Path(os.environ.get('RAIL_VW_SCREENSHOTS',tmp_path))
    shots.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=executable(pw))
        for width in (390,1280):
            page=browser.new_page(viewport=dict(width=width,height=1000))
            page.set_content('<style>'+all_css()+'</style><div id="root"></div>')
            page.add_script_tag(path=str(bundle))
            page.evaluate('proposal => window.drawApproval(proposal)',fixture)
            before=page.locator('.approval-preview > div').nth(0)
            after=page.locator('.approval-preview > div').nth(1)
            expect(before).to_contain_text('line')
            expect(before).to_contain_text('CZ, DE')
            expect(before).to_contain_text('2015 to 2019')
            expect(after).to_contain_text('bar')
            expect(after).to_contain_text('CZ, AT')
            expect(after).to_contain_text('2018 to 2018')
            expect(after.get_by_role('cell',name='2018',exact=True)).to_be_visible()
            expect(after.get_by_role('cell',name='12,765.3',exact=True)).to_have_attribute('title','12765.25')
            assert page.evaluate('window.decisions')==[]
            page.get_by_role('button',name='Reject change',exact=True).click()
            assert page.evaluate('window.decisions')==['rejected']
            page.get_by_role('button',name='Accept change',exact=True).click()
            assert page.evaluate('window.decisions')==['rejected','accepted']
            page.screenshot(path=str(shots/f'chart-approval-{width}.png'),full_page=True)
            page.close()
        browser.close()
