"""Reinspect saved citations after a measurement fix, without another model call.

Original rows stay immutable. The supplemental rows retain the original answer
and latency and identify their source run; they only replace citation inspection.
"""
import asyncio
import json
from pathlib import Path
import subprocess
from uuid import UUID
from copy import deepcopy

from playwright.async_api import async_playwright
from rules import judge
from run_live import Live,parser,ledger
from run_support import current_turn,approval_matches,published_preview_matches,document_matches


async def run(args,source):
    runner=Live(args)
    original=[json.loads(line) for line in source.read_text().splitlines()]
    before=ledger(args.lane)
    async with async_playwright() as pw:
        paths=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        options=dict(headless=True)
        if paths:options['executable_path']=str(paths[-1])
        browser=await pw.chromium.launch(**options);page=await runner.page(browser)
        config=await (await page.request.get(args.url+'/api/configuration')).json()
        runner.model=config['model']
        if runner.model=='scripted-test' or args.profile=='scripted':raise ValueError('Use the matching live stack')
        for row in original:
            if row.get('correct'):continue
            if args.documents:
                if row['expected']['rule'] not in ('document','scripted_document'):continue
            elif args.approval_projection:
                if not row.get('approval') or row['approval']['preview_matches'] or row['approval']['decision']!='accepted':continue
            elif not any(c.get('error')=='Numeric row has no source button' for c in row.get('cited_sources',[])):continue
            snapshot=json.loads((source.parent/(row['id']+'-snapshot.json')).read_text())
            query="SELECT report_id::text FROM conv.conversation WHERE id='"+str(UUID(snapshot['conversation_id']))+"'::uuid"
            report=subprocess.check_output(['docker','exec',args.lane+'-database-1','psql','-U','rail_migrator','-d','railway','-At','-c',query],text=True).strip()
            await page.goto(args.url+'/r/'+str(UUID(report)),wait_until='domcontentloaded')
            turn=page.locator('#turn-'+row['run_id']);await turn.wait_for(timeout=20000)
            if args.approval_projection:
                approval=deepcopy(row['approval'])
                preview=approval['receipt']['preview'];widget=approval['widget']
                old=None
                if approval['before_version'] is not None:
                    old=(await runner.widget_read(page,snapshot,widget['widget_id'],approval['before_version']))['widget']
                matched=approval_matches(old,widget,preview) if old else published_preview_matches(widget,preview['after'],preview['rows'])
                approval['preview_matches']=matched
                version_ok=(approval['report_after_version']>approval['report_before_version'] if approval['decision']=='accepted' else approval['report_after_version']==approval['report_before_version'])
                approval['correct']=all([matched,version_ok,approval['direct_apply_status']==409,
                    approval['unchanged_before_decision'],approval['preview_ui_checked'],approval['receipt']['status']==approval['decision']])
                selected=json.loads((source.parent/(row['id']+'-current-turn.json')).read_text())
                if row['expected']['rule']=='approval_index':
                    selections=row['submitted_selections'][-1]
                    valid=bool(row.get('index_source_arithmetic') and len(selections)==1 and selections[0].get('kind')=='widget')
                    rule=['Original source arithmetic and whole-widget selection retained']
                else:valid,rule=judge(row['expected'],row['answer']+'\n'+'\n'.join(row.get('board_text',[])),selected,row['cited_sources'])
                valid=valid and approval['correct'] and row.get('terminal_status') not in ('failed','cancelled')
                runner.write(row['id']+'-projection-check.json',dict(before=old,after=widget,preview=preview,matched=matched))
                result=dict(row,correct=valid,approval=approval,rule=rule+['Same row IDs, values, cells, citations and declared view; renderer order excluded'],
                    original_result=str(source),supplemental=True,model_calls=[],cost_micro_usd=0)
                if row.get('reference'):result['reference_correct']=valid
                runner.record(result)
                continue
            selected=current_turn(await runner.snapshot(page),row['run_id'])
            citations=await runner.inspect(page,turn,selected,row['id']+'-reinspect')
            rendered=await runner.rendered(page,selected)
            correct,rule=judge(row['expected'],row['answer']+'\n'+'\n'.join(rendered),selected,citations)
            if row['expected']['rule']=='scripted_document':
                correct=any(document_matches(row['expected'],c) for c in citations)
                rule=['Frozen original PDF, page and quotation oracle checked through saved widget sources']
            if row.get('terminal_status') in ('failed','refused','cancelled'):correct=False
            screenshot=str(args.out/(row['id']+'.png'));await page.screenshot(path=screenshot,full_page=True)
            result=dict(row,correct=correct,rule=rule,cited_sources=citations,screenshot=screenshot,
                original_result=str(source),supplemental=True,model_calls=[],cost_micro_usd=0)
            runner.record(result)
        await browser.close()
    after=ledger(args.lane)
    runner.write('no-new-model-calls.json',dict(unchanged=before==after,before=len(before),after=len(after)))


if __name__=='__main__':
    p=parser();p.add_argument('--source',type=Path,required=True);p.add_argument('--approval-projection',action='store_true');p.add_argument('--documents',action='store_true');args=p.parse_args()
    asyncio.run(run(args,args.source))
