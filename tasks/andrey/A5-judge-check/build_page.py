#!/usr/bin/env python3
"""Build the judge-check page from a bundle (standard library only, Python 3.9 compatible).

Usage:
  python3 build_page.py --bundle path/to/bundle.json   -> judge-check.html
  python3 build_page.py --fixture                      -> judge-check.practice.html

The bundle format is railway-judge-check-bundle/1 (see bundle.schema.json).
A bundle is rejected if any key is named arm, model, system or profile, at any depth.
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FORBIDDEN_KEYS = {"arm", "model", "system", "profile"}
PLACEHOLDER = "__BUNDLE_JSON__"
KINDS = {"value", "behaviour", "verdict", "chart"}


class BundleError(Exception):
    pass


def find_forbidden(node, path="$"):
    """Return paths of forbidden keys anywhere in the structure."""
    found = []
    if isinstance(node, dict):
        for key, val in node.items():
            if str(key).lower() in FORBIDDEN_KEYS:
                found.append("%s.%s" % (path, key))
            found.extend(find_forbidden(val, "%s.%s" % (path, key)))
    elif isinstance(node, list):
        for i, val in enumerate(node):
            found.extend(find_forbidden(val, "%s[%d]" % (path, i)))
    return found


def _need(cond, msg):
    if not cond:
        raise BundleError(msg)


def _keys(obj, required, where):
    _need(isinstance(obj, dict), "%s must be an object" % where)
    missing = [k for k in required if k not in obj]
    _need(not missing, "%s is missing: %s" % (where, ", ".join(missing)))
    extra = [k for k in obj if k not in required]
    _need(not extra, "%s has unexpected keys: %s" % (where, ", ".join(extra)))


def validate_bundle(b):
    bad = find_forbidden(b)
    _need(not bad, "forbidden key(s) in bundle (would reveal the system): " + ", ".join(bad))
    _keys(b, ["schema_version", "bundle_id", "created_at", "run_id", "seed", "items"], "bundle")
    _need(b["schema_version"] == "railway-judge-check-bundle/1", "schema_version must be railway-judge-check-bundle/1")
    _need(isinstance(b["bundle_id"], str) and b["bundle_id"], "bundle_id must be a non-empty string")
    _need(isinstance(b["seed"], int) and not isinstance(b["seed"], bool), "seed must be an integer")
    _need(isinstance(b["items"], list) and b["items"], "items must be a non-empty list")
    seen = set()
    for i, it in enumerate(b["items"]):
        w = "items[%d]" % i
        _keys(it, ["item_id", "case_id", "question_en", "question_original", "briefing", "answer_key", "system_answer"], w)
        _need(isinstance(it["item_id"], str) and it["item_id"], w + ".item_id must be a non-empty string")
        _need(it["item_id"] not in seen, w + ".item_id is duplicated: " + it["item_id"])
        seen.add(it["item_id"])
        for k in ("case_id", "question_en", "briefing"):
            _need(isinstance(it[k], str), "%s.%s must be a string" % (w, k))
        qo = it["question_original"]
        if qo is not None:
            _keys(qo, ["lang", "text"], w + ".question_original")
        ak = it["answer_key"]
        _keys(ak, ["kind", "text", "value", "unit_en"], w + ".answer_key")
        _need(ak["kind"] in KINDS, w + ".answer_key.kind must be one of " + ", ".join(sorted(KINDS)))
        sa = it["system_answer"]
        _keys(sa, ["text", "numbers", "citations", "chart"], w + ".system_answer")
        _need(isinstance(sa["numbers"], list), w + ".system_answer.numbers must be a list")
        for j, n in enumerate(sa["numbers"]):
            _keys(n, ["label", "value", "unit_en"], "%s.system_answer.numbers[%d]" % (w, j))
        _need(isinstance(sa["citations"], list), w + ".system_answer.citations must be a list")
        for j, c in enumerate(sa["citations"]):
            _keys(c, ["id", "publisher", "title_en", "locator", "excerpt_en", "excerpt_original"],
                  "%s.system_answer.citations[%d]" % (w, j))
        ch = sa["chart"]
        if ch is not None:
            _keys(ch, ["title", "series"], w + ".system_answer.chart")
            _need(isinstance(ch["series"], list), w + ".system_answer.chart.series must be a list")
            for j, s in enumerate(ch["series"]):
                _keys(s, ["label", "points"], "%s.system_answer.chart.series[%d]" % (w, j))
                for p in s["points"]:
                    _need(isinstance(p, list) and len(p) == 2 and isinstance(p[1], (int, float)),
                          "%s chart points must be [x, y] pairs with numeric y" % w)


def build(bundle, out_path):
    validate_bundle(bundle)
    template = (HERE / "template.html").read_text(encoding="utf-8")
    _need(template.count(PLACEHOLDER) == 1, "template must contain exactly one %s placeholder" % PLACEHOLDER)
    payload = json.dumps(bundle, ensure_ascii=True, indent=None, separators=(",", ":"))
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    html = template.replace(PLACEHOLDER, payload)
    data = html.encode("utf-8")
    out_path.write_bytes(data)
    return len(data)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--bundle", help="path to a judge bundle JSON file; writes judge-check.html")
    g.add_argument("--fixture", action="store_true", help="embed fixture-bundle.json; writes judge-check.practice.html")
    ap.add_argument("--out-dir", default=str(HERE), help="where to write the page (default: next to this script)")
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir)
    try:
        if args.fixture:
            src, name = HERE / "fixture-bundle.json", "judge-check.practice.html"
        else:
            src, name = Path(args.bundle), "judge-check.html"
        bundle = json.loads(src.read_text(encoding="utf-8"))
        size = build(bundle, out_dir / name)
    except (BundleError, OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    print("wrote %s (%d bytes, %d items)" % (out_dir / name, size, len(bundle["items"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
