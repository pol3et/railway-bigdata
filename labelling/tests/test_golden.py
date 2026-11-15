"""U8/U9/U23: typed independent truth, offline export/resume and inert source text."""
import json
from pathlib import Path
import pytest
from labelling.build_pages import build_golden_page

def test_empty_shell_loads_no_network(tmp_path, page):
    built=build_golden_page(tmp_path / "golden.html")
    page.goto(built.as_uri())
    assert page.locator('#bundle-file').count()==1
    assert page.locator('#golden-title').inner_text()=="Independent golden cases"
    assert page.locator('#export-truth').is_disabled()

def test_browser_hash_parity(tmp_path,page):
    from railway_engine.review import digest
    page.goto(build_golden_page(tmp_path / "golden.html").as_uri())
    value={"ű":"Österreich","small":0.00000001,"zero":-0.0,"array":[True,None]}
    assert page.evaluate("async v => goldenDigest(v)",value)==digest(value)
