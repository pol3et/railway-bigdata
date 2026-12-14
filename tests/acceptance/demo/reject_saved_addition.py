"""Exercise rejection of a live, source-checked addition to a saved report."""
import asyncio
from datetime import UTC,datetime
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import time
from uuid import UUID

from playwright.async_api import async_playwright
from rules import walk
from run_live import Live,parser,ledger


async def run(args):
    runner=Live(args)
    if args.profile=='scripted':raise ValueError('Use the hosted live QA stack')
    snapshot=json.loads(args.source_snapshot.read_text())
    query="SELECT report_id::text FROM conv.conversation WHERE id='"+str(UUID(snapshot['conversation_id']))+"'::uuid"
    report=subprocess.check_output(['docker','exec',args.lane+'-database-1','psql','-U','rail_migrator','-d','railway','-At','-c',query],text=True).strip()
    cell=next(c for q in runner.questions['questions'] for c in q['expected'].get('cells',[]) if c['geo']=='AT' and c['period']=='2017' and c['unit']=='MIO_PKM')
    async with async_playwright() as pw:
        paths=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        options=dict(headless=True)
        if paths:options['executable_path']=str(paths[-1])
        browser=await pw.chromium.launch(**options);page=await runner.page(browser)
        config=await (await page.request.get(args.url+'/api/configuration')).json();runner.model=config['model']
        if runner.model=='scripted-test':raise ValueError('Configured model is scripted')
        await page.goto(args.url+'/r/'+str(UUID(report)),wait_until='domcontentloaded')
        await page.locator('#followup').wait_for(timeout=20000)
        await runner.budget(page)
        count=await page.locator('.conversation-turn').count();before=await runner.snapshot(page)
        calls0=ledger(args.lane);started=time.monotonic()
        question="Add a new bar chart of Austria's annual Eurostat rail passenger-km in 2017, in million passenger-km. Keep the existing chart."
        if args.resume_run:
            rid=str(UUID(args.resume_run));turn=page.locator('#turn-'+rid)
        else:
            await page.locator('#followup').fill(question)
            await page.get_by_role('button',name='Send question',exact=True).click()
            turn=page.locator('.conversation-turn').nth(count)
        await turn.wait_for(timeout=20000)
        await turn.locator('.answer-actions, .run-status, .question-card').first.wait_for(timeout=args.turn_timeout*1000)
        await page.get_by_role('button',name='Stop',exact=True).wait_for(state='hidden',timeout=args.turn_timeout*1000)
        latency=round(time.monotonic()-started,3);rid=(await turn.get_attribute('id'))[5:]
        resume_seconds=latency if args.resume_run else None
        if args.resume_run:
            query="SELECT EXTRACT(EPOCH FROM (finished_at-started_at)) FROM conv.agent_run WHERE id='"+str(UUID(rid))+"'::uuid"
            latency=float(subprocess.check_output(['docker','exec',args.lane+'-database-1','psql','-U','rail_migrator','-d','railway','-At','-c',query],text=True))
        # The same visible approval card and direct-apply guard as the main QA.
        proposals=await (await page.request.get(args.url+'/api/reports/'+report+'/approvals')).json()
        pending=any(p['status']=='pending' for p in proposals['items'])
        approval=await runner.approve(page,await runner.snapshot(page),'reject-addition','rejected') if pending else None
        rows=approval['receipt']['preview']['rows'] if approval else []
        value_match=any(r['values'].get('geo')==cell['geo'] and str(r['values'].get('period'))==cell['period'] and Decimal(str(r['values'].get('value','NaN')))==Decimal(cell['value']) for r in rows)
        units=any(n.get('unit')==cell['unit'] or n.get('unit_code')==cell['unit'] for n in walk(approval['receipt']['preview']['after'])) if approval else False
        after=await runner.snapshot(page);runner.write('reject-before.json',before);runner.write('reject-after.json',after)
        calls=[c for c in ledger(args.lane) if c.get('agent_run_id')==rid]
        screenshot=str(args.out/'reject-addition.png');await page.screenshot(path=screenshot,full_page=True)
        runner.record(dict(id='reject-addition',journeys=['J5'],question=question,expected=dict(rule='reject_source_checked_addition',cell=cell),
            at=datetime.now(UTC).isoformat(),run_id=rid,latency_s=latency,resume_seconds=resume_seconds,latency_basis='server run timestamps' if args.resume_run else 'client submission to terminal',correct=bool(approval and approval['correct'] and value_match and units),
            approval=approval,preview_source_value_match=value_match,preview_unit_match=units,answer=await turn.inner_text(),
            rule=['Reject through UI; source value/unit, direct apply 409, unchanged report/widget versions and saved board checked'],
            screenshot=screenshot,model_calls=calls,cost_micro_usd=sum(c['cost_micro_usd'] for c in calls),cited_sources=[],console_errors=runner.errors,http_5xx=runner.http_errors))
        await browser.close()
    runner.write('ledger.json',ledger(args.lane))
    if args.resume_run:runner.write('no-new-model-calls.json',dict(unchanged=calls0==ledger(args.lane),before=len(calls0),after=len(ledger(args.lane))))
    runner.write('browser-errors.json',dict(console_errors=runner.errors,http_5xx=runner.http_errors))
    runner.save_api_log()


if __name__=='__main__':
    p=parser();p.add_argument('--source-snapshot',type=Path,required=True);p.add_argument('--resume-run');args=p.parse_args()
    asyncio.run(run(args))
