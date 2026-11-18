// Offline real-component browser acceptance; no model, API or demo process.
const path = require('node:path');
const os = require('node:os');
const fs = require('node:fs/promises');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
async function main() {
  const root = path.resolve(__dirname, '../../..');
  const attempt = process.env.RAIL_SHELL_EVIDENCE, media = process.env.RAIL_SHELL_SCREENSHOTS;
  if (![attempt, media].every(value => value && path.isAbsolute(value))) throw Error('Set absolute RAIL_SHELL_EVIDENCE and RAIL_SHELL_SCREENSHOTS.');
  const scratch = path.join(os.homedir(), '.cache/agents/playwright/b-ux-shell');
  await Promise.all([fs.mkdir(scratch, {recursive:true}), fs.mkdir(media, {recursive:true})]);
  const bundle = path.join(scratch, 'shell.js');
  const build = spawnSync(path.join(root, 'web/node_modules/.bin/esbuild'), ['web/src/board/scroll-browser.tsx', '--bundle', '--format=iife', '--platform=browser', '--define:process.env.NODE_ENV="production"', '--outfile='+bundle], {cwd:root,stdio:'inherit'});
  assert.equal(build.status, 0);
  const libs = path.join(root, '.venv/lib');
  const python = (await fs.readdir(libs)).find(name => name.startsWith('python'));
  const { chromium } = require(path.join(libs, python, 'site-packages/playwright/driver/package'));
  let executablePath = process.env.RAIL_TEST_BROWSER_EXECUTABLE;
  if (!executablePath && process.platform === 'darwin') {
    const cache = path.join(os.homedir(), 'Library/Caches/ms-playwright');
    const names = (await fs.readdir(cache)).filter(name => /^chromium-\d+$/.test(name)).sort((a,b)=>Number(a.slice(9))-Number(b.slice(9)));
    executablePath = path.join(cache, names.at(-1), 'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing');
  }
  const browser = await chromium.launch({headless:true,executablePath});
  const results = [], failures = [];
  try {
    for (const viewport of [{width:1280,height:800}, {width:390,height:844}, {width:900,height:800}, {width:1440,height:900}]) {
      const context = await browser.newContext({viewport});
      const page = await context.newPage();
      const errors = [], external = [];
      page.on('pageerror', error => errors.push(String(error)));
      try {
        await page.route('**/*', async route => {
          const url = new URL(route.request().url());
          if (url.origin !== 'http://127.0.0.1:3496') { external.push(url.href); return route.abort(); }
          if (url.pathname === '/fixture') return route.fulfill({contentType:'text/html',body:'<!doctype html><html><head><meta charset="utf-8"></head><body><div id="root"></div></body></html>'});
          const file = path.join(root, 'web/public', url.pathname);
          try { return route.fulfill({path:file}); } catch { return route.abort(); }
        });
        await page.goto('http://127.0.0.1:3496/fixture');
        for (const file of ['tokens.css','components.css','shell.css','board.css','theme.css','brand.css','working-line.css']) {
          try { await page.addStyleTag({content:await fs.readFile(path.join(root,'web/src/design',file),'utf8')}); }
          catch (error) { if (error.code !== 'ENOENT') throw error; }
        }
        await page.addScriptTag({content:await fs.readFile(bundle,'utf8')});
        await page.locator('#widget-tile-3').waitFor();
        const board = page.locator('.board-region');
        const check = (name, value) => { assert.ok(value, name); results.push(`${viewport.width}: ${name}`); };
        await page.evaluate(() => document.fonts.ready);
        check('Archivo loads locally', await page.evaluate(() => [...document.fonts].some(font => font.family === 'Archivo' && font.status === 'loaded') && getComputedStyle(document.body).fontFamily.startsWith('Archivo')));
        check('brand SVGs load locally', await page.locator('.report-lockup, .rail-logo img').evaluateAll(images => images.length===2 && images.every(image=>image.complete && image.naturalWidth>0)));
        const metrics = await page.evaluate(() => {
          const shell = document.querySelector('.workspace-shell'), board = document.querySelector('.board-region');
          return {shell:shell.clientHeight, board:board.clientHeight, scroll:board.scrollHeight};
        });
        check('shell constrained to viewport', metrics.shell === viewport.height);
        check('board owns vertical overflow', metrics.scroll > metrics.board);
        await board.evaluate(el => { el.scrollTop = el.scrollHeight; });
        check('last widget bottom reachable', await page.locator('#widget-tile-3').evaluate(el => el.getBoundingClientRect().bottom <= innerHeight));
        check('outer shell never scrolls', await page.locator('.workspace-shell').evaluate(el => el.scrollTop === 0));
        const boardScroll = await board.evaluate(el => el.scrollTop);
        if (viewport.width < 900) await page.getByRole('button', {name:'Conversation',exact:true}).click();
        await page.locator('.conversation-history').evaluate(el => { el.scrollTop = el.scrollHeight; });
        check('history scrolls separately', await page.locator('.conversation-history').evaluate(el => el.scrollTop > 0));
        check('board stays still when history scrolls', await board.evaluate(el => el.scrollTop) === boardScroll);
        check('composer pinned inside viewport', await page.locator('.composer').evaluate(el => { const r=el.getBoundingClientRect(); return r.top>=0 && r.bottom<=innerHeight+1; }));
        if (viewport.width < 900) await page.locator('.dock-close').click();
        // Return to the top and drag the first widget down using edge auto-scroll.
        await board.evaluate(el => { el.scrollTop = 0; });
        const handle = await page.locator('#widget-tile-0 .tile-drag').boundingBox();
        await page.mouse.move(handle.x+10, handle.y+10); await page.mouse.down();
        const bounds = await board.boundingBox();
        await page.mouse.move(bounds.x+bounds.width/2, bounds.y+bounds.height-15, {steps:12});
        await page.locator('.board-end-drop').waitFor({timeout:2500});
        await page.waitForFunction(() => { const el=document.querySelector('.board-region'); return el.scrollTop > 200; }, {timeout:5000});
        check('edge drag scrolls without pointer movement', true);
        // The target is anchored to the saved end, not chased by the dragged item.
        await page.locator('.board-end-drop').scrollIntoViewIfNeeded();
        const zone = await page.locator('.board-end-drop').boundingBox();
        await page.screenshot({path:path.join(media,`shell-${viewport.width}-end-drop.png`)});
        await page.mouse.move(zone.x+zone.width/2, zone.y+Math.min(zone.height/2, 40)); await page.mouse.up();
        await page.waitForFunction(() => window.shellFixture.saves.length === 1);
        check('end drop is last and saves once', await page.evaluate(() => {
          const {store,saves}=window.shellFixture, layout=store.getState().layout, moved=layout.find(i=>i.item_id==='tile-0');
          return saves.length===1 && layout.filter(i=>i!==moved).every(i=>moved.row>=i.row+i.height);
        }));
        // Outside cancellation keeps DOM, edited input state and persistent geometry.
        await board.evaluate(el => { el.scrollTop=0; });
        await page.locator('#widget-tile-1').evaluate(el => { window.savedTile=el; window.savedGrid=el.parentElement; window.savedTransform=el.style.transform; window.savedLayout=JSON.stringify(window.shellFixture.store.getState().layout); });
        await page.getByRole('textbox',{name:'Draft tile-1'}).fill('kept after cancellation');
        const cancelHandle = await page.locator('#widget-tile-1 .tile-drag').boundingBox();
        await page.mouse.move(cancelHandle.x+10,cancelHandle.y+10); await page.mouse.down();
        await page.mouse.move(cancelHandle.x+40,cancelHandle.y+50,{steps:4});
        await page.mouse.move(4,4,{steps:6}); await page.mouse.up();
        await page.waitForTimeout(350);
        check('outside drop retains grid and view state', await page.evaluate(() => window.savedTile===document.querySelector('#widget-tile-1') && window.savedGrid===window.savedTile.parentElement && window.savedLayout===JSON.stringify(window.shellFixture.store.getState().layout)));
        check('cancelled tile returns to its original position', await page.evaluate(()=>window.savedTile.style.transform===window.savedTransform));
        check('draft survives outside drop', await page.getByRole('textbox',{name:'Draft tile-1'}).inputValue() === 'kept after cancellation');
        check('cancellation does not save', await page.evaluate(()=>window.shellFixture.saves.length)===1);
        // Grow a real tile past the fold using its south resize grip.
        await page.locator('#widget-tile-1').scrollIntoViewIfNeeded();
        const grip = await page.locator('#widget-tile-1 .tile-resize-s').boundingBox();
        await page.mouse.move(grip.x+grip.width/2,grip.y+grip.height/2); await page.mouse.down();
        const startScroll = await board.evaluate(el=>el.scrollTop);
        await page.mouse.move(grip.x+grip.width/2,bounds.y+bounds.height-10,{steps:10});
        await page.waitForFunction(start=>document.querySelector('.board-region').scrollTop>start+20,startScroll,{timeout:3000});
        check('resize edge also scrolls',true);
        await page.mouse.move(grip.x+grip.width/2,grip.y+1050,{steps:10}); await page.mouse.up();
        await page.waitForTimeout(350);
        check('a resized tile exceeds 1400px', await page.locator('#widget-tile-1').evaluate(el=>el.getBoundingClientRect().height>=1400));
        await page.locator('#widget-tile-1').evaluate(el=>el.scrollIntoView({block:'end'}));
        check('tall tile bottom remains reachable',await page.locator('#widget-tile-1').evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight+1));
        check('shell stays fixed after resize', await page.locator('.workspace-shell').evaluate(el=>el.scrollTop===0 && el.clientHeight===innerHeight));
        await page.waitForFunction(()=>window.shellFixture.saves.length===2);
        await page.screenshot({path:path.join(media,`shell-${viewport.width}-tall-bottom.png`)});
        // Reset only the synthetic fixture for the final overview captures.
        await page.evaluate(()=>{const {store}=window.shellFixture;store.setState({layout:store.getState().layout.map(item=>({...item,height:5}))});});
        await board.evaluate(el=>{el.scrollTop=0;});
        for (const theme of viewport.width===1280 ? ['light','dark'] : ['light']) {
          await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
          await page.waitForTimeout(300);
          await page.screenshot({path:path.join(media,`shell-${viewport.width}-${theme}.png`)});
        }
        if (viewport.width === 1280) {
          const steps = [{id:'lookup',label:'Found the annual table',status:'done'}, {id:'read',label:'Reading source values',status:'running'}, {id:'cite',label:'Checking citations',status:'pending'}];
          await page.evaluate(steps=>window.shellFixture.working(steps),steps);
          await page.locator('.working-line-runner').waitFor({state:'attached'});
          check('runner is bounded', await page.locator('.working-line-runner').evaluate(el => getComputedStyle(el).animationIterationCount==='1'));
          await page.waitForTimeout(1500);
          check('time does not complete a station or loop forever', await page.locator('.working-line').evaluate(el => el.querySelectorAll('[data-station][data-state=done]').length===1 && el.getAnimations({subtree:true}).every(a=>a.playState!=='running')));
          for (const theme of ['light','dark']) {
            await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
            await page.waitForTimeout(300);
            await page.screenshot({path:path.join(media,`working-line-${theme}.png`)});
          }
          await page.emulateMedia({reducedMotion:'reduce'});
          await page.evaluate(steps=>window.shellFixture.working(steps),steps);
          check('reduced motion removes runner and all movement', await page.locator('.working-line-runner').evaluate(el => getComputedStyle(el).display==='none' && getComputedStyle(el).animationName==='none'));
          await page.screenshot({path:path.join(media,'working-line-reduced.png')});
        }
        check('no script errors or external requests', errors.length===0 && external.length===0);
      } catch (error) {
        failures.push({viewport,error:String(error),errors});
        await page.screenshot({path:path.join(media,`shell-${viewport.width}-failure.png`)});
      } finally { await context.close(); }
    }
    const report = {browser:browser.version(),kind:'offline synthetic real-component acceptance',checks:results,failures};
    await fs.writeFile(path.join(attempt,'shell-browser.json'), JSON.stringify(report,null,2)+'\n');
    console.log(JSON.stringify(report,null,2)); assert.equal(failures.length,0);
  } finally { await browser.close(); }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
