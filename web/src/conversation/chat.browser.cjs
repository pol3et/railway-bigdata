const fs=require('node:fs/promises');
const path=require('node:path');
const os=require('node:os');
const http=require('node:http');
const assert=require('node:assert/strict');
const {spawnSync,execFileSync}=require('node:child_process');
async function main(){
 const root=path.resolve(__dirname,'../../..'),attempt=process.env.RAIL_CHAT_EVIDENCE,media=process.env.RAIL_CHAT_SCREENSHOTS;
 if(!attempt||!media||!path.isAbsolute(attempt)||!path.isAbsolute(media))throw Error('Set absolute RAIL_CHAT_EVIDENCE and RAIL_CHAT_SCREENSHOTS.');
 await fs.access(path.join(os.homedir(),'railway-data/README.md'));await fs.mkdir(media,{recursive:true});
 const scratch=path.join(os.homedir(),'.cache/agents/playwright/b-ux-chat');await fs.mkdir(scratch,{recursive:true});
 const bundle=path.join(scratch,'chat.js');
 const build=spawnSync(path.join(root,'web/node_modules/.bin/esbuild'),['web/src/conversation/chat-browser.tsx','--bundle','--format=iife','--platform=browser','--define:process.env.NODE_ENV="production"','--outfile='+bundle],{cwd:root,stdio:'inherit'});assert.equal(build.status,0);
 const fixture=JSON.parse(execFileSync('node',['--import','./web/node_modules/tsx/dist/loader.mjs','--input-type=module','-e','import {chatFixture} from "./web/src/conversation/__tests__/fixture.ts"; console.log(JSON.stringify(chatFixture()));'],{cwd:root,encoding:'utf8'}));
 const timers=new Set(),server=http.createServer(async(req,res)=>{
   if(req.url==='/events'){res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-cache'});let i=0;
     const send=()=>{const p=fixture.parts[i];res.write(`id: ${++i}\ndata: ${JSON.stringify(p)}\n\n`);if(i===fixture.parts.length){res.end('data: [DONE]\n\n');return;}
       const delay=fixture.parts[i].type==='data-answer'?1500:30;const timer=setTimeout(()=>{timers.delete(timer);send();},delay);timers.add(timer);};send();return;}
   res.writeHead(200,{'Content-Type':'text/html'});res.end('<!doctype html><html><head><meta charset="utf-8"></head><body><div id="root"></div></body></html>');
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const libs=path.join(root,'.venv/lib'),python=(await fs.readdir(libs)).find(n=>n.startsWith('python'));
 const {chromium}=require(path.join(libs,python,'site-packages/playwright/driver/package'));
 let executablePath=process.env.RAIL_TEST_BROWSER_EXECUTABLE;
 if(!executablePath&&process.platform==='darwin'){const cache=path.join(os.homedir(),'Library/Caches/ms-playwright'),versions=(await fs.readdir(cache)).filter(n=>/^chromium-\d+$/.test(n)).sort((a,b)=>Number(a.slice(9))-Number(b.slice(9)));if(versions.length)executablePath=path.join(cache,versions.at(-1),'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing');}
 const browser=await chromium.launch({headless:true,executablePath}),context=await browser.newContext({viewport:{width:1280,height:800}}),page=await context.newPage();
 const errors=[],checks=[],screenshots=[];page.on('pageerror',e=>errors.push(String(e)));
 async function capture(name){const p=path.join(media,name+'.png');await page.screenshot({path:p});screenshots.push(p);}
 try{
   await page.goto(`http://127.0.0.1:${server.address().port}/fixture`);
   for(const file of ['design/tokens.css','design/components.css','design/shell.css','conversation/agentic.css','conversation/work.css','design/chips.css'])await page.addStyleTag({content:(await fs.readFile(path.join(root,'web/src',file),'utf8')).replace("@import '../conversation/agentic.css';",'')});
   // The real shell constrains .dock-slot > .conversation-dock to min-width:0.
   await page.addStyleTag({content:'.chat-proof{height:100dvh;max-width:680px;margin:auto;display:grid;grid-template-rows:auto minmax(0,1fr);border-inline:1px solid var(--hairline)}.chat-proof>header{padding:20px 24px;border-bottom:1px solid var(--hairline)}.chat-proof h1{font-size:20px}.chat-proof>header p{font-size:12px;color:var(--ink-3);margin-top:4px}.chat-proof .conversation-dock{border:0;min-width:0}.chat-proof .dock-header{display:none}'});
   await page.addScriptTag({path:bundle});await page.evaluate(()=>{window.streamDone=window.chatProof.start();});
   const trigger=page.locator('.work-trigger');await trigger.waitFor();assert.equal(await trigger.getAttribute('aria-expanded'),'true');checks.push('Scripted SSE opens the work block');await capture('running-light-desktop');
   const field=page.getByRole('textbox',{name:'Ask a follow-up'}),draft=Array.from({length:10},(_,i)=>`Draft line ${i+1}`).join('\n'),singleHeight=await field.evaluate(e=>e.clientHeight);
   await field.fill(draft);const grown=await field.evaluate(e=>({height:e.clientHeight,scroll:e.scrollHeight,overflow:e.style.overflowY}));assert.ok(grown.height>singleHeight&&grown.height<=190&&grown.scroll>grown.height);assert.equal(grown.overflow,'auto');
   await page.getByRole('button',{name:'Stop',exact:true}).click();assert.equal(await field.inputValue(),draft);assert.deepEqual(await page.evaluate(()=>window.chatProof.stopped),['run']);await field.fill('');checks.push('Composer grows to eight rows and Stop retains the draft');
   await page.evaluate(()=>window.streamDone);await page.waitForFunction(()=>document.querySelector('.work-trigger')?.getAttribute('aria-expanded')==='false');checks.push('Answer collapses work');
   for(const [width,height,size] of [[1280,800,'desktop'],[390,844,'mobile']])for(const theme of ['light','dark']){
     await page.setViewportSize({width,height});await page.evaluate(t=>{window.chatProof.theme(t);window.chatProof.reopen();},theme);await trigger.waitFor();assert.equal(await trigger.getAttribute('aria-expanded'),'false');
     assert.equal(await page.locator('.gap-callout').count(),1);assert.equal(await page.locator('.checked-values tbody tr').count(),22);
     assert.ok(await page.locator('.conversation-dock').evaluate(e=>e.getBoundingClientRect().right<=innerWidth),'conversation fits the viewport');
     assert.ok(await page.locator('body').evaluate(e=>e.scrollWidth<=innerWidth));await capture(`${theme}-${size}-collapsed`);
     await trigger.click();await page.locator('.work-data > div > details').first().locator('summary').click();assert.equal(await trigger.getAttribute('aria-expanded'),'true');
     assert.ok(await page.locator('.conversation-dock').evaluate(e=>e.getBoundingClientRect().right<=innerWidth),'opened conversation fits the viewport');
     await capture(`${theme}-${size}-opened`);checks.push(`${theme} ${size}: collapsed/open table, 22 cells, no horizontal overflow`);
   }
   await page.setViewportSize({width:1280,height:800});await page.evaluate(()=>window.chatProof.reopen());
   const chip=page.locator('.answer-summary .value-chip').first();await chip.hover();await page.locator('.hover-card').waitFor();checks.push('Hover opens source preview');await page.mouse.move(0,0);await page.locator('.hover-card').waitFor({state:'hidden'});
   await chip.focus();await page.locator('.hover-card').waitFor();await page.keyboard.press('Enter');assert.equal(await page.evaluate(()=>window.chatProof.opened.length),1);checks.push('Focus previews and Enter opens bound source');
   await page.keyboard.press('Escape');await page.getByRole('button',{name:'Dislike',exact:true}).click();await page.getByRole('dialog',{name:'Why?'}).waitFor();await page.getByRole('button',{name:'Missing data',exact:true}).click();await page.getByRole('button',{name:'Send',exact:true}).click();assert.deepEqual(await page.evaluate(()=>window.chatProof.feedback.at(-1).reason_tags),['missing_data']);checks.push('Dislike reason posts the existing request');
   await page.getByRole('button',{name:'Copy answer',exact:true}).click();
   assert.deepEqual(errors,[]);await fs.writeFile(path.join(attempt,'browser-results.json'),JSON.stringify({browser:browser.version(),kind:'Headless scripted SSE over recorded CSV fixture; no hosted model',checks,screenshots,errors},null,2)+'\n');
   console.log(JSON.stringify({checks,screenshots,errors},null,2));
 }catch(e){await capture('failure');await fs.writeFile(path.join(attempt,'browser-overflow.json'),JSON.stringify(await page.evaluate(()=>({width:innerWidth,body:document.body.scrollWidth,items:[...document.querySelectorAll('*')].filter(e=>e.getBoundingClientRect().right>innerWidth+1||e.scrollWidth>e.clientWidth+1).map(e=>({tag:e.tagName,cls:e.className,scroll:e.scrollWidth,width:e.clientWidth,right:e.getBoundingClientRect().right,text:e.textContent.slice(0,100)}))})),null,2));await fs.writeFile(path.join(attempt,'browser-error.txt'),String(e)+'\n'+JSON.stringify(errors));throw e;}
 finally{await context.close();await browser.close();for(const timer of timers)clearTimeout(timer);await new Promise(r=>server.close(r));}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
