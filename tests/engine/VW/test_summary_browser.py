"""Headless scripted Hungary summary: actual chat components, no model/network."""
import os
import subprocess
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / ".cache/agents/playwright" / ROOT.name / "summary"
SHOTS = Path(os.environ.get("RAIL_SUMMARY_SCREENSHOTS", str(SCRATCH)))


def test_hungary_summary_ksh_return_and_reopen():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        str(ROOT / "web/node_modules/.bin/esbuild"), "web/src/conversation/__tests__/summary-browser.tsx",
        "--bundle", "--format=iife", "--platform=browser", '--define:process.env.NODE_ENV="production"',
        "--outfile=" + str(SCRATCH / "summary.js"),
    ], cwd=ROOT, check=True, capture_output=True)
    with sync_playwright() as p:
        installed = sorted((Path.home() / "Library/Caches/ms-playwright").glob(
            "chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
        executable = os.environ.get("RAIL_TEST_BROWSER_EXECUTABLE") or (str(installed[-1]) if installed else p.chromium.executable_path)
        browser = p.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", lambda route: route.abort())
        try:
            page.set_content('<!doctype html><html><body><div id="root"></div></body></html>')
            for file in ("design/tokens.css", "design/components.css", "design/shell.css", "design/chips.css", "conversation/agentic.css", "conversation/work.css"):
                page.add_style_tag(content=(ROOT / "web/src" / file).read_text().replace("@import '../conversation/agentic.css';", ""))
            page.add_style_tag(content=".summary-proof{height:100dvh;max-width:720px;margin:auto;display:grid;grid-template-rows:auto minmax(0,1fr);border-inline:1px solid var(--hairline)}.summary-proof>header{padding:16px 24px}.summary-proof h1{font-size:20px}.summary-proof header p{font-size:12px;color:var(--ink-2)}.summary-proof .conversation-dock{min-width:0;border:0}.summary-proof .dock-header{display:none}")
            page.add_script_tag(path=str(SCRATCH / "summary.js"))
            original = page.locator('#turn-original .answer-card')
            expect(original.locator('.answer-summary')).to_contain_text('For Hungary, rail passengers was 145,500.125 thousand passengers in 2014.')
            expect(original.get_by_role('group', name='Options for Hungary, 2015–2020')).to_be_visible()
            expect(page.locator('.web-search-panel')).to_have_count(0)
            before = original.locator('.answer-summary').inner_text()
            for theme in ('light', 'dark'):
                page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
                assert page.locator('body').evaluate('e => e.scrollWidth <= innerWidth')
                page.screenshot(path=str(SHOTS / f'{theme}-hungary-1280x800.png'))
            original.get_by_role('button', name="See Hungary in KSH's own unit").click()
            linked = page.locator('#turn-followup-1 .answer-card')
            expect(linked).to_contain_text('Interurban passengers, in million passengers.')
            expect(linked.locator('.answer-summary')).to_contain_text('131.5 million passengers in 2020.')
            expect(original.locator('.answer-summary')).to_have_text(before)
            assert len(page.evaluate('window.summaryProof.sent')) == 1
            linked.get_by_role('button', name='Return to original answer').click()
            expect(page.locator('#turn-followup-2 .answer-summary')).to_have_text(before)
            assert page.evaluate('window.summaryProof.sent.at(-1) === window.summaryProof.returnRef')
            page.get_by_role('button', name='Reopen saved answer').click()
            expect(original.locator('.answer-summary')).to_have_text(before)
            expect(page.locator('.answer-card')).to_have_count(3)
            assert len(page.evaluate('window.summaryProof.sent')) == 2
            assert not errors, errors
        finally:
            browser.close()
