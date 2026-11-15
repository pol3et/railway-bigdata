from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_publication import publication


def test_parse_job_publishes_and_continues_under_same_fence(publication,parser,db,handoff,hints,policy):
    from railway_engine.documents.parse.service import ParseService
    publisher,draft,images,tables,context,storage=publication
    parser.run_id=draft['parse']['job_id']
    calls=[]
    class Jobs:
        def publication(self,claim): return db.transaction()
        def complete(self,claim,result,*,connection,continuations):
            assert connection is db
            assert db.execute('SELECT count(*) FROM doc.passage').fetchone()[0]>0
            calls.extend(continuations)
    # Context manager must yield the connection, as J's fence does.
    from contextlib import contextmanager
    @contextmanager
    def fence(claim):
        with db.transaction(): yield db
    jobs=Jobs(); jobs.publication=fence
    ctx=SimpleNamespace(jobs=jobs,claim=SimpleNamespace(run={'id':draft['parse']['job_id']}))
    service=ParseService(parser,lambda sha:images,lambda model:tables,lambda connection:publisher,context,
        policy=policy,embedding=dict(embedding_model='synthetic',model_revision='fixture/1',keyword_engine='builtin'),claims=dict(model='synthetic',prompt_version='fixture/1'))
    result=service.run(ctx,handoff)
    assert result['status']=='text_ready'
    assert {x['processor_key'] for x in calls}=={'doc.embed@1','doc.claim_extract@1'}
    assert all(x['priority_class']=='scheduled' for x in calls)


def test_manifest_identity_changes_for_page_selection():
    from railway_engine.documents.parse.jobs import processor_manifests
    manifest=processor_manifests()[1]
    payload=dict(artifact_sha256='a'*64,pages=[1],language_hint='en',doc_type_hint='report',retention='original_bytes',display='full',rights_case='R0')
    first=manifest['idempotency_template'].format_map(payload)
    payload['pages']=[2]
    assert first!=manifest['idempotency_template'].format_map(payload)


def test_cli_component_help(capsys):
    from railway_engine.documents.parse.cli import main
    with pytest.raises(SystemExit) as exc: main(['--help'])
    assert exc.value.code==0
    assert '--manifest' in capsys.readouterr().out
