"""Published identities still require an admitted evaluation corpus and run."""
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from railway_engine.db.serving import ServingStore
from railway_engine.review import canonical, digest


def register_scope(db, ids, *, context=None):
    """Synthetic trial through existing serving and development admission APIs."""
    corpus = db.execute('SELECT eval.snapshot(%s::uuid[])', (list(ids),)).fetchone()[0]
    if context is None:
        now = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        context = dict(workspace_id=str(db.execute('SELECT id FROM app.workspace LIMIT 1').fetchone()[0]),
            user_id=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1").fetchone()[0]),
            conversation_id=None, agent_run_id=None, task_id=None, turn_id=None, tool_call_id=None,
            idempotency_key=str(uuid4()), origin='chat', base_version=None, task=None,
            source_asof=now, system_asof=now)
        serving = ServingStore(db)
        context['conversation_id'] = str(serving.create_conversation(context, 'Synthetic scope'))
        context['task_id'] = context['turn_id'] = str(uuid4())
        message = serving.append_message(context, dict(role='user', parts=[], client_request_id=str(uuid4())))
        context['agent_run_id'] = str(serving.start_run(context, dict(trigger_message_id=message['id'],
            client_request_id=str(uuid4()), model_profile='synthetic', prompt_profile='evidence',
            budget_profile='standard', prompt_manifest_version='1', runtime_version='test'))['id'])
    truth = dict(case_id=uuid4().hex, case_version=1, corpus_sha256=digest(corpus), start_state_sha256='a'*64)
    db.execute("""INSERT INTO eval.case_pool(case_id,case_version,pool,intent,answer_type,payload,payload_sha256)
        VALUES(%s,1,'dev','document','passage',%s,%s)""", (truth['case_id'], Jsonb(truth), digest(truth)))
    trial = dict(truth, experiment_id='synthetic-scope', arm='lexical', repeat=1,
                 run_id=context['agent_run_id'], case_sha256=digest(truth), config_sha256='b'*64)
    assert db.execute('SELECT eval.claim_development_trial(%s,%s)',
                      (Jsonb(context), Jsonb(trial))).fetchone()[0]['admitted']
    db.commit()
    return context, canonical(corpus)


def read_scope(reader, context, corpus_json, ids):
    return reader.execute('SELECT * FROM agent_v.passage_evidence(%s,%s,%s::uuid[]) ORDER BY id',
                          (Jsonb(context), corpus_json, list(ids))).fetchall()


def test_published_passage_outside_registered_corpus_is_excluded(corpus, reader, db):
    allowed, excluded = corpus[0].passage_ids[:2]
    context, frozen = register_scope(db, [allowed])
    # Both identities really are published and visible to this same reader.
    assert reader.execute('SELECT count(*) FROM agent_v.passages WHERE id=ANY(%s::uuid[])',
                          ([allowed, excluded],)).fetchone()[0] == 2
    evidence_id = db.execute('SELECT evidence_id FROM doc.passage WHERE id=%s', (allowed,)).fetchone()[0]
    assert [r[0] for r in read_scope(reader, context, frozen, [allowed, excluded])] == [evidence_id]
    assert read_scope(reader, context, frozen, [excluded]) == []
    assert read_scope(reader, context, frozen, [allowed, allowed]) == read_scope(reader, context, frozen, [allowed])
    # Replacing the membership document cannot change its admitted hash.
    _, wider = register_scope(db, [allowed, excluded])
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        read_scope(reader, context, wider, [excluded])


@pytest.mark.parametrize('foreign', ['run', 'workspace', 'user', 'control', 'missing'])
def test_foreign_scope_cannot_select_registered_corpus(corpus, reader, db, foreign):
    context, frozen = register_scope(db, corpus[0].passage_ids[:1])
    other, _ = register_scope(db, corpus[0].passage_ids[1:2])
    bad = deepcopy(context)
    if foreign == 'run':
        # A fully valid foreign run must still fail the registered corpus hash,
        # rather than being refused only for a mismatched conversation/run pair.
        bad = other
    elif foreign == 'workspace': bad['workspace_id'] = str(uuid4())
    elif foreign == 'user':
        bad['user_id'] = str(db.execute("SELECT id FROM app.user_account WHERE platform_role='reviewer' LIMIT 1").fetchone()[0])
    elif foreign == 'control': bad.update(origin='control', agent_run_id=None, task_id=None, turn_id=None)
    else: bad['agent_run_id'] = None
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        read_scope(reader, bad, frozen, corpus[0].passage_ids[:1])


def test_scoped_helper_acl_and_definer_path(corpus, db):
    signature = 'agent_v.passage_evidence(jsonb,text,uuid[])'
    secure, settings, owner = db.execute(
        "SELECT prosecdef,proconfig,pg_get_userbyid(proowner) FROM pg_proc WHERE oid=%s::regprocedure",
        (signature,)).fetchone()
    assert secure and owner == 'view_owner'
    assert 'search_path=pg_catalog, pg_temp' in settings
    assert db.execute("SELECT to_regprocedure('agent_v.passage_evidence(uuid[])')").fetchone()[0] is None
    assert db.execute("SELECT has_function_privilege('rail_document_reader',%s,'EXECUTE')", (signature,)).fetchone()[0]
    for role in ('rail_catalog_reader', 'rail_agent_writer', 'rail_eval_runner'):
        assert not db.execute("SELECT has_function_privilege(%s,%s,'EXECUTE')", (role, signature)).fetchone()[0]
    assert not db.execute("SELECT has_table_privilege('rail_document_reader','ops.admin_action','SELECT')").fetchone()[0]
    assert not db.execute("SELECT has_table_privilege('rail_document_reader','raw.evidence','SELECT')").fetchone()[0]
