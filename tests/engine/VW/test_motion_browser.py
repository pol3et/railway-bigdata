"""P7: real SVG and CSS animation evidence; scripted data, no model calls."""
import json
import os
import subprocess
import asyncio
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from tests.engine.ST.test_recovery import fixtures, setup
from tests.engine.RL.support import exercise
from railway_engine.api.stream.projection import client_part

db = fixtures.db

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-motion'
SHOTS = Path.home() / 'railway-data/ui-ux-v2/motion'


def executable(playwright):
    installed = sorted((Path.home() / 'Library/Caches/ms-playwright').glob(
        'chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
    return os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else playwright.chromium.executable_path)


def all_css():
    # Match app import order so token and component overrides are production-real.
    paths = ['design/tokens.css', 'design/theme.css', 'design/components.css', 'design/shell.css',
        'widgets/widgets.css', 'design/board.css', 'conversation/work.css', 'design/chips.css',
        'board/tile.css', 'design/brand.css', 'design/working-line.css', 'board/history.css',
        'design/toast.css', 'shell/sidebar.css', 'shell/report-header.css', 'design/motion-states.css']
    rest = sorted(p for p in (ROOT / 'web/src').rglob('*.css') if str(p.relative_to(ROOT / 'web/src')) not in paths)
    return '\n'.join((ROOT / 'web/src' / p).read_text() for p in paths) + '\n' + '\n'.join(p.read_text() for p in rest)


def test_every_css_animation_has_a_static_reduced_motion_rule():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=executable(playwright))
        page = browser.new_page(reduced_motion='reduce')
        page.set_content('<style>' + all_css() + '</style><main></main>')
        inventory = page.evaluate('''() => {
          const names = new Set();
          function walk(rules) { for (const rule of rules) {
            if (rule instanceof CSSKeyframesRule) names.add(rule.name);
            else if (rule.cssRules) walk(rule.cssRules);
          } }
          for (const sheet of document.styleSheets) walk(sheet.cssRules);
          return [...names].map(name => {
            const node = document.createElement('div');
            node.style.animation = `${name} 1s linear infinite`;
            document.querySelector('main').append(node);
            return {name, reduced: getComputedStyle(node).animationName};
          });
        }''')
        assert len(inventory) >= 8, inventory
        assert all(item['reduced'] == 'none' for item in inventory), inventory
        assert page.evaluate('document.getAnimations().length') == 0
        browser.close()


def test_micro_interactions_follow_tokens_and_keyboard_press_stays_still():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=executable(playwright))
        page = browser.new_page()
        page.set_content('<style>' + all_css() + '</style><button class="chip">Compare</button>'
            '<div class="hover-card">Source</div><div class="tile-provenance-card">Publisher</div>'
            '<div class="shell-menu-panel">Menu</div><div class="history-toast">Restored</div>'
            '<div class="app-shell"></div>')
        page.evaluate('''() => {
          const root=document.documentElement.style;
          root.setProperty('--motion-quick','77ms');root.setProperty('--motion-instant','55ms');
          root.setProperty('--motion-enter','110ms');root.setProperty('--motion-layout','170ms');
        }''')
        timings = page.evaluate('''() => Object.fromEntries(['.chip','.hover-card','.tile-provenance-card','.shell-menu-panel','.history-toast','.app-shell'].map(selector=>{
          const style=getComputedStyle(document.querySelector(selector));
          return [selector,{duration:style.animationDuration,transition:style.transitionDuration,easing:style.transitionTimingFunction,delay:style.transitionDelay}];
        }))''')
        assert timings['.hover-card']['duration'] == '0.077s'
        assert timings['.shell-menu-panel']['duration'] == '0.077s'
        assert timings['.history-toast']['duration'] == '0.11s'
        assert timings['.app-shell']['transition'] == '0.17s'
        assert timings['.tile-provenance-card']['easing'].split(',')[0] != 'ease', timings
        page.keyboard.press('Tab')
        page.keyboard.down('Space')
        assert page.locator('.chip').evaluate('(e)=>getComputedStyle(e).transform') == 'none'
        page.keyboard.up('Space')
        page.emulate_media(reduced_motion='reduce')
        assert page.evaluate('document.getAnimations().length') == 0, page.evaluate('document.getAnimations().map(a=>({name:a.animationName,transition:a.transitionProperty,target:a.effect.target.className,timing:a.effect.getTiming()}))')
        browser.close()


def test_scripted_live_answer_reopen_and_reduced_motion(db):
    assert (Path.home() / 'railway-data/README.md').is_file(), 'T9 must be mounted'
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'), 'web/src/board/__tests__/signature-harness.tsx',
        '--bundle', '--format=iife', '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'signature.js')], cwd=ROOT, check=True, capture_output=True)
    store, boot, admission = setup(db)
    events = asyncio.run(exercise(db, admission['context'], request=admission['request']))
    assert events[-1]['data']['status'] == 'completed'
    for event in events[:-1]:
        store.append(admission['context'], event)
    store.finish(admission['context'], events[-1])
    snapshot = store.snapshot(boot['report_id'])
    # A snapshot folds progress to its latest state. The live proof must play the
    # actual event sequence, including the running state before the done receipt.
    run_id = snapshot['parts'][0]['run_id']
    parts = [{'part': dict(client_part(event), seq=event['seq']), 'runId':run_id} for event in events]
    messages = [dict(id=m['id'], text=m['text'], runId=m['run_id']) for m in snapshot['user_messages']]
    evidence = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=executable(playwright))
        for theme in ('light', 'dark'):
            page = browser.new_page(viewport={'width':1280,'height':800}, color_scheme=theme)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('console', lambda message: errors.append(message.text) if message.type in ('error','warning') else None)
            html = '<!doctype html><html><head><style>' + all_css() + '</style></head><body><div id="root"></div></body></html>'
            def route_request(route):
                path = urlsplit(route.request.url).path
                if path.startswith('/fonts/') or path in ('/mark.svg','/lockup.svg'):
                    route.fulfill(path=str(ROOT / 'web/public' / path.lstrip('/')))
                elif route.request.resource_type == 'document':
                    route.fulfill(body=html, content_type='text/html')
                else:
                    route.abort()
            page.route('**/*', route_request)
            page.goto('https://motion.test')
            page.add_script_tag(path=str(SCRATCH / 'signature.js'))
            recorder = '''() => {
              window.recordedAnimations = [];
              document.addEventListener('animationstart', e => window.recordedAnimations.push(e.animationName));
              const animate = Element.prototype.animate;
              Element.prototype.animate = function(frames, options) {
                if(options?.id) window.recordedAnimations.push(options.id);
                const animation = animate.call(this, frames, options);
                if(options?.id === 'line-to-chart') animation.pause();
                return animation;
              };
            }'''
            page.evaluate(recorder)
            page.evaluate('(messages) => window.motionProof.mount(messages)', messages)
            page.wait_for_function('window.motionProof.connected()')
            page.evaluate('window.recordedAnimations=[]')
            captured = False
            running_counts = []
            for item in parts:
                page.evaluate('(item) => window.motionProof.emit(item)', item)
                if item['part']['type'] == 'data-progress':
                    page.wait_for_timeout(20)
                    running_counts.append(page.evaluate('document.getAnimations().filter(a=>a.effect.getTiming().iterations===Infinity).length'))
                    if page.locator('.slot').count():
                        page.screenshot(path=str(SHOTS / f'working-{theme}-1280x800.png'))
                if item['part']['type'] == 'data-widget' and item['part']['data'].get('spec', {}).get('view', {}).get('preset') == 'line':
                    page.wait_for_function('document.getAnimations().some(a=>a.id==="line-to-chart")')
                    captured = True
                    assert page.evaluate('''() => {
                      const morphs=document.getAnimations().filter(a=>a.id==='line-to-chart' && a.effect.getKeyframes().some(frame=>'d' in frame));
                      return morphs.length>0 && morphs.every(a=>parseFloat(getComputedStyle(a.effect.target).strokeDashoffset)===0);
                    }'''), 'the working track remains visible at the beginning of the morph'
                    for frame in (0,160,320,640,880):
                        page.evaluate('(time)=>document.getAnimations().filter(a=>a.id==="line-to-chart").forEach(a=>a.currentTime=time)', frame)
                        page.screenshot(path=str(SHOTS / f'{theme}-frame-{frame:04}.png'))
                    page.evaluate('document.getAnimations().filter(a=>a.id==="line-to-chart").forEach(a=>a.finish())')
            assert captured, 'scripted backend must produce a line chart'
            assert max(running_counts) == 1, running_counts
            page.wait_for_timeout(350)
            live = page.evaluate('window.recordedAnimations')
            assert 'line-to-chart' in live and 'text-arrive' in live, live
            page.screenshot(path=str(SHOTS / f'live-{theme}-1280x800.png'))
            # Neither a live Vega resize nor a theme rebuild may replay the signature.
            signature_count = live.count('line-to-chart')
            page.set_viewport_size({'width':1220,'height':800})
            page.wait_for_timeout(350)
            page.evaluate('(theme)=>window.motionProof.theme(theme)', 'dark' if theme == 'light' else 'light')
            page.wait_for_timeout(350)
            assert page.evaluate('window.recordedAnimations.filter(n=>n==="line-to-chart").length') == signature_count
            page.evaluate('(theme)=>window.motionProof.theme(theme)', theme)
            page.set_viewport_size({'width':1280,'height':800})
            page.wait_for_timeout(350)
            page.evaluate('window.recordedAnimations=[];window.motionProof.reopen()')
            page.wait_for_function('window.motionProof.connected() && document.querySelector(".vw-chart[data-ready=true]")')
            page.wait_for_timeout(350)
            reopened = page.evaluate('window.recordedAnimations')
            assert not reopened, reopened
            assert page.evaluate('document.getAnimations().length') == 0
            page.screenshot(path=str(SHOTS / f'reopen-{theme}-1280x800.png'))
            page.keyboard.press('Control+b')
            assert page.locator('.app-shell').evaluate('(node)=>getComputedStyle(node).transitionDuration') == '0s', 'keyboard collapse is immediate'
            page.keyboard.press('Control+b')
            page.emulate_media(reduced_motion='reduce')
            # A fresh document avoids the consumed-id registry masking a missing
            # reduced-motion guard on the widget's first-ever arrival.
            page.reload()
            page.add_script_tag(path=str(SCRATCH / 'signature.js'))
            page.evaluate(recorder)
            page.evaluate('(messages)=>window.motionProof.mount(messages)', messages)
            page.wait_for_timeout(100)
            page.wait_for_function('window.motionProof.connected()')
            page.evaluate('window.recordedAnimations=[]')
            for item in parts:
                page.evaluate('(item)=>window.motionProof.emit(item)', item)
            page.wait_for_function('document.querySelector(".vw-chart[data-ready=true]")')
            assert page.evaluate('document.getAnimations().length') == 0
            assert page.evaluate('window.recordedAnimations') == []
            page.screenshot(path=str(SHOTS / f'reduced-{theme}-1280x800.png'))
            assert errors == [], errors
            evidence[theme] = {'live':live,'reopen':reopened,'reduced':[], 'infinite_per_progress':running_counts,
                'resize_and_theme_replay':False, 'console_errors':errors}
            page.close()
        browser.close()
    (SHOTS / 'animation-names.json').write_text(json.dumps(evidence, indent=2) + '\n')
    print(json.dumps(evidence))
