"""P5 tile smoke, scripted HTTP only; PNGs live on the T9, never .ship."""
import json
import os
import re
import subprocess
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from railway_engine.calculations import Executor
from railway_engine.widgets.presets import compile_view
from .fixtures import WIDGET_ID, cell, execution, source as source_fixture
from .test_summary import summary_source

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-tiles'
SHOTS = Path.home() / 't9/<user>/data/RAILWAY/ui-ux-v2/tiles'


def test_tile_anatomy_sources_views_and_themes(connection):
    assert (Path.home() / 't9/README.md').is_file(), 'T9 must be mounted'
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'), 'web/src/board/__tests__/tiles-harness.tsx',
        '--bundle', '--format=iife', '--platform=browser', '--define:process.env.NODE_ENV="production"',
        '--outfile=' + str(SCRATCH / 'tiles.js')], cwd=ROOT, check=True, capture_output=True)
    fixtures = json.loads(subprocess.check_output(['node', '--import', './web/node_modules/tsx/dist/loader.mjs',
        '--input-type=module', '-e', "import {widget,source} from './web/src/board/__tests__/fixtures.ts'; console.log(JSON.stringify({widget:widget(),source}));"], cwd=ROOT, text=True))
    source = fixtures['source']
    data = source_fixture()
    data.table[1]['values']['value'] = None
    data.table[1]['cells']['value'] = cell(None, reason='not_observed')
    data.row_lineage = summary_source([row['values']['value'] for row in data.table],
        periods=[row['values']['period'] for row in data.table]).row_lineage
    summary = Executor(connection).summary(data, from_period='2010', to_period='2012')

    def widget(preset, version):
        result = json.loads(json.dumps(fixtures['widget']))
        packet = compile_view(preset, execution(data), data, widget_id=WIDGET_ID, version=version, summary=summary)
        result.update(widgetId=WIDGET_ID, version=version, cells=packet['cells'], renderTables=packet['render_tables'])
        result['spec']['id'] = WIDGET_ID
        result['spec'].update(view=packet['view'], title='Rail passenger traffic: Austria, 2010–2012')
        result['spec']['version'] = version
        # Metadata comes from the existing contract evidence fixture, not invented sources.
        result['cells'][0]['citations'] = [dict(evidence_id=source['evidenceId'], kind=source['kind'], publisher=source['publisher'],
            title=source['title'], edition=source['editionRef'], known_from=source['knownFrom'], locator_summary=source['title'], open_route=source['publisherUrl'])]
        result['renderTables']['main'][0]['evidence_ids'] = [source['evidenceId']]
        return result

    css = '\n'.join((ROOT / path).read_text() for path in (
        'web/src/design/tokens.css', 'web/src/design/theme.css', 'web/src/design/components.css',
        'web/src/design/shell.css', 'web/src/design/board.css', 'web/src/widgets/widgets.css', 'web/src/board/tile.css'))
    css += '\nbody{margin:0;background:var(--page);font-family:var(--font-ui)}.tiles-proof{padding:24px;max-width:1180px;margin:auto}.tiles-proof>header{padding:0 12px}.tiles-proof h1{font-size:20px}.tiles-proof>header p{color:var(--ink-2);font-size:12px}.tiles-proof .board-region{padding:0;overflow:visible}'
    html = '<!doctype html><html><head><style>' + css + '</style></head><body><div id="root"></div></body></html>'
    with sync_playwright() as p:
        installed = sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
        executable = os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else p.chromium.executable_path)
        browser = p.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={'width':1280,'height':800}, reduced_motion='reduce')
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('console', lambda message: errors.append(message.text) if message.type in ('error','warning') else None)
        page.route('**/*', lambda route: route.fulfill(body=html, content_type='text/html') if route.request.resource_type == 'document' else route.abort())
        page.route('**/api/widgets/*/controls', lambda route: route.fulfill(json=widget(route.request.post_data_json['preset'], 2)))
        page.goto('http://tiles.test')
        page.add_script_tag(path=str(SCRATCH / 'tiles.js'))
        page.evaluate('w => window.tileProof.mount(w)', widget('line',1))
        expect(page.locator('.vw-chart[data-ready=true]')).to_have_count(1)
        expect(page.locator('.vw-data-toggle')).to_have_attribute('aria-expanded','false')
        expect(page.locator('.sr-only table[aria-label="Chart data"]')).to_have_count(1)
        assert page.locator('.vw-chart').bounding_box()['height'] >= 240
        plot_height = page.locator('.vw-chart svg .role-axis-grid').evaluate_all('(els) => Math.max(...els.map(el => el.getBBox().height))')
        assert plot_height >= 200
        for theme in ('light','dark'):
            page.evaluate('t => window.tileProof.theme(t)', theme)
            expect(page.locator('.vw-chart[data-ready=true]')).to_have_count(1)
            assert not re.search(r'https?://|source\s*↗',page.locator('.tile').inner_text(),re.I)
            page.screenshot(path=str(SHOTS / f'tiles-{theme}-1280x800.png'))
        chip = page.locator('.tile-provenance button').first
        chip.focus()
        expect(page.locator('.tile-provenance-card').first).to_have_css('visibility','visible')
        expect(page.locator('.tile-provenance-card').first).to_contain_text('Public body')
        chip.click()
        assert page.evaluate('window.tileProof.opened.length') == 1
        assert page.evaluate('window.tileProof.opened[0].widget_id') == WIDGET_ID
        assert page.evaluate('window.tileProof.opened[0].version') == 1
        expect(page.locator('.tile-caption')).to_have_attribute('aria-expanded','false')
        page.locator('.tile-caption').click()
        expect(page.locator('.tile-caption')).to_have_attribute('aria-expanded','true')
        page.locator('.tile-caption').click()
        page.get_by_role('button',name=re.compile(r'^Show values and sources: \d+ values?$')).click()
        expect(page.locator('.vw-data-toggle')).to_have_attribute('aria-expanded','true')
        expect(page.locator('.vw-data-body')).to_be_visible()
        expect(page.locator('.vw-data-toggle')).to_be_focused()
        expect(page.locator('.vw-chart')).to_have_attribute('inert','')
        row_source = page.locator('.vw-data .vw-source').first
        assert row_source.inner_text() == ''
        row_source.click()
        assert page.evaluate('window.tileProof.opened.length') == 2
        page.screenshot(path=str(SHOTS / 'tiles-values-dark-1280x800.png'))
        page.locator('.vw-data-toggle').click()
        expect(page.get_by_role('button',name=re.compile(r'^Show values and sources: \d+ values?$'))).to_be_focused()
        page.get_by_role('button',name='Widget menu',exact=True).click()
        page.locator('.tile-menu-panel').get_by_role('button',name='Show values and sources',exact=True).click()
        expect(page.get_by_role('button',name='Widget menu',exact=True)).to_have_attribute('aria-expanded','false')
        page.keyboard.press('Escape')
        expect(page.get_by_role('button',name='Widget menu',exact=True)).to_be_focused()
        page.locator('.tile-view-controls').get_by_role('button',name='Bar',exact=True).click()
        expect(page.locator('.tile-view-controls button[aria-label=Bar]')).to_have_attribute('aria-pressed','true')
        assert page.evaluate('window.tileProof.edits.length') == 1
        assert page.get_by_role('button',name='Apply',exact=True).count() == 0
        page.set_viewport_size({'width':390,'height':800})
        page.get_by_role('button',name='Widget menu',exact=True).click()
        expect(page.locator('.tile-compact-views').get_by_role('button',name='Line',exact=True)).to_be_visible()
        assert page.locator('body').evaluate('(el) => el.scrollWidth <= innerWidth')
        page.screenshot(path=str(SHOTS / 'tiles-touch-menu-390x800.png'))
        page.keyboard.press('Escape')
        expect(page.get_by_role('button',name='Widget menu',exact=True)).to_be_focused()
        assert errors == [], errors
        print(json.dumps({'screenshots':str(SHOTS),'viewport':'1280x800','plot_height':plot_height,'source_opens':2,'view_commits':1,'console_errors':errors}))
        browser.close()
