#!/usr/bin/env python3
"""Build the offline findings form for the testing round.

Usage:
  python3 build_form.py              # question-script.json -> findings-form.html
  python3 build_form.py --fixture    # fixture-script.json  -> findings-form.practice.html
  python3 build_form.py --check-export FILE.json   # validate an exported findings file

Standard library only (Python 3.9 compatible). The JSON Schema check below covers
the keywords used by the two schema files in this folder.
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLACEHOLDER = "/*SCRIPT_JSON*/"


def _type_ok(value, name):
    if name == "string":
        return isinstance(value, str)
    if name == "null":
        return value is None
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "boolean":
        return isinstance(value, bool)
    return False


def validate(value, schema, path="$"):
    """Return a list of error strings (empty when valid)."""
    errors = []
    if "const" in schema and value != schema["const"]:
        errors.append("%s: must be %r" % (path, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        errors.append("%s: %r is not one of %s" % (path, value, schema["enum"]))
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, t) for t in types):
            errors.append("%s: expected %s, got %s" % (path, "/".join(types), type(value).__name__))
            return errors
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append("%s: shorter than %d" % (path, schema["minLength"]))
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append("%s: %r does not match %s" % (path, value, schema["pattern"]))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if "items" in schema:
            for i, item in enumerate(value):
                errors.extend(validate(item, schema["items"], "%s[%d]" % (path, i)))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append("%s: missing %s" % (path, key))
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append("%s: unexpected %s" % (path, key))
        for key, sub in props.items():
            if key in value:
                errors.extend(validate(value[key], sub, "%s.%s" % (path, key)))
    return errors


def load_schema(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def check_script(script):
    errors = validate(script, load_schema("question-script.schema.json"))
    seen = []
    for fam in script.get("families", []) if isinstance(script, dict) else []:
        for q in fam.get("questions", []):
            qid = q.get("id")
            if qid in seen:
                errors.append("duplicate question id %s" % qid)
            if q.get("lang") != "en" and not q.get("text_en"):
                errors.append("%s: text_en required when lang is not en" % qid)
            fu = q.get("follow_up_of")
            if fu is not None and fu not in seen:
                errors.append("%s: follow_up_of %s is not an earlier question" % (qid, fu))
            seen.append(qid)
    return errors


def check_export(data):
    errors = validate(data, load_schema("findings.schema.json"))
    if not errors:
        if not data["asked"] and not data["findings"]:
            errors.append("export is empty")
        fq = set(f["question_id"] for f in data["findings"] if f["question_id"])
        for a in data["asked"]:
            if a["status"] == "finding" and a["question_id"] not in fq:
                errors.append("%s has status finding but no finding" % a["question_id"])
    return errors


def embed(script):
    text = json.dumps(script, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    # keep the text safe inside a script element
    text = text.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return text


def build(script_path, out_path):
    script = json.loads(script_path.read_text(encoding="utf-8"))
    errors = check_script(script)
    if errors:
        print("Invalid question script %s:" % script_path.name)
        for e in errors:
            print("  - " + e)
        return 1
    template = (HERE / "findings-template.html").read_text(encoding="utf-8")
    if template.count(PLACEHOLDER) != 1:
        print("Template must contain exactly one %s" % PLACEHOLDER)
        return 1
    html = template.replace(PLACEHOLDER, embed(script))
    out_path.write_text(html, encoding="utf-8")
    nq = sum(len(f["questions"]) for f in script["families"])
    print("Wrote %s (%d bytes, %d families, %d questions)" % (out_path.name, len(html.encode("utf-8")), len(script["families"]), nq))
    return 0


def main(argv):
    if len(argv) >= 2 and argv[0] == "--check-export":
        data = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        errors = check_export(data)
        if errors:
            print("INVALID")
            for e in errors:
                print("  - " + e)
            return 1
        print("VALID railway-findings/1: %d asked, %d findings" % (len(data["asked"]), len(data["findings"])))
        return 0
    if "--fixture" in argv:
        return build(HERE / "fixture-script.json", HERE / "findings-form.practice.html")
    script_path = HERE / "question-script.json"
    if not script_path.exists():
        print("question-script.json not found. Use --fixture for the practice form.")
        return 1
    return build(script_path, HERE / "findings-form.html")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
