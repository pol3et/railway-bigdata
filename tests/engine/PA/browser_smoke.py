"""Scripted P7 proof through the real report, tool, decision and history paths."""
import argparse
import asyncio
import html
import json
from pathlib import Path

from playwright.async_api import async_playwright


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://localhost:3221')
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    if args.base_url != 'http://localhost:3221':
        raise ValueError('This driver is restricted to the approval lane')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    errors, evidence = [], {}
    async with async_playwright() as pw:
        executables = sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        browser = await pw.chromium.launch(headless=True, executable_path=str(executables[-1]))
        page = await browser.new_page(viewport=dict(width=1500, height=1100))
        page.on('pageerror', lambda error: errors.append(str(error)))
        async def snapshot(report_id):
            return await (await page.request.get(args.base_url + '/api/reports/' + report_id)).json()
        async def proposal(report_id):
            await page.get_by_role('button', name='Accept change', exact=True).wait_for(timeout=45000)
            rows = await (await page.request.get(args.base_url + '/api/reports/' + report_id + '/approvals')).json()
            return next(p for p in rows['items'] if p['status'] == 'pending')
        async def ask_edit():
            tile = page.locator('.tile').first
            await tile.get_by_role('button', name='Widget menu', exact=True).click()
            await tile.get_by_role('button', name='Ask about this widget', exact=True).click()
            await page.get_by_label('Ask a follow-up').fill('Index this chart to 2010.')
            await page.get_by_role('button', name='Send question').click()
        async def start_report():
            await page.goto(args.base_url)
            await page.get_by_label('Ask a railway question').fill('Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014; show both series.')
            await page.get_by_role('button', name='Start report').click()
            await page.wait_for_url('**/r/**', timeout=60000)
            report_id = page.url.rsplit('/', 1)[-1]
            # Successful turns omit the redundant status line. Once a chart
            # arrives, wait for the real producer's Stop control to disappear.
            await page.locator('.tile-title').first.wait_for(timeout=60000)
            await page.get_by_role('button', name='Stop', exact=True).wait_for(state='hidden', timeout=60000)
            initial = await snapshot(report_id)
            assert initial['widgets']
            assert any(p['part']['type'] == 'data-run' and p['part']['data']['status'] in ('completed', 'partial')
                       for p in initial['parts']), 'The report has no successful persisted terminal'
            return report_id
        try:
            report_id = await start_report()
            evidence['report_id'] = report_id
            before = await snapshot(report_id)
            evidence['initial'] = before
            await ask_edit()
            pending = await proposal(report_id)
            evidence['pending'] = pending
            assert (await snapshot(report_id))['widgets'] == before['widgets']
            await page.get_by_role('heading', name='Before', exact=True).wait_for()
            await page.get_by_role('heading', name='After acceptance', exact=True).wait_for()
            await page.screenshot(path=str(args.output_dir / 'approval-card.png'), full_page=True)
            refused = await page.request.post(args.base_url + '/api/approvals/' + pending['id'] + '/execute', headers={'origin': args.base_url})
            refusal = await refused.json()
            assert refused.status == 409 and refusal['code'] == 'APPROVAL_REQUIRED', refusal
            evidence['direct_api_refusal'] = dict(status=refused.status, body=refusal)
            refusal_page = await browser.new_page(viewport=dict(width=1100, height=600))
            await refusal_page.set_content('<h1>Direct API execution refused</h1><p>POST /api/approvals/{id}/execute · HTTP 409</p><pre style="white-space:pre-wrap">' + html.escape(json.dumps(refusal, indent=2)) + '</pre>')
            await refusal_page.screenshot(path=str(args.output_dir / 'approval-refusal.png'))
            await refusal_page.close()
            await page.get_by_role('button', name='Accept change', exact=True).click()
            await page.get_by_role('button', name='History: version 2 actions', exact=True).first.wait_for(timeout=30000)
            accepted = await snapshot(report_id)
            evidence['accepted'] = accepted
            assert accepted['widgets'][0]['version'] == 2
            await page.locator('.tile').first.locator('.tile-body svg').first.wait_for()
            await page.screenshot(path=str(args.output_dir / 'approval-accepted.png'), full_page=True)
            evidence['accepted_decision'] = await (await page.request.get(args.base_url + '/api/reports/' + report_id + '/approvals')).json()
            report_id = await start_report()
            before_reject = await snapshot(report_id)
            evidence['reject_report_id'] = report_id
            evidence['before_reject'] = before_reject
            await ask_edit()
            rejected = await proposal(report_id)
            await page.get_by_role('button', name='Reject change', exact=True).click()
            await page.get_by_role('button', name='Accept change', exact=True).wait_for(state='hidden')
            assert (await snapshot(report_id))['widgets'] == before_reject['widgets']
            await page.reload()
            assert (await snapshot(report_id))['widgets'] == before_reject['widgets']
            records = await (await page.request.get(args.base_url + '/api/reports/' + report_id + '/approvals')).json()
            evidence['decisions'] = records
            assert next(p for p in records['items'] if p['id'] == rejected['id'])['status'] == 'rejected'
            await page.get_by_role('button', name='History: version 1 actions', exact=True).first.wait_for()
            await page.locator('.tile').first.locator('.tile-body svg').first.wait_for()
            await page.screenshot(path=str(args.output_dir / 'approval-rejected.png'), full_page=True)
            assert not errors, errors
            evidence['result'] = 'passed'
        finally:
            evidence['browser_errors'] = errors
            if evidence.get('result') != 'passed':
                evidence['failure_url'] = page.url
                evidence['failure_text'] = await page.locator('body').inner_text()
                await page.screenshot(path=str(args.output_dir / 'browser-failure.png'), full_page=True)
            (args.output_dir / 'browser-proof.json').write_text(json.dumps(evidence, indent=2))
            await browser.close()
    print('P7 scripted browser proof passed: preview, refusal, accept, reject, reload')


if __name__ == '__main__':
    asyncio.run(main())
