"""Real retained-document/browser acceptance with an explicitly scripted model."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode
from playwright.async_api import async_playwright, expect


async def main():
    p=argparse.ArgumentParser();p.add_argument('--base-url',required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--media',type=Path,required=True);p.add_argument('--case',choices=['normal','reopen','missing','cancel'],default='normal')
    a=p.parse_args();a.media.mkdir(parents=True,exist_ok=True);errors=[];checks=[];images=[];snapshots=[];entries=[]
    saved_path=a.output/'journey.json';saved=json.loads(saved_path.read_text()) if saved_path.exists() else None
    def write(name,value): (a.output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True,executable_path='/root/.cache/ms-playwright/chromium-1255/chrome-linux-arm64/chrome',
            args=['--no-sandbox','--unsafely-treat-insecure-origin-as-secure='+a.base_url])
        page=await browser.new_page(viewport=dict(width=1440,height=1000));page.on('pageerror',lambda e:errors.append(str(e)))
        async def screenshot(name):
            path=a.media/(a.case+'-'+name+'.png');await page.screenshot(path=str(path),full_page=True)
            images.append(dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        async def snapshot():
            response=await page.request.get(a.base_url+'/api/reports/'+page.url.rsplit('/',1)[-1]);assert response.ok,await response.text()
            value=await response.json();snapshots.append(value);return value
        async def inspect():
            print('Inspecting saved citation',flush=True)
            async with page.expect_response(lambda r:'/api/evidence/' in r.url) as waiting:
                await page.locator('.value-chip').first.click()
            response=await waiting.value;assert response.ok,await response.text()
            value=await response.json();assert value['documents'],value
            entry=value['documents'][0];entries.append(entry);target=entry['target'];resolution=entry['resolution']
            assert resolution['source']['publisher_label']=='Austrian Court of Audit',resolution['source']
            panel=page.get_by_role('dialog',name='Evidence inspector');await panel.wait_for()
            assert resolution['quote_exact'] in await panel.inner_text()
            assert await panel.get_by_role('link',name='At publisher').count()>=1
            async with page.expect_response(lambda r:'/pages/' in r.url) as waiting:
                await panel.get_by_role('button',name='Open stored page').first.click()
            response=await waiting.value
            print('Page response '+str(response.status),flush=True)
            if a.case=='missing':
                assert response.status==404,await response.text()
                await page.get_by_text('Stored page unavailable. The saved quotation and publisher link remain available.').last.wait_for()
            else:
                assert response.ok,await response.text()
                assert response.headers['content-type']=='image/png'
                image=page.get_by_role('img',name='Stored report page '+str(resolution['viewer_payload']['locator']['page']))
                await image.wait_for();await page.wait_for_function("Array.from(document.images).filter(i=>i.alt.startsWith('Stored report')).every(i=>i.complete&&i.naturalWidth>0)")
                assert await page.get_by_label('Highlighted passage').count()>0
                assert hashlib.sha256(await response.body()).hexdigest()==resolution['viewer_payload']['image_sha_view']
            await screenshot('page');await page.get_by_role('button',name='Close stored page').click()
            await expect(panel.get_by_role('button',name='Open stored page').first).to_be_focused()
            query=urlencode(target);cell=f"{target['passage_id']}:{target['start']}:{target['end']}"
            lineage=await page.request.get(a.base_url+'/api/lineage/'+cell+'?'+query);assert lineage.ok,await lineage.text()
            line=await lineage.json();assert line['window']['text']==resolution['quote_exact']
            assert line['original_sha']==resolution['artifact_sha'];write('lineage.json',line)
            await page.get_by_role('button',name='Close evidence inspector').click()
            return entry
        try:
            if a.case=='cancel':
                await page.goto(a.base_url);await page.get_by_label('Ask a railway question').fill('Quote the stored audit document about cost overruns.')
                await page.get_by_role('button',name='Start report').click();await page.wait_for_url('**/r/**')
                await page.get_by_role('button',name='Stop',exact=True).click()
                await page.locator('.run-status').filter(has_text='cancelled').last.wait_for(timeout=30000)
                before=await snapshot();await asyncio.sleep(3);after=await snapshot()
                assert before['parts']==after['parts'];assert not any(p['part']['type']=='data-widget' for p in after['parts'])
                checks.append('cancelled without late widgets');await screenshot('cancelled')
                return
            elif a.case=='normal':
                config=await (await page.request.get(a.base_url+'/api/configuration')).json()
                assert config['model']=='scripted-test' and config['model_notice']
                await page.goto(a.base_url);await page.get_by_label('Ask a railway question').fill('Where does the stored audit explain cost overruns? Quote the report and show its passage table.')
                await page.get_by_role('button',name='Start report').click();await page.wait_for_url('**/r/**')
                await page.locator('.run-status').filter(has_text='completed').last.wait_for(timeout=90000)
                await page.locator('.value-chip').first.wait_for();snap=await snapshot();original=await inspect()
                saved=dict(url=page.url,target=original,parts=snap['parts']);write('journey.json',saved);checks.append('ask,read,table,quote,page,lineage')
                await page.reload();await page.locator('.value-chip').first.wait_for();assert await inspect()==original
                assert (await snapshot())['parts']==saved['parts'];checks.append('reload')
            else:
                assert saved is not None;await page.goto(saved['url']);await page.locator('.value-chip').first.wait_for()
                assert await inspect()==saved['target'];assert (await snapshot())['parts']==saved['parts'];checks.append(a.case)
            await page.set_viewport_size(dict(width=390,height=900));await page.locator('.value-chip').first.click()
            await page.get_by_role('dialog',name='Evidence inspector').wait_for();await screenshot('mobile')
            assert await page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
            assert not errors,errors;checks.append('mobile')
        finally:
            await screenshot('last');write(a.case+'-checks.json',dict(scripted=True,real_model_calls=False,checks=checks,errors=errors,screenshots=images))
            write(a.case+'-snapshots.json',snapshots);write(a.case+'-targets.json',entries)
            (a.output/(a.case+'-last.txt')).write_text(await page.locator('body').inner_text())
            await browser.close()
    print(json.dumps(dict(case=a.case,checks=checks)))


if __name__=='__main__':asyncio.run(main())
