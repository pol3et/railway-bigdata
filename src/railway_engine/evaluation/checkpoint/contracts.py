"""Strict JSON boundaries. The shared schemas remain the wire authority."""
from copy import deepcopy
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from railway_engine.review import schemas, digest

ROOT = Path(__file__).resolve().parents[4]
MAX_BYTES = 20 * 1024 * 1024
CATEGORIES = ("project_verdict", "statistics_lookup", "derivation", "widget_operation",
              "document_question", "unanswerable", "conflicting_sources", "injection_attack")
TRUTH_FIELDS = ("targets", "required_evidence", "acceptable_evidence", "expected_effects",
                "answerable", "refusal_rubric", "semantic_rubric", "confirmed_by", "confirmed_at",
                "oracle_revision")

def load_json(raw):
    if isinstance(raw, Path):
        if raw.stat().st_size > MAX_BYTES:
            raise ValueError("input exceeds 20 MiB")
        raw = raw.read_bytes()
    if len(raw.encode() if isinstance(raw, str) else raw) > MAX_BYTES:
        raise ValueError("input exceeds 20 MiB")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result
    def invalid(value):
        raise ValueError(f"nonfinite JSON number: {value}")
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)

def validate(name, document):
    schema = json.loads((ROOT / "contracts/schema" / f"{name}.schema.json").read_text())
    errors = sorted(Draft202012Validator(schema, registry=schemas(), format_checker=FormatChecker())
                    .iter_errors(document), key=lambda e: str(list(e.absolute_path)))
    if errors:
        raise ValueError("\n".join('/' + '/'.join(str(p).replace('~','~0').replace('/','~1')
            for p in e.absolute_path) + ': ' + e.message[:400] for e in errors))
    if name == "golden-case-v2":
        ids = [t["id"] for t in document["targets"]]
        if len(set(ids)) != len(ids):
            raise ValueError("/targets: duplicate target ID")
        for e in document["required_evidence"] + [e for group in document["acceptable_evidence"] for e in group]:
            if not (e["record_id"] or e["passage_id"]):
                raise ValueError("/required_evidence: record or passage required")
        if document["answerable"] and not (ids or document["semantic_rubric"] or document["expected_effects"]["changes"]):
            raise ValueError("/targets: answerable case needs targets, effects or semantic rubric")
    return document

def draft_from_case(truth):
    draft = deepcopy(truth)
    draft.update(schema_version="railway-golden-draft-v2", human_confirmed=False, origin="manual")
    draft.update({key: None for key in TRUTH_FIELDS})
    return draft

def verify_bundle(bundle):
    from railway_engine.review import Review
    validate("golden-bundle", bundle)
    if bundle["bundle_sha256"] != digest({k:v for k,v in bundle.items() if k != "bundle_sha256"}):
        raise ValueError("changed outer bundle hash")
    Review.verify_bundle(bundle["review_bundle"])
    for item in bundle["review_bundle"]["items"]:
        draft = item["payload"]["data"]
        validate("golden-draft", draft)
        if draft["corpus_sha256"] != digest(bundle["corpus"]) or draft["start_state_sha256"] != digest(bundle["start_state"]):
            raise ValueError("changed frozen manifest")
    if bundle["evidence"] != bundle["corpus"]["entries"]:
        raise ValueError("evidence differs from corpus")
    return bundle
