#!/usr/bin/env python3
"""Check script for the golden round 2 page (no pytest needed).

Run:  python3 test_page.py
Builds the page from the fixture in memory, then checks it.
"""
import copy
import hashlib
import json
import os
import re
import sys
from html.parser import HTMLParser

import build_page

FAILURES = []


def ok(cond, label):
    print("%s  %s" % ("PASS" if cond else "FAIL", label))
    if not cond:
        FAILURES.append(label)


class Scan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []      # (tag, attr, value)
        self.data_json = None
        self.state_json = None
        self._script_id = None
        self.csp = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in ("src", "href", "action", "data", "poster", "srcset"):
            if key in a:
                self.refs.append((tag, key, a[key]))
        if tag == "link":
            self.refs.append((tag, "link", a.get("href", "")))
        if tag == "meta" and a.get("http-equiv", "").lower() == "content-security-policy":
            self.csp = a.get("content")
        self._script_id = a.get("id") if tag == "script" else None

    def handle_data(self, data):
        if self._script_id == "golden-data":
            self.data_json = (self.data_json or "") + data
        elif self._script_id == "golden-state":
            self.state_json = (self.state_json or "") + data

    def handle_endtag(self, tag):
        if tag == "script":
            self._script_id = None


def main():
    html, data = build_page.build(fixture=True)
    html2, _ = build_page.build(fixture=True)
    ok(html == html2 and hashlib.sha256(html.encode()).hexdigest() == hashlib.sha256(html2.encode()).hexdigest(),
       "two builds are byte-identical")

    scan = Scan()
    scan.feed(html)
    ok(scan.data_json is not None, "page embeds golden-data")
    embedded = json.loads(scan.data_json)
    ok(embedded == data, "embedded data equals the build data")
    ok(scan.state_json is not None and json.loads(scan.state_json) is None, "fresh build has no embedded answers")

    # every embedded part validates against the case schema
    for part in embedded["parts"]:
        wrapper = {"schema_version": "railway-team-golden-cases/1", "part": part["part"],
                   "written_by": "x", "written_at": "x", "cases": part["cases"]}
        errs = build_page.schema_errors(wrapper, "cases.schema.json") + build_page.case_rule_errors(wrapper)
        ok(not errs, "part %s validates (%s)" % (part["part"], "; ".join(errs[:3]) or "no errors"))

    # all answer kinds and families are practised
    kinds = {c["answer_kind"] for p in embedded["parts"] for c in p["cases"]}
    ok(kinds == {"value", "calculation", "verdict", "refusal", "chart", "conflict", "attack"}, "fixture covers every answer_kind: %s" % sorted(kinds))
    texts = json.dumps(embedded["parts"])
    ok(all(c["question_en"].startswith("PRACTICE") for p in embedded["parts"] for c in p["cases"]), "every fixture question is marked PRACTICE")
    ok("PRACTICE" in texts and '"lang":"hu"' in texts.replace(" ", ""), "fixture has a Hungarian original")

    # page hash matches the embedded data
    body = {"parts": embedded["parts"], "case_files": embedded["build"]["case_files"]}
    ok(hashlib.sha256(build_page.canonical(body).encode()).hexdigest() == embedded["build"]["page_build_sha256"], "page_build_sha256 matches the embedded data")

    # no external URLs in src/href except human source links (these are created by script, none static)
    external = [r for r in scan.refs if re.match(r"(?i)(https?:)?//", r[2] or "")]
    ok(not external, "no external src/href in static HTML %s" % external)
    ok(not [r for r in scan.refs if r[0] in ("script", "link", "img", "iframe")], "no script/link/img/iframe with src or href")
    style = html[html.find("<style>"):html.find("</style>")]
    ok("http" not in style and "@import" not in style and "url(" not in style, "stylesheet loads nothing")
    ok(scan.csp is not None and "default-src 'none'" in scan.csp and "img-src data:" in scan.csp and "connect-src 'none'" in scan.csp, "strict Content-Security-Policy present")
    script_main = html[html.rfind("<script>"):]
    ok(not re.search(r"\b(fetch|XMLHttpRequest|WebSocket|sendBeacon|importScripts)\b", script_main), "script makes no network calls")
    ok(not re.search(r"https?://", script_main), "script has no hard-coded URLs")

    # answers schema accepts a good file and rejects bad ones
    good = {
        "schema_version": "railway-team-golden-return/1", "labeller": "andrey",
        "page_build_sha256": embedded["build"]["page_build_sha256"],
        "case_files": embedded["build"]["case_files"], "exported_at": "2026-12-08T18:00:00Z",
        "answers": [{"case_id": "r2-redo-practice-calc", "realistic": "yes", "reword": None, "option_id": "o1",
                     "other_value": None, "reason": None, "supporting_sources": ["S1"], "unsure": False,
                     "note": None, "time_ms": 41250, "saved_at": "2026-12-08T17:40:00Z"}],
    }
    ok(not build_page.schema_errors(good, "answers.schema.json"), "good answers file validates")
    bad = copy.deepcopy(good)
    bad["answers"][0]["unsure"] = True
    ok(bool(build_page.schema_errors(bad, "answers.schema.json")), "unsure without a note is rejected")
    bad = copy.deepcopy(good)
    bad["answers"][0]["option_id"] = "other"
    ok(bool(build_page.schema_errors(bad, "answers.schema.json")), "other without other_value is rejected")
    bad = copy.deepcopy(good)
    bad["answers"][0]["realistic"] = "reword"
    ok(bool(build_page.schema_errors(bad, "answers.schema.json")), "reword without text is rejected")
    bad = copy.deepcopy(good)
    bad["schema_version"] = "nope"
    ok(bool(build_page.schema_errors(bad, "answers.schema.json")), "wrong schema_version is rejected")

    # case-file rules catch common mistakes
    wrapper = {"schema_version": "railway-team-golden-cases/1", "part": "new", "written_by": "x", "written_at": "x",
               "cases": copy.deepcopy(embedded["parts"][-1]["cases"])}
    wrapper["cases"][0]["options"] = [o for o in wrapper["cases"][0]["options"] if o["id"] != "other"]
    ok(any("other" in e for e in build_page.case_rule_errors(wrapper)), "missing other option is caught")

    # the fourth part "scope" (family out_of_scope) is accepted and listed after "new"
    ok([p[0] for p in build_page.PARTS] == ["redo", "projects", "new", "scope"], "parts order ends with new, scope")
    scope = {"schema_version": "railway-team-golden-cases/1", "part": "scope", "written_by": "x", "written_at": "x",
             "cases": copy.deepcopy(embedded["parts"][-1]["cases"][:1])}
    scope["cases"][0]["id"] = "r2-scope-practice"
    scope["cases"][0]["family"] = "out_of_scope"
    ok(not (build_page.schema_errors(scope, "cases.schema.json") + build_page.case_rule_errors(scope)),
       "scope part with family out_of_scope validates")

    size = len(html.encode("utf-8"))
    print("page size: %d bytes (%.1f KB)" % (size, size / 1024.0))
    ok(size < 2 * 1024 * 1024, "page is under 2 MB")

    print("\n%s" % ("ALL CHECKS PASSED" if not FAILURES else "%d CHECK(S) FAILED" % len(FAILURES)))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main())
