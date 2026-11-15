"""LP -> G -> H -> LA -> keyboard confirmation -> H, all synthetic."""

import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright
from .test_prelabel import run

from labelling.build_pages import build_page


def test_real_correct_click_and_blind_page(lp, env):
    item = env.item()
    run(lp, env, item)
    bundle = lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="assisted")[
        "bundle"
    ]
    target = build_page(
        bundle, env.tmp / "assisted.html", mode="cases", reviewer_id=env.reviewer
    )
    with sync_playwright() as playwright:
        cached = sorted(
            (Path.home() / "Library/Caches/ms-playwright").glob(
                "chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
            )
        )
        executable = os.environ.get("LP_CHROMIUM_EXECUTABLE") or (
            str(cached[-1]) if cached else None
        )
        with playwright.chromium.launch(
            executable_path=executable, headless=True
        ) as browser:
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            page.set_default_timeout(5000)
            network = []
            page.on("request", lambda request: network.append(request.url))
            page.goto(target.as_uri())
            page.keyboard.press("c")
            assert page.locator("#count").inner_text() == "1 / 1 saved"
            with page.expect_download() as download:
                page.get_by_role("button", name="Export JSON", exact=True).click()
            path = env.tmp / "return.json"
            download.value.save_as(path)
            labels = json.loads(path.read_text())
            row = labels["sessions"][0]["labels"][0]
            assert row["human_confirmed"] is True and row["confirmation"] == "correct"
            assert env.api.as_actor(env.reviewer).import_return(labels)["accepted"] == 1
            from railway_engine.review import digest

            blind = lp.prepare_audit(env.api, digest(labels), assignee=env.owner)[
                "bundle"
            ]
            target = build_page(
                blind, env.tmp / "blind.html", mode="cases", reviewer_id=env.owner
            )
            page.goto(target.as_uri())
            data = json.loads(page.locator("#bundle-data").text_content())["bundle"]
            assert "prelabel" not in json.dumps(data)
            assert (
                data["items"][0]["payload"]["data"]["expected_answer"]["claims"] == []
            )
            assert page.get_by_role("button", name="Correct [C]").is_hidden()
            assert all(url.startswith(("file:", "blob:", "data:")) for url in network)
