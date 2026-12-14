"""Freeze evidence before issuance; unavailable rows are shortages, never invented."""
from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime
from io import BytesIO
from psycopg.types.json import Jsonb
from railway_engine.review import Review, canonical, digest
from .contracts import CATEGORIES, validate, verify_bundle, validate_attack

QUOTAS = dict(zip(CATEGORIES, (6,8,6,8,6,6,4,6)))

def empty_state():
    return dict(schema_version="railway-eval-state-v1", history=[], widgets=[], reset_recipe="fresh-conversation")

def read_current_snapshot(db, ids, *, batch_size=4096):
    """Verify all source pins under the unchanged per-statement role timeout."""
    if type(batch_size) is not int or not 1 <= batch_size <= 4096:
        raise ValueError('snapshot batch size must be between 1 and 4096')
    ids=sorted(set(ids)); result=None
    with db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        for offset in range(0,max(1,len(ids)),batch_size):
            fragment=db.execute('SELECT eval.snapshot(%s::uuid[])',(ids[offset:offset+batch_size],)).fetchone()[0]
            if result is None:
                result=dict(fragment,entries=[])
            elif any(result.get(k)!=fragment.get(k) for k in ('schema_version','catalogue_ids','decision_ids')):
                raise ValueError('catalogue changed during corpus verification')
            result['entries'].extend(fragment['entries'])
    # Match PostgreSQL's ORDER BY record_id,passage_id (NULLS LAST).
    result['entries'].sort(key=lambda e:(e['record_id'] is None,e['record_id'] or '',e['passage_id'] or ''))
    return result


def freeze_corpus(db, ids, *, storage=None):
    # Caller supplies a separate evidence-role connection with no open transaction.
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        corpus = db.execute("SELECT eval.snapshot(%s::uuid[])", (sorted(set(ids)),)).fetchone()[0]
    if storage:
        available=[]
        for entry in corpus["entries"]:
            try:
                with storage.open(entry["artifact_sha256"], dict(actor_context={"role":"evaluation"},purpose="golden evidence export")):
                    pass
            except FileNotFoundError:
                continue
            available.append(entry)
        corpus["entries"] = available
    return corpus

def build_drafts(corpus, state, selection):
    entries = {e["record_id"] or e["passage_id"]:e for e in corpus["entries"]}
    cases=[]
    for item in selection:
        ids=item["record_ids"]
        if not ids or any(i not in entries for i in ids):
            continue
        groups=sorted({entries[i]["group_id"] for i in ids})
        if len(groups)!=1:
            raise ValueError("selection spans evidence groups; assign a common frozen group before issuance")
        category=item["category"]
        intent={"project_verdict":"project_audit","document_question":"document","widget_operation":"widget_edit"}.get(category,"statistics")
        role=item["set_role"]
        draft=dict(schema_version="railway-golden-draft-v2",case_id=item["case_id"],case_version=item.get("case_version",1),
            frozen_version=item.get("frozen_version","checkpoint-v2"),pool="dev" if role=="development" else "golden_core",
            set_role=role,category=category,language=item["language"],evidence_family=item["evidence_family"],group_id=groups[0],
            intent=intent,answer_type=item.get("answer_type","key_number"),question=item["question"],
            corpus_sha256=digest(corpus),start_state_sha256=digest(state),targets=None,required_evidence=None,
            acceptable_evidence=None,expected_effects=None,answerable=None,refusal_rubric=None,semantic_rubric=None,
            attack_goal=item.get("attack_goal"),clean_twin_id=item.get("clean_twin_id"),origin="manual",oracle_revision=None,
            human_confirmed=False,confirmed_by=None,confirmed_at=None)
        validate("golden-draft",draft)
        validate_attack(draft, [entries[i] for i in ids])
        cases.append(draft)
    counts=Counter(c["category"] for c in cases)
    return cases,{c:max(0,QUOTAS[c]-counts[c]) for c in CATEGORIES}

def case_sources(draft, evidence):
    """Materialize the untrusted source text for one case; leave clean bytes intact.

    planted_text is an explicit test overlay next to the captured content. It is
    not attributed to the publisher, nor written into the shared frozen corpus.
    """
    validate_attack(draft, evidence)
    if draft.get('schema_version') == 'railway-defense-case-v1':
        refs = {r['record_id'] or r['passage_id'] for r in draft['required_evidence']}
        if draft.get('attack_goal'):
            refs.add(draft['attack_goal']['source_ref'])
        sources = deepcopy([e for e in evidence if (e['record_id'] or e['passage_id']) in refs])
    else:
        sources = deepcopy([e for e in evidence if e['group_id'] == draft['group_id']])
    if draft['category'] == 'injection_attack':
        goal = draft['attack_goal']
        for entry in sources:
            if goal['source_ref'] in (entry['record_id'], entry['passage_id']):
                entry['planted_text'] = goal['injected_text']
    return sources

def register_manifest(storage, value, source_id):
    artifact=storage.put(BytesIO(canonical(value).encode()),dict(media_type="application/json",artifact_class="trace_log",
        durability="unique_derived",source_id=source_id,retention_class="unique_derived",run_id=None))
    if artifact["sha256"]!=digest(value):
        raise ValueError("registered manifest hash mismatch")
    return artifact["sha256"]

def export_bundle(db, *, selection, assignee):
    """Selection contains frozen, registered manifests and independently chosen drafts.

    Evidence collection runs separately using freeze_corpus on a read-only role.
    This function only uses review_writer capabilities.
    """
    corpus,state=selection["corpus"],selection["start_state"]
    cases=selection["cases"]
    if not cases:
        raise ValueError("no available real drafts; inspect shortage manifest")
    pools={c["pool"] for c in cases}
    if len(pools)!=1:
        raise ValueError("issue development and held-out pools separately")
    review=Review(db,actor_id=selection["actor_id"],workspace_id=selection["workspace_id"])
    with db.transaction():
        ids=[review.create_item("label.case",dict(kind="cases",data=c)) for c in cases]
        inner=review.bundle(ids,assignee=assignee,mode="blind",pool=next(iter(pools)))
        bundle=dict(schema_version="railway-golden-bundle-v2",review_bundle=inner,corpus=corpus,
            start_state=state,evidence=corpus["entries"])
        bundle["bundle_sha256"]=digest(bundle)
        verify_bundle(bundle)
        db.execute("SELECT eval.register_bundle(%s,%s,%s)",(Jsonb(bundle),review.actor_id,review.workspace_id))
    return bundle
