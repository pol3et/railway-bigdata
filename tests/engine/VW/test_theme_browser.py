"""Theme changes in the real workspace/renderer; all inputs are synthetic fixtures."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
SCRATCH = Path.home() / ".cache/agents/playwright" / ROOT.name / "theme"
SHOTS = Path(os.environ.get("RAIL_THEME_SCREENSHOTS", str(SCRATCH)))


@pytest.fixture
def theme_page():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        str(ROOT / "web/node_modules/.bin/esbuild"), "web/src/board/__tests__/theme-harness.tsx",
        "--bundle", "--format=iife", "--platform=browser", '--define:process.env.NODE_ENV="production"',
        "--outfile=" + str(SCRATCH / "theme.js"),
    ], cwd=ROOT, check=True, capture_output=True)
    fixture_script = """import {widget,answer,question,progress,run,source,cell} from './web/src/board/__tests__/fixtures.ts';
import {readFileSync} from 'node:fs';
import {THEME_BOOTSTRAP} from './web/src/design/theme-store.ts';
console.log(JSON.stringify({bootstrap:THEME_BOOTSTRAP, fixtures:{widget:widget(),answer:answer(),question,progress,run,source,cell:cell(),packet:JSON.parse(readFileSync('tests/fixtures/VW/line.json','utf8'))}}));"""
    data = json.loads(subprocess.check_output([
        "node", "--import", "./web/node_modules/tsx/dist/loader.mjs", "--input-type=module", "-e", fixture_script,
    ], cwd=ROOT, text=True))
    css = "\n".join((ROOT / path).read_text() for path in (
        "web/src/design/tokens.css", "web/src/design/components.css", "web/src/design/shell.css",
        "web/src/design/board.css", "web/src/design/theme.css", "web/src/widgets/widgets.css", "web/src/board/tile.css",
        "web/src/design/brand.css",
        "web/src/shell/sidebar.css", "web/src/shell/report-header.css", "web/src/evidence/evidence-panel.css",
        "web/src/board/keyboard-layout.css", "web/src/shell/shortcuts.css",
    ))
    # Actual bootstrap runs during HTML parsing. React bundle can be withheld to
    # verify the first-paint colours independently from the application's effects.
    html = '<!doctype html><html><head><script>' + data['bootstrap'] + '</script><style>' + css + '</style></head><body><div id="root"></div></body></html>'
    with sync_playwright() as p:
        installed = sorted((Path.home() / "Library/Caches/ms-playwright").glob(
            "chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
        executable = os.environ.get("RAIL_TEST_BROWSER_EXECUTABLE") or (str(installed[-1]) if installed else p.chromium.executable_path)
        browser = p.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, color_scheme="dark", reduced_motion="reduce")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        # Serve the real local brand assets while keeping the fixture entirely offline.
        public = ROOT / "web/public"
        assets = {"http://theme.test/" + file.relative_to(public).as_posix(): file
                  for file in public.rglob("*") if file.is_file()}
        def respond(route):
            if route.request.resource_type == "document":
                route.fulfill(body=html, content_type="text/html")
            elif route.request.url == "http://theme.test/api/reports/screens-report/approvals":
                route.fulfill(json={"items": []})
            elif route.request.url in assets:
                route.fulfill(path=str(assets[route.request.url]))
            else:
                route.abort()
        page.route("**/*", respond)
        page.goto("http://theme.test")
        yield page, data["fixtures"]
        assert not errors, errors
        browser.close()


def mount(page, fixtures):
    page.add_script_tag(path=str(SCRATCH / "theme.js"))
    page.evaluate("f => window.screen_('report', f)", fixtures)
    expect(page.locator('.vw-chart[data-ready="true"]')).to_have_count(2)
    page.get_by_role('button', name='Settings', exact=True).click()


def check_chart(page, expected):
    surface = "rgb(255, 255, 255)" if expected == "light" else "rgb(21, 26, 27)"
    expect(page.locator(".report-header")).to_have_css("background-color", surface)
    expect(page.locator("html")).to_have_css("color-scheme", expected)
    page.wait_for_function("surface => [...document.querySelectorAll('.vw-chart svg')].length === 2 && [...document.querySelectorAll('.vw-chart svg')].every(svg => svg.style.backgroundColor === surface)", arg=surface)
    assert page.locator('.vw-chart-view[data-error]').count() == 0
    return page.evaluate(r"""() => {
      const t = window.themeHarness.tokens();
      const rgb = c => c.match(/[\d.]+/g).slice(0,3).map(Number);
      const lum = c => rgb(c).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((s,v,i)=>s+v*[.2126,.7152,.0722][i],0);
      const contrast = (a,b) => (Math.max(lum(a),lum(b))+.05)/(Math.min(lum(a),lum(b))+.05);
      const svg = document.querySelector('.vw-chart svg');
      const label = svg.querySelector('.role-axis-label text');
      const grid = svg.querySelector('.role-axis-grid line');
      return {tokens:t, textContrast:contrast(t.ink_2,t.surface), seriesContrast:Array.from({length:8},(_,i)=>contrast(t['series_'+(i+1)],t.surface)),
        axis:label?.getAttribute('fill'), grid:grid?.getAttribute('stroke'), tooltip:svg.querySelector('[data-row-id] title')?.textContent,
        markColours:[...svg.querySelectorAll('.role-mark path')].flatMap(p=>[p.getAttribute('fill'),p.getAttribute('stroke')])};
    }""")


def test_prepaint_and_keyboard_theme_switch(theme_page):
    page, fixtures = theme_page
    for stored, media, expected in ((None, "dark", "dark"), ("light", "dark", "light"), ("dark", "light", "dark"), ("bad", "dark", "dark")):
        page.evaluate("t => t === null ? localStorage.removeItem('railway.theme') : localStorage.setItem('railway.theme', t)", stored)
        page.emulate_media(color_scheme=media)
        page.reload()
        assert page.evaluate("window.themeHarness === undefined")
        expect(page.locator("html")).to_have_css("color-scheme", expected)
        expected_bg = "rgb(243, 244, 242)" if expected == "light" else "rgb(15, 19, 20)"
        expect(page.locator("body")).to_have_css("background-color", expected_bg)
    mount(page, fixtures)
    radio = page.get_by_role("radio", name="System theme")
    radio.focus()
    page.keyboard.press("ArrowRight")
    expect(page.get_by_role("radio", name="Light theme")).to_be_checked()
    expect(page.get_by_role("radio", name="Light theme")).to_be_focused()
    expect(page.locator('.theme-choice:focus-within .theme-tooltip')).to_be_visible()
    expect(page.locator('.theme-choice:focus-within .theme-icon')).to_have_css('outline-style', 'solid')
    check_chart(page, "light")
    page.keyboard.press("ArrowRight")
    expect(page.get_by_role("radio", name="Dark theme")).to_be_checked()
    check_chart(page, "dark")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    mount(page, fixtures)
    expect(page.get_by_role("radio", name="Dark theme")).to_be_checked()
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role('button', name='Open reports', exact=True).click()
    if page.get_by_role('button', name='Settings', exact=True).get_attribute('aria-expanded') == 'false':
        page.get_by_role('button', name='Settings', exact=True).click()
    expect(page.get_by_role("group", name="Colour theme")).to_be_visible()
    assert page.locator('.report-header').evaluate("el => el.scrollWidth <= el.clientWidth"), "Theme control overflows the narrow top bar"
    page.locator('.report-header').screenshot(path=str(SHOTS / "dark-narrow-header.png"))


def test_theme_charts_inspector_and_pdf_chrome(theme_page):
    page, fixtures = theme_page
    mount(page, fixtures)
    evidence = {}
    for theme, media, resolved in (("Light", "dark", "light"), ("Dark", "light", "dark"), ("System", "dark", "dark")):
        page.emulate_media(color_scheme=media)
        if page.get_by_role('button', name='Settings', exact=True).get_attribute('aria-expanded') == 'false':
            page.get_by_role('button', name='Settings', exact=True).click()
        page.get_by_role("radio", name=f"{theme} theme").check()
        proof = check_chart(page, resolved)
        assert proof["textContrast"] >= 4.5, proof
        assert min(proof["seriesContrast"]) >= 3, proof
        assert proof["axis"] == proof["tokens"]["ink_2"]
        assert proof["grid"] == proof["tokens"]["hairline"]
        assert proof["tokens"]["series_1"] in proof["markColours"]
        assert proof["tooltip"], "Native SVG exact-value tooltip retained"
        assert page.locator(".conversation-dock").is_visible()
        page.screenshot(path=str(SHOTS / f"{theme.lower()}-board.png"))
        # Evidence uses the conversation slot; the board stays visible.
        page.get_by_role("separator", name="Resize conversation panel").press("End")
        page.evaluate("window.themeHarness.inspector()")
        page.get_by_text("Technical details", exact=True).click()
        expect(page.get_by_role("region", name="Evidence", exact=True)).to_have_css("background-color", proof["tokens"]["surface"])
        expect(page.locator(".evidence-technical code")).to_have_css("color", proof["tokens"]["ink_2"])
        expect(page.locator(".evidence-technical summary")).to_have_css("color", proof["tokens"]["ink_2"])
        page.screenshot(path=str(SHOTS / f"{theme.lower()}-inspector.png"))
        page.get_by_role("button", name="Close evidence", exact=True).click()
        page.get_by_role("separator", name="Resize conversation panel").dblclick()
        page.evaluate("window.themeHarness.document()")
        page.get_by_role("button", name="Open page 1", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_css("background-color", proof["tokens"]["surface"])
        expect(page.get_by_role("dialog")).to_have_css("color", proof["tokens"]["ink"])
        page.screenshot(path=str(SHOTS / f"{theme.lower()}-pdf-chrome.png"))
        page.keyboard.press("Escape")
        page.evaluate("window.themeHarness.close()")
        evidence[theme.lower()] = proof
    # No reload: System must update both CSS and already-mounted SVGs with OS changes.
    page.emulate_media(color_scheme="light")
    check_chart(page, "light")
    assert page.locator("html").get_attribute("data-theme") is None
    page.emulate_media(color_scheme="dark")
    check_chart(page, "dark")
    (SHOTS / "theme-contrast.json").write_text(json.dumps(evidence, indent=2) + "\n")
