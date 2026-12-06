"""Real Start/shell, curated questions and synthetic held cells; no model calls."""
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from tests.engine.ST.test_start_examples import held, catalogue
from railway_engine.api.stream.start_examples import checked_examples
from railway_engine.skills.registry import default_registry

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / '.cache/agents/playwright/eng-ux-start'
SHOTS = Path.home() / 'railway-data/ui-ux-v2/start'


@pytest.fixture
def start_browser(held):
    assert (Path.home() / 'railway-data/README.md').is_file(), 'T9 must be mounted'
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ROOT / 'web/node_modules/.bin/esbuild'),
        'web/src/conversation/__tests__/start-browser.tsx', '--bundle', '--format=iife', '--platform=browser',
        '--define:process.env.NODE_ENV="production"', '--outfile=' + str(SCRATCH / 'start.js')],
        cwd=ROOT, check=True, capture_output=True)
    paths = re.findall(r"import '([^']+\.css)'", (ROOT / 'web/app/layout.tsx').read_text())
    css = '\n'.join((ROOT / 'web/app' / path).read_text() for path in paths)
    html = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<style>' + css + '</style></head><body><div id="root"></div><script src="/start.js"></script></body></html>')
    examples = checked_examples(held, default_registry(), dict(document_count=0, project_ids=[]))
    assert len(examples) == 6
    with sync_playwright() as p:
        installed = sorted((Path.home() / 'Library/Caches/ms-playwright').glob(
            'chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
        executable = os.environ.get('RAIL_TEST_BROWSER_EXECUTABLE') or (str(installed[-1]) if installed else p.chromium.executable_path)
        browser = p.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={'width': 1280, 'height': 800})
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        def serve(route):
            path = urlsplit(route.request.url).path
            if path == '/api/capabilities':
                route.fulfill(json={'examples': examples})
            elif path == '/start.js':
                route.fulfill(path=str(SCRATCH / 'start.js'), content_type='application/javascript')
            elif path == '/':
                route.fulfill(body=html, content_type='text/html')
            elif path in {'/lockup.svg', '/mark.svg', '/favicon.svg'} or path.startswith('/fonts/archivo/'):
                route.fulfill(path=str(ROOT / 'web/public' / path.lstrip('/')))
            else:
                route.abort()
        page.route('**/*', serve)
        yield page, examples
        assert not errors, errors
        browser.close()


def test_start_themes_sizes_click_and_session_replay(start_browser):
    page, examples = start_browser
    page.goto('https://start.test/')
    signature = page.locator('.start-signature')
    expect(signature).to_have_attribute('data-play', 'true')
    expect(page.locator('.example-questions button')).to_have_count(6)
    page.wait_for_function("document.getAnimations().every(a => a.playState !== 'running')")
    assert page.get_by_role('img', name='Railway', exact=True).evaluate('(img) => img.complete && img.naturalWidth > 0')
    for width, height in [(1280, 800), (390, 844)]:
        page.set_viewport_size({'width': width, 'height': height})
        for theme in ('light', 'dark'):
            # Opposite OS preference also proves the embedded logo follows app colour-scheme.
            page.emulate_media(color_scheme='dark' if theme == 'light' else 'light')
            page.evaluate('(theme) => document.documentElement.dataset.theme = theme', theme)
            expect(page.locator('html')).to_have_css('color-scheme', theme)
            assert page.locator('.start-page').evaluate('el => el.scrollWidth <= el.clientWidth')
            assert page.locator('.start-signature').evaluate("el => el.getAnimations({subtree:true}).every(a => a.playState !== 'running')")
            page.screenshot(path=str(SHOTS / f'{theme}-{width}x{height}.png'), animations='disabled')
    last = page.locator('.example-questions button').last
    last.click()
    expect(page.get_by_role('textbox', name='Ask a railway question')).to_have_value(examples[-1]['text'])
    expect(page.get_by_role('textbox', name='Ask a railway question')).to_be_focused()
    assert page.evaluate('window.startHarness.sent') == []
    page.evaluate('window.startHarness.render("return")')
    expect(signature).to_have_attribute('data-play', 'false')
    page.reload()
    expect(signature).to_have_attribute('data-play', 'false')
    (SHOTS / 'browser-evidence.json').write_text(json.dumps(dict(
        basis='Synthetic held-cell fixture; real curated config and Start/shell',
        checks=['light/dark opposite OS', '1280x800/390x844', 'no horizontal overflow',
                'fill and focus without send', 'no replay on resize/theme/remount/reload'],
        example_ids=[e['id'] for e in examples]), indent=2) + '\n')


def test_start_reduced_motion_is_static_even_after_preference_changes(start_browser):
    page, _ = start_browser
    page.emulate_media(reduced_motion='reduce')
    page.goto('https://start.test/')
    expect(page.locator('.start-signature')).to_have_attribute('data-play', 'false')
    assert page.locator('.start-signature').evaluate('el => el.getAnimations({subtree:true}).length') == 0
    page.emulate_media(reduced_motion='no-preference')
    page.reload()
    expect(page.locator('.start-signature')).to_have_attribute('data-play', 'false')
