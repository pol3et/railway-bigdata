"""Small synthetic wire fixtures until lane C's provider branch is merged."""

import copy
import hashlib
import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


@pytest.fixture
def bundle():
    items = []
    for number in range(1, 4):
        payload = {
            "question": f"Synthetic pair {number}: same project?",
            "left": {"name": "Synthetic East", "country": "AT"},
            "right": {"name": "Synthetic West", "country": "AT"},
            "evidence": [{"id": "E-1", "text": "Synthetic retained excerpt."}],
        }
        items.append({
            "item_id": f"PAIR-{number}", "kind": "match.contract_implements_project",
            "blind": False, "payload": payload, "payload_sha256": digest(payload),
            "proposal": {"label": "yes", "annotation": {}},
            "model_family": "synthetic-proposer-family", "score": 0.9,
        })
    result = {
        "schema_version": "railway-review-bundle-v1", "bundle_id": "synthetic-LA",
        "assignee_role": "labeller-1", "created_utc": "2026-11-15T08:00:00Z", "items": items,
    }
    result["sha256"] = digest(result)
    return result


def reseal(bundle):
    result = copy.deepcopy(bundle)
    for item in result["items"]:
        item["payload_sha256"] = digest(item["payload"])
    result.pop("sha256", None)
    result["sha256"] = digest(result)
    return result


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as playwright:
        executable = os.environ.get("LA_CHROMIUM_EXECUTABLE")
        if not executable:
            cached = sorted((Path.home() / "Library/Caches/ms-playwright").glob("chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
            executable = str(cached[-1]) if cached else None
        browser = playwright.chromium.launch(executable_path=executable, headless=True)
        yield browser
        browser.close()


@pytest.fixture
def context(browser):
    context = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 1000})
    yield context
    context.close()


@pytest.fixture
def built(tmp_path):
    def build(bundle, mode="pairs", **kwargs):
        from labelling.build_pages import build_page

        target = tmp_path / f"{mode}.html"
        build_page(bundle, target, mode=mode, **kwargs)
        return target
    return build


@pytest.fixture
def page(context):
    page = context.new_page()
    yield page
    page.close()


def export_return(page, tmp_path):
    with page.expect_download() as downloaded:
        page.get_by_role("button", name="Export JSON", exact=True).click()
    path = tmp_path / "return.json"
    downloaded.value.save_as(path)
    return json.loads(path.read_text())
