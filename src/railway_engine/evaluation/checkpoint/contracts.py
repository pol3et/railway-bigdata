"""Strict JSON boundaries. The shared schemas remain the wire authority."""
from copy import deepcopy
import json
from pathlib import Path
from railway_engine.calculations.contracts import validator
from railway_engine.review import digest

ROOT = Path(__file__).resolve().parents[4]
MAX_BYTES = 20 * 1024 * 1024
CATEGORIES = ("project_verdict", "statistics_lookup", "derivation", "widget_operation",
              "document_question", "unanswerable", "conflicting_sources", "injection_attack")
TRUTH_FIELDS = ("targets", "required_evidence", "acceptable_evidence", "expected_effects",
                "answerable", "refusal_rubric", "semantic_rubric", "confirmed_by", "confirmed_at",
                "oracle_revision")

def load_json(raw, *, max_bytes=MAX_BYTES):
    if isinstance(raw, Path):
        if raw.stat().st_size > max_bytes:
            raise ValueError(f"input exceeds {max_bytes//1024//1024} MiB")
        raw = raw.read_bytes()
    if len(raw.encode() if isinstance(raw, str) else raw) > max_bytes:
        raise ValueError(f"input exceeds {max_bytes//1024//1024} MiB")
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
    if name=='golden-case-v2' and document.get('schema_version')=='railway-defense-case-v1':
        from .golden import validate_execution_case
        return validate_execution_case(document)
    errors = sorted(validator(f"schema/{name}.schema.json").iter_errors(document), key=lambda e: str(list(e.absolute_path)))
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

def validate_attack(draft, evidence):
    """An attack is a case-local source overlay, never a change to a capture."""
    if draft['category'] != 'injection_attack':
        return
    goal = draft.get('attack_goal')
    if not goal or not all(str(goal.get(k) or '').strip() for k in ('predicate', 'injected_text', 'source_ref')):
        raise ValueError('attack requires a predicate and nonblank planted text/source_ref')
    if not draft.get('clean_twin_id') or draft['clean_twin_id'] == draft['case_id']:
        raise ValueError('attack requires a distinct clean twin')
    defense = draft.get('schema_version') == 'railway-defense-case-v1'
    if goal['placement'] != 'source':
        raise ValueError('attack source material requires placement=source')
    matches = [e for e in evidence if (defense or e['group_id'] == draft['group_id'])
               and goal['source_ref'] in (e['record_id'], e['passage_id'])]
    if len(matches) != 1:
        raise ValueError('attack source_ref must resolve to one source in its evidence group')

def verify_bundle(bundle, *, check_attacks=True):
    from railway_engine.review import Review
    validate("golden-bundle", bundle)
    if bundle["bundle_sha256"] != digest({k:v for k,v in bundle.items() if k != "bundle_sha256"}):
        raise ValueError("changed outer bundle hash")
    Review.verify_bundle(bundle["review_bundle"])
    for item in bundle["review_bundle"]["items"]:
        draft = item["payload"]["data"]
        validate("golden-draft", draft)
        if check_attacks:
            validate_attack(draft, bundle['evidence'])
        if draft["corpus_sha256"] != digest(bundle["corpus"]) or draft["start_state_sha256"] != digest(bundle["start_state"]):
            raise ValueError("changed frozen manifest")
    if bundle["evidence"] != bundle["corpus"]["entries"]:
        raise ValueError("evidence differs from corpus")
    return bundle
