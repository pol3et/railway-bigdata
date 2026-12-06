#!/usr/bin/env python3
"""Build the standalone golden round 2 labelling page.

Usage:
    python3 build_page.py              # cases-redo/projects/new.json -> golden-round-2.html
    python3 build_page.py --fixture    # fixture-cases.json -> golden-round-2.practice.html
    python3 build_page.py --validate-answers FILE   # check an exported answers file

Standard library only (Python 3.9 compatible). The output is deterministic.
"""
import argparse
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PARTS = [
    ("redo", "Asked again", "cases-redo.json"),
    ("projects", "Railway projects", "cases-projects.json"),
    ("new", "New questions", "cases-new.json"),
    ("scope", "Outside our topic", "cases-scope.json"),
]
PLACEHOLDER = "__GOLDEN_DATA__"
MAX_BYTES = 2 * 1024 * 1024


# ---------------------------------------------------------------- mini JSON Schema validator
def _type_ok(value, name):
    if name == "string":
        return isinstance(value, str)
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    raise ValueError("unsupported type " + name)


def _resolve(ref, root):
    if not ref.startswith("#/"):
        raise ValueError("unsupported $ref " + ref)
    node = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def check(value, schema, root, path, errors):
    """Validate value against the JSON Schema subset used by our two schema files."""
    if "$ref" in schema:
        check(value, _resolve(schema["$ref"], root), root, path, errors)
        return
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, n) for n in names):
            errors.append("%s: expected %s" % (path, "/".join(names)))
            return
    if "const" in schema and value != schema["const"]:
        errors.append("%s: must be %r" % (path, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        errors.append("%s: %r not one of %s" % (path, value, schema["enum"]))
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append("%s: too short" % path)
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append("%s: does not match %s" % (path, schema["pattern"]))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append("%s: below minimum" % path)
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append("%s: needs at least %d items" % (path, schema["minItems"]))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append("%s: at most %d items" % (path, schema["maxItems"]))
        if "items" in schema:
            for i, item in enumerate(value):
                check(item, schema["items"], root, "%s[%d]" % (path, i), errors)
    if isinstance(value, dict):
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            errors.append("%s: too few properties" % path)
        for key in schema.get("required", []):
            if key not in value:
                errors.append("%s: missing %s" % (path, key))
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value:
                check(value[key], sub, root, "%s.%s" % (path, key), errors)
        extra = schema.get("additionalProperties", True)
        for key in value:
            if key in props:
                continue
            if extra is False:
                errors.append("%s: unexpected field %s" % (path, key))
            elif isinstance(extra, dict):
                check(value[key], extra, root, "%s.%s" % (path, key), errors)
    if "oneOf" in schema:
        hits = 0
        for sub in schema["oneOf"]:
            sub_errors = []
            check(value, sub, root, path, sub_errors)
            if not sub_errors:
                hits += 1
        if hits != 1:
            errors.append("%s: must match exactly one alternative (matched %d)" % (path, hits))
    for sub in schema.get("allOf", []):
        check(value, sub, root, path, errors)
    if "if" in schema:
        cond_errors = []
        check(value, schema["if"], root, path, cond_errors)
        if not cond_errors and "then" in schema:
            check(value, schema["then"], root, path, errors)


def load_schema(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return json.load(fh)


def schema_errors(value, schema_name):
    schema = load_schema(schema_name)
    errors = []
    check(value, schema, schema, "$", errors)
    return errors


def case_rule_errors(case_file):
    """Rules the contract states in prose and JSON Schema cannot express."""
    errors = []
    part = case_file.get("part")
    for case in case_file.get("cases", []):
        cid = case.get("id", "?")
        if not cid.startswith("r2-%s-" % part):
            errors.append("%s: id must start with r2-%s-" % (cid, part))
        origin = case.get("origin", {})
        if part == "redo" and origin.get("kind") != "redo":
            errors.append("%s: redo case needs origin.kind redo" % cid)
        opts = case.get("options", [])
        ids = [o.get("id") for o in opts]
        if len(set(ids)) != len(ids):
            errors.append("%s: duplicate option ids" % cid)
        if "other" not in ids:
            errors.append("%s: options must include other" % cid)
        sids = [s.get("id") for s in case.get("sources", [])]
        if len(set(sids)) != len(sids):
            errors.append("%s: duplicate source ids" % cid)
        for src in case.get("sources", []):
            where = "%s/%s" % (cid, src.get("id"))
            if src.get("excerpt_en") and not src.get("translation_note"):
                errors.append("%s: excerpt_en needs translation_note" % where)
            if src.get("excerpt_lang") != "en" and src.get("excerpt_original") and not src.get("excerpt_en"):
                errors.append("%s: non-English excerpt needs excerpt_en" % where)
            if not src.get("excerpt_original") and not src.get("table"):
                errors.append("%s: needs excerpt_original or table" % where)
            table = src.get("table")
            if table:
                width = len(table.get("columns", []))
                for r, row in enumerate(table.get("rows", [])):
                    if len(row) != width:
                        errors.append("%s: table row %d has %d cells, expected %d" % (where, r, len(row), width))
        user_side = (case.get("extra") or {}).get("attack_location") == "user_question"
        if case.get("answer_kind") == "attack" and not user_side and not any(s.get("planted_instruction") for s in case.get("sources", [])):
            errors.append("%s: attack case needs a planted_instruction" % cid)
    return errors


# ---------------------------------------------------------------- build
def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def read_case_files(fixture):
    """Return list of (part, title, case_file_dict, sha256_of_source)."""
    found = []
    if fixture:
        path = os.path.join(HERE, "fixture-cases.json")
        with open(path, "rb") as fh:
            raw = fh.read()
        files = json.loads(raw.decode("utf-8"))["files"]
        for part, title, _name in PARTS:
            if part in files:
                found.append((part, title, files[part], sha256_hex(canonical(files[part]).encode("utf-8"))))
        return found
    for part, title, name in PARTS:
        path = os.path.join(HERE, name)
        if os.path.exists(path):
            with open(path, "rb") as fh:
                raw = fh.read()
            found.append((part, title, json.loads(raw.decode("utf-8")), sha256_hex(raw)))
    return found


def build(fixture=False, template_path=None, quiet=True):
    """Return (html_text, data_dict). Raises ValueError listing every problem."""
    found = read_case_files(fixture)
    if not found:
        raise ValueError("no case files found (cases-redo.json, cases-projects.json, cases-new.json)")
    problems = []
    seen = {}
    parts = []
    case_files = {}
    for part, title, case_file, sha in found:
        errs = schema_errors(case_file, "cases.schema.json") + case_rule_errors(case_file)
        problems.extend("%s: %s" % (part, e) for e in errs)
        if case_file.get("part") != part:
            problems.append("%s: file says part %r" % (part, case_file.get("part")))
        for case in case_file.get("cases", []):
            if case.get("id") in seen:
                problems.append("duplicate case id %s" % case.get("id"))
            seen[case.get("id")] = True
        parts.append({"part": part, "title": title, "cases": case_file.get("cases", [])})
        case_files[part] = sha
    if problems:
        raise ValueError("case files do not validate:\n  " + "\n  ".join(problems[:40]))
    body = {"parts": parts, "case_files": case_files}
    page_sha = sha256_hex(canonical(body).encode("utf-8"))
    data = {
        "build": {"page_build_sha256": page_sha, "case_files": case_files, "practice": bool(fixture)},
        "parts": parts,
    }
    payload = canonical(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    with open(template_path or os.path.join(HERE, "template.html"), encoding="utf-8") as fh:
        template = fh.read()
    if template.count(PLACEHOLDER) != 1:
        raise ValueError("template must contain exactly one %s" % PLACEHOLDER)
    html = template.replace(PLACEHOLDER, payload)
    if len(html.encode("utf-8")) > MAX_BYTES:
        raise ValueError("page is over 2 MB")
    return html, data


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fixture", action="store_true", help="build the practice page from fixture-cases.json")
    ap.add_argument("--out", help="output path (default: golden-round-2[.practice].html next to this script)")
    ap.add_argument("--validate-answers", metavar="FILE", help="validate an exported answers JSON and exit")
    args = ap.parse_args(argv)
    if args.validate_answers:
        with open(args.validate_answers, encoding="utf-8") as fh:
            errs = schema_errors(json.load(fh), "answers.schema.json")
        if errs:
            print("INVALID\n  " + "\n  ".join(errs))
            return 1
        print("answers file is valid")
        return 0
    try:
        html, data = build(fixture=args.fixture)
    except ValueError as exc:
        print("build failed: %s" % exc, file=sys.stderr)
        return 1
    out = args.out or os.path.join(HERE, "golden-round-2.practice.html" if args.fixture else "golden-round-2.html")
    raw = html.encode("utf-8")
    with open(out, "wb") as fh:
        fh.write(raw)
    n = sum(len(p["cases"]) for p in data["parts"])
    print("wrote %s (%d cases, %d bytes, sha256 %s)" % (out, n, len(raw), sha256_hex(raw)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
