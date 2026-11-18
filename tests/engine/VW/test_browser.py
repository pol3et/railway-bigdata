"""Real SVG rendering and fifty required state/width captures, without a host port."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from railway_engine.calculations.contracts import validator
from railway_engine.widgets.presets import compile_view

from .fixtures import (
    ROOT,
    WIDGET_ID,
    cell,
    column,
    comparison,
    execution,
    source,
    statistics,
)

SCRATCH = Path.home() / ".cache/agents/pytest" / ROOT.name / "vw"
SHOTS = Path(os.environ.get("RAIL_VW_SCREENSHOTS", str(SCRATCH)))
STATES = ("complete", "gaps", "partial_total", "empty", "error")
PRESETS = ("key_number", "line", "bar", "table", "source_comparison")


def packet_for(preset, state):
    src = source()
    if preset == "key_number":
        src = source(src.table[:1])
    if preset == "source_comparison":
        src = comparison()
        for i, row in enumerate(src.table):
            row["values"].pop("statement")
            row["values"]["value"] = str(100 + i * 10)
            row["cells"]["value"] = cell(row["values"]["value"])
        src.columns = [c for c in src.columns if c["name"] != "statement"] + [
            column("value", "decimal", unit_code="million passenger-km")
        ]
        src.value_field = "value"
    metadata = {}
    row = src.table[0 if preset == "key_number" else 1]
    if state == "gaps":
        row["values"]["value"] = None
        row["cells"]["value"] = cell(None, reason="not_observed")
    elif state == "partial_total":
        row["cells"]["value"]["cell_flags"] = ["partial"]
        coverage = {
            "scope": "synthetic-group",
            "observed": 24,
            "expected": 27,
            "fraction": "0.888888888889",
            "weight_fraction": None,
            "missing_members": ["A", "B", "C"],
            "not_applicable_members": [],
            "observed_periods": 1,
            "expected_periods": 1,
            "method": "count",
            "floor": "2/3",
        }
        metadata[row["row_id"]] = {"value": {"coverage": coverage}}
    else:
        row["cells"]["value"]["value_status"] = "estimated_publisher"
        row["cells"]["value"]["flags"] = ["e"]
        if len(src.table) > 1:
            src.table[-1]["cells"]["value"] = cell(
                src.table[-1]["values"]["value"], "provisional", flags=["break"]
            )
    return compile_view(
        preset,
        execution(src),
        src,
        widget_id=WIDGET_ID,
        version=3,
        cell_metadata=metadata,
    )


@pytest.fixture(scope="module")
def browser_page():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            str(ROOT / "web/node_modules/.bin/esbuild"),
            "web/src/widgets/__tests__/browser.tsx",
            "--bundle",
            "--format=iife",
            "--platform=browser",
            '--define:process.env.NODE_ENV="production"',
            "--outfile=" + str(SCRATCH / "browser.js"),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    with sync_playwright() as p:
        installed = sorted(
            (Path.home() / "Library/Caches/ms-playwright").glob(
                "chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
            )
        )
        executable = os.environ.get("RAIL_TEST_BROWSER_EXECUTABLE") or (
            str(installed[-1]) if installed else p.chromium.executable_path
        )
        browser = p.chromium.launch(headless=True, executable_path=executable)
        (SCRATCH / "browser-version.txt").write_text(
            browser.version + "\n" + executable + "\n"
        )
        page = browser.new_page(
            viewport={"width": 1200, "height": 900}, reduced_motion="reduce"
        )
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "console",
            lambda msg: errors.append(msg.text) if msg.type == "error" else None,
        )
        page.route("http**://**/*", lambda route: route.abort())
        page.set_content(
            '<!doctype html><html><head><meta charset="utf-8"></head><body><div id="root"></div></body></html>'
        )
        for path in ("web/src/design/tokens.css", "web/src/widgets/widgets.css"):
            page.add_style_tag(content=(ROOT / path).read_text())
        page.add_style_tag(
            content="""body{margin:0;padding:16px;background:var(--page);font-family:var(--font-ui)}
            .test-context,.test-footnote{font-size:10px;color:var(--ink-2);letter-spacing:.04em;margin:10px 0}
            .test-tile{background:var(--surface);border:1px solid var(--hairline);border-radius:8px;padding:16px;min-height:220px}
            header{display:flex;justify-content:space-between;gap:12px;align-items:center;border-bottom:1px solid var(--hairline);padding-bottom:12px}
            h1{font-size:16px;letter-spacing:-.02em;font-weight:600;margin:0}header>span{font-size:11px;color:var(--ink-2)}
            @media(max-width:400px){body{padding:8px}header{align-items:flex-start}header>span{text-align:right}}"""
        )
        page.add_script_tag(path=str(SCRATCH / "browser.js"))
        yield page, errors
        assert not errors, errors
        browser.close()


def draw(page, packet, preset, state, width):
    page.set_viewport_size({"width": 1200 if width > 400 else 390, "height": 950})
    page.evaluate("([p,s,w]) => window.draw(p,s,w)", [packet, state, width])
    page.wait_for_selector(f'[data-preset="{preset}"][data-state="{state}"]')
    if preset in ("line", "bar") and state not in ("empty", "error"):
        page.wait_for_selector(
            '.vw-chart[data-ready="true"], .vw-chart-view[data-error]'
        )
        assert not page.locator(".vw-chart-view[data-error]").count(), page.locator(
            ".vw-chart-view"
        ).get_attribute("data-error")
    page.evaluate("() => document.fonts.ready")


def test_chart_data_table_is_hidden_visually_but_available_without_shell_styles(browser_page):
    page, _ = browser_page
    draw(page, packet_for('line', 'complete'), 'line', 'complete', 640)
    table = page.locator('.sr-only:has(table[aria-label="Chart data"])')
    assert table.bounding_box()['width'] <= 1
    assert table.bounding_box()['height'] <= 1
    assert table.locator('tbody tr').count() == 3
    assert table.evaluate('(el) => !el.closest("[hidden],[aria-hidden=true]")')


@pytest.mark.parametrize("preset", PRESETS)
@pytest.mark.parametrize("state", STATES)
def test_five_views_each_state_at_desktop_and_narrow(browser_page, preset, state):
    page, errors = browser_page
    packet = packet_for(preset, state)
    for width, label in ((640, "desktop"), (350, "narrow")):
        draw(page, packet, preset, state, width)
        assert page.locator("body").evaluate(
            "(el) => el.scrollWidth <= window.innerWidth"
        ), "Page overflows"
        if state == "gaps":
            assert "Not reported" in page.locator(".vw-root").inner_text()
            if preset in ("line", "bar"):
                assert page.locator('[data-pattern="hatch"]').count()
                # Only the two existing values, never a missing zero.
                assert page.locator("svg [data-row-id]").count() >= 3
        if state == "partial_total":
            assert "24 of 27 reported" in page.locator(".vw-root").inner_text()
            if preset in ("line", "bar"):
                assert page.locator("svg [data-coverage-label]").count()
        if state == "complete" and preset in ("line", "bar"):
            assert page.locator("svg [data-break-tick]").count()
            assert page.locator("svg [data-provisional-tick]").count()
            mark = page.locator('svg [role="button"]').first
            mark.focus()
            page.keyboard.press("Enter")
            selection = page.evaluate("window.selected.at(-1)")
            validator("schema/selection.schema.json").validate(selection)
            assert (
                selection["version"] == 3
                and selection["render_hash"] == packet["render_hash"]
            )
        if preset in ("table", "key_number", "source_comparison") and state not in (
            "empty",
            "error",
        ):
            page.get_by_role("button", name="Source for", exact=False).first.focus()
            page.keyboard.press("Enter")
            selection = page.evaluate("window.selected.at(-1)")
            validator("schema/selection.schema.json").validate(selection)
            assert selection["kind"] == ("point" if preset == "key_number" else "cell")
            assert page.evaluate("window.opened.length") > 0
        page.locator("main").screenshot(
            path=str(SHOTS / f"{preset}-{state}-{label}.png")
        )
        assert not errors, errors


def test_contract_statistics_and_passage_at_minimum_width(browser_page):
    page, errors = browser_page
    src = statistics()
    packet = compile_view("line", execution(src), src, widget_id=WIDGET_ID, version=1)
    draw(page, packet, "line", "contract-statistics", 350)
    assert "Not reported" in page.locator(".vw-root").inner_text()
    page.locator("main").screenshot(
        path=str(SHOTS / "contract-statistics-minimum.png")
    )
    packet = compile_view("bar", execution(src), src, widget_id=WIDGET_ID, version=1)
    draw(page, packet, "bar", "contract-statistics", 350)
    assert page.locator('svg [data-pattern="hatch"]').count()
    page.locator("main").screenshot(
        path=str(SHOTS / "contract-statistics-bar-minimum.png")
    )
    doc = json.loads(
        (ROOT / "tests/fixtures/contracts/examples/document-question.json").read_text()
    )["cases"][0]["expected"]
    src = source(
        [
            {
                "row_id": "quote",
                "values": {
                    "quote": doc["quote"],
                    "page": doc["page"],
                    "strength": doc["strength"],
                },
                "cells": {},
                "evidence_ids": [],
            }
        ]
    )
    src.columns = [column("quote"), column("page", "integer"), column("strength")]
    src.period_field = src.value_field = ""
    src.series_key = ()
    packet = compile_view("table", execution(src), src, widget_id=WIDGET_ID, version=1)
    draw(page, packet, "table", "contract-passage", 350)
    assert page.locator("blockquote").inner_text() == doc["quote"]
    page.locator("main").screenshot(path=str(SHOTS / "contract-passage-minimum.png"))
    assert not errors, errors


def test_contract_audit_and_small_key_number(browser_page):
    page, errors = browser_page
    case = json.loads(
        (ROOT / "tests/fixtures/contracts/examples/audit.json").read_text()
    )["cases"][0]
    rows = []
    for i, record in enumerate(case["input"]["records"]):
        rows.append(
            {
                "row_id": f"audit-{i}",
                "values": {
                    "subject": record.get("property", "Passenger use").replace(
                        "_", " "
                    ),
                    "statement_role": record["role"],
                    "statement": record.get("date")
                    or f"{record['value']} {record['unit']}. {record.get('condition', record.get('period_note', ''))}",
                    "publisher": "Development contract fixture",
                    "date": record.get("date", ""),
                },
                "cells": {},
                "evidence_ids": [],
            }
        )
    src = comparison()
    src.table = rows
    src.row_lineage = {row["row_id"]: [] for row in rows}
    packet = compile_view(
        "source_comparison", execution(src), src, widget_id=WIDGET_ID, version=1
    )
    draw(page, packet, "source_comparison", "contract-audit", 350)
    assert "Conditional forecast" in page.locator(".vw-root").inner_text()
    page.locator("main").screenshot(path=str(SHOTS / "contract-audit-minimum.png"))
    packet = packet_for("key_number", "complete")
    draw(page, packet, "key_number", "minimum-key-number", 220)
    assert page.locator("body").evaluate("(el) => el.scrollWidth <= window.innerWidth")
    page.locator("main").screenshot(path=str(SHOTS / "key_number-minimum.png"))
    assert not errors, errors


def test_rapid_chart_replacement_owns_only_one_svg(browser_page):
    page, errors = browser_page
    last = packet_for("bar", "gaps")
    for preset in ("line", "bar", "line"):
        page.evaluate(
            "([p,s,w]) => window.draw(p,s,w)",
            [packet_for(preset, "complete"), "complete", 350],
        )
    draw(page, last, "bar", "gaps", 350)
    assert page.locator(".vw-chart svg").count() == 1
    mark = page.locator('svg [role="button"]').first
    mark.focus()
    page.keyboard.press("Enter")
    assert page.evaluate("window.selected.at(-1).render_hash") == last["render_hash"]
    assert not errors, errors
