async function checkBrowser(originalPage, root, attempt, media, bundlePath) {
  const fs = await import('node:fs/promises');
  const crypto = await import('node:crypto');
  const {default: assert} = await import('node:assert/strict');
  await fs.mkdir(media, {recursive:true});
  const context = await originalPage.context().browser().newContext({viewport:{width:1280,height:1000}, reducedMotion:'reduce'});
  const page = await context.newPage();
  const errors = [], posts = [], captures = [], checks = [];
  let data, fixture, child = 0, reject = false;
  page.on('pageerror', error => errors.push(String(error)));
  const html = '<!doctype html><html><head><meta charset="utf-8"></head><body><div id="root"></div></body></html>';
  try {
    await page.route('**/*', async route => {
      const url = new URL(route.request().url()), path = url.pathname;
      if (path === '/fixture') return route.fulfill({contentType:'text/html',body:html});
      if (path.startsWith('/api/reports/')) return route.fulfill({json:data});
      if (path === '/api/chat') {
        const body = route.request().postDataJSON(); posts.push(body);
        if (reject) return route.fulfill({status:409,json:{error:{code:'STALE_VERSION',message:'This answer has changed.',retryable:false}}});
        child++;
        data.user_messages.push({id:`message-${child}`,run_id:`child-${child}`,text:'EU members only',action:body.action,answer_to:null});
        return route.fulfill({status:200,headers:{'x-run-id':`child-${child}`},body:''});
      }
      if (path.endsWith('/display')) return route.fulfill({json:fixture.display});
      if (path.endsWith('/events')) {
        const run = path.split('/')[3];
        const parts = fixture.parts.filter(p => ['data-understood','data-answer','data-run'].includes(p.type)).map(p => ({...p,id:`${p.id.split(':')[0]}:${run}`,
          data: p.type === 'data-understood' ? {...p.data,text:'Rail passengers, EU members, 2010 to 2015, yearly.'} : p.data}));
        return route.fulfill({contentType:'text/event-stream',body:parts.map((p,i)=>`id: ${i+1}\ndata: ${JSON.stringify(p)}\n\n`).join('')+'data: [DONE]\n\n'});
      }
      if (path.startsWith('/api/evidence/')) return route.fulfill({json:{captures:[]}});
      return route.abort();
    });
    await page.goto('http://127.0.0.1:3495/fixture');
    for (const file of ['web/src/design/tokens.css','web/src/design/components.css','web/src/design/shell.css','web/src/widgets/widgets.css','web/src/conversation/agentic.css']) {
      const content = await fs.readFile(`${root}/${file}`,'utf8');
      await page.addStyleTag({content:content.replace("@import '../conversation/agentic.css';",'')});
    }
    await page.addStyleTag({content:'.b2-fixture{padding:24px;max-width:1300px;margin:auto}.b2-fixture>header{margin-bottom:20px}.b2-fixture h1{font-size:24px}.b2-fixture h2{font-size:16px}.b2-fixture-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px}.b2-fixture .conversation-dock{border:1px solid var(--hairline);border-radius:10px;max-height:none}.b2-fixture .conversation-history{overflow:visible}.b2-fixture-chart{min-width:0;background:var(--surface);padding:16px;border:1px solid var(--hairline);border-radius:10px}@media(max-width:700px){.b2-fixture{padding:12px}.b2-fixture-grid{grid-template-columns:minmax(0,1fr)}}'});
    await page.addScriptTag({content:await fs.readFile(bundlePath,'utf8')});
    fixture = await page.evaluate(()=>({parts:window.b2Fixture.parts,display:window.b2Fixture.display}));
    data = await page.evaluate(()=>window.b2Fixture.snapshot);
    await page.evaluate(()=>window.b2Fixture.start());
    await page.locator('.vw-chart[data-ready=true]').waitFor();
    async function check(name, predicate) {assert.ok(await predicate(),name);checks.push(name);}
    async function capture(name) {
      const path = `${media}/${name}.png`; await page.screenshot({path,fullPage:true});
      captures.push({path,sha256:crypto.createHash('sha256').update(await fs.readFile(path)).digest('hex')});
    }
    for (const theme of ['light','dark']) {
      await page.evaluate(theme=>window.b2Fixture.setTheme(theme),theme);
      await page.locator('.vw-chart[data-ready=true]').waitFor();
      await page.waitForFunction(()=>document.querySelector('.vw-chart svg')?.style.backgroundColor === getComputedStyle(document.querySelector('.vw-view')).backgroundColor);
      checks.push(`${theme}: SVG background follows theme tokens`);
      await check(`${theme}: reading/correction/assumption/suggestions`, async()=>await page.getByText('Understood as:',{exact:true}).count()===1 && await page.getByRole('button',{name:'Undo',exact:true}).count()===1 && await page.getByRole('button',{name:'Top 10 only',exact:true}).count()===1);
      await check(`${theme}: bar outline`,()=>page.locator('.vw-chart [data-focus=true]').evaluateAll(marks=>marks.some(mark=>mark.getAttribute('stroke-width')==='3')));
      await check(`${theme}: table focus`,async()=>await page.locator('tr[data-focus=true]').count()===2);
      await capture(`browser-${theme}`);
    }
    await page.getByRole('button',{name:'EU members only Use the held member countries',exact:true}).first().focus();
    await page.keyboard.press('Enter');
    await page.getByText('Rail passengers, EU members, 2010 to 2015, yearly.',{exact:false}).waitFor();
    assert.equal(posts.length,1); assert.equal(posts[0].message,null); assert.deepEqual(posts[0].selection,[]); assert.equal(posts[0].answer_to,null);
    assert.deepEqual(Object.keys(posts[0].action).sort(),['kind','patch_ref','stored_ask_ref']); checks.push('keyboard chip posts only a stored reference');
    await check('patched answer keeps parent',async()=>await page.locator('.answer-card').count()===2 && await page.getByText('Rail passengers, Hungary and Austria, 2010 to 2015, yearly.',{exact:false}).count()===1);
    reject=true;
    await page.getByRole('button',{name:'Top 10 only',exact:true}).click();
    await page.getByRole('alert').filter({hasText:'This answer has changed.'}).waitFor(); checks.push('stale message shown verbatim');
    await capture('browser-stale');
    await page.setViewportSize({width:390,height:844});
    await page.evaluate(()=>{window.b2Fixture.selectFocus();window.b2Fixture.longLabel();});
    await page.locator('.vw-chart[data-ready=true]').waitFor();
    await check('narrow long-label layout fits viewport',()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    await check('focus persists after resize/source selection',()=>page.locator('.vw-chart [data-focus=true]').evaluateAll(marks=>marks.some(mark=>mark.getAttribute('stroke-width')==='3')));
    await check('source selection does not remove focus',async()=>await page.locator('.vw-chart [data-focus=true].vw-selected-mark').count()===1);
    await capture('browser-narrow');
    assert.deepEqual(errors,[]); checks.push('no page errors');
    await fs.writeFile(`${attempt}/actions.json`,JSON.stringify(posts,null,2)+'\n');
    await fs.writeFile(`${attempt}/screenshots.json`,JSON.stringify(captures,null,2)+'\n');
    await fs.writeFile(`${attempt}/system-browser.json`,JSON.stringify({kind:'offline fixture browser; not real-stack or ledger proof',browser:await context.browser().version(),checks,errors},null,2)+'\n');
    return {checks,captures,errors};
  } catch (error) {
    await fs.writeFile(`${attempt}/browser-failure.txt`,String(error)+'\n');
    await page.screenshot({path:`${media}/browser-failure.png`,fullPage:true});
    await fs.writeFile(`${attempt}/overflow.json`,JSON.stringify(await page.evaluate(()=>[...document.querySelectorAll('*')].filter(el=>el.getBoundingClientRect().right>innerWidth+1).slice(0,20).map(el=>({tag:el.tagName,cls:el.className,width:el.getBoundingClientRect().width,text:el.textContent.slice(0,120)}))),null,2));
    throw error;
  } finally {await context.close();}
}

const path = require('node:path');
const os = require('node:os');
const fs = require('node:fs/promises');
const {spawnSync} = require('node:child_process');
async function main() {
  const root = path.resolve(__dirname, '../../..');
  const attempt = process.env.RAIL_B2_EVIDENCE;
  const media = process.env.RAIL_B2_SCREENSHOTS;
  if (!attempt || !media || !path.isAbsolute(attempt) || !path.isAbsolute(media)) throw new Error('Set absolute RAIL_B2_EVIDENCE and RAIL_B2_SCREENSHOTS paths.');
  await fs.mkdir(attempt, {recursive:true});
  const scratch = path.join(os.homedir(), '.cache/agents/playwright/b-ag2-web');
  await fs.mkdir(scratch, {recursive:true});
  const bundlePath = path.join(scratch, 'browser.js');
  const build = spawnSync(path.join(root, 'web/node_modules/.bin/esbuild'), [
    'web/src/stream/agentic-browser.tsx', '--bundle', '--format=iife', '--platform=browser',
    '--define:process.env.NODE_ENV="production"', '--outfile=' + bundlePath
  ], {cwd:root,stdio:'inherit'});
  if (build.status !== 0) throw new Error('Fixture bundle failed');
  // Reuse the already-installed test driver; never install a private dependency.
  const libraries = path.join(root, '.venv/lib');
  const python = (await fs.readdir(libraries)).find(name => name.startsWith('python'));
  const {chromium} = require(path.join(libraries, python, 'site-packages/playwright/driver/package'));
  let executablePath = process.env.RAIL_TEST_BROWSER_EXECUTABLE;
  if (!executablePath && process.platform === 'darwin') {
    const cache = path.join(os.homedir(), 'Library/Caches/ms-playwright');
    const names = (await fs.readdir(cache)).filter(name => /^chromium-\d+$/.test(name)).sort((a,b)=>Number(a.slice(9))-Number(b.slice(9)));
    if (names.length) executablePath = path.join(cache, names.at(-1), 'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing');
  }
  const browser = await chromium.launch({headless:true,executablePath});
  try {console.log(JSON.stringify(await checkBrowser(await browser.newPage(),root,attempt,media,bundlePath),null,2));}
  finally {await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});

