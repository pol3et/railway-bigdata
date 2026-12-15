"""Document selection precedes family expansion and keeps the hard fences."""
from copy import deepcopy
import json
import pytest
from railway_engine.calculations import CalculationError
from railway_engine.tools.evidence import snapshot


def candidate(identity, *, named=False, identities=45000, metadata_bytes=2000000):
    return dict(document_id=identity,title=identity,named=named,score=0,
                identity_bound=identities,metadata_bound=metadata_bytes)


def test_named_document_is_reserved_before_higher_ranked_documents():
    ranked=[candidate('higher'),candidate('named',named=True),candidate('last')]
    selected,receipt=snapshot.select_documents(ranked,identity_budget=100000,metadata_budget=8000000)
    assert selected==['named','higher']
    assert receipt['considered']==ranked
    assert receipt['excluded']==[dict(document_id='last',reason='snapshot_bound')]
    assert receipt['selected']==selected
    assert receipt['searched_documents']==2 and receipt['total_documents']==3
    assert ranked[0]['document_id']=='higher'


def test_selection_is_repeatable_and_honours_both_bounds():
    ranked=[candidate('a',metadata_bytes=5000000),candidate('b',metadata_bytes=4000000),candidate('c',identities=1,metadata_bytes=1)]
    a=snapshot.select_documents(ranked,identity_budget=100000,metadata_budget=8000000)
    assert a==snapshot.select_documents(deepcopy(ranked),identity_budget=100000,metadata_budget=8000000)
    assert a[0]==['a','c']
    assert snapshot.MAX_IDENTITIES==100000 and snapshot.MAX_METADATA_BYTES==8*1024*1024


def test_named_document_cannot_be_silently_left_out():
    with pytest.raises(CalculationError,match='named document'):
        snapshot.select_documents([candidate('named',named=True,identities=100001)],
                                  identity_budget=100000,metadata_budget=8*1024*1024)


def test_candidate_ranking_is_clock_bound_and_expansion_is_selected_only(document,db):
    from datetime import UTC,datetime,timedelta
    from tests.engine.EP.test_snapshot import context
    first=document.publish('cost overruns')
    document.advance({'passages':first['passages']})
    ctx=context(db);db.commit()
    candidates=db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
        (ctx['source_asof'],ctx['system_asof'],document.id,document.id)).fetchone()[0]
    assert candidates[0]['document_id']==document.id and candidates[0]['named']
    assert candidates==db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
        (ctx['source_asof'],ctx['system_asof'],document.id,document.id)).fetchone()[0]
    db.commit()
    handle=snapshot.freeze(db,ctx,question=document.id,
        expires_at=(datetime.now(UTC)+timedelta(minutes=2)).isoformat())
    saved=snapshot.load(db,ctx,handle)
    assert saved['catalogue']=={} and saved['observations']==[]
    receipt=saved['document_selection']
    assert receipt['selected']==[document.id] and receipt['excluded']==[]
    assert receipt['considered'][0]['named']
    assert set(saved['representations']['passages'])==set(first['ids'])
    fragment=db.execute('SELECT agent_v.document_snapshot_candidates(%s,%s,%s::uuid[])',
        (ctx['source_asof'],ctx['system_asof'],[document.id])).fetchone()[0]
    assert snapshot.identity_count(fragment)<=candidates[0]['identity_bound']
    assert len(json.dumps(fragment).encode())<=candidates[0]['metadata_bound']
    assert db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
        ('2000-01-01','2000-01-01',document.id,document.id)).fetchone()[0]==[]


def test_ranked_corpus_keeps_named_document_and_records_exclusion(db,store,monkeypatch):
    from datetime import UTC,datetime,timedelta
    from tests.engine.EI.conftest import Inputs
    from tests.engine.EP.conftest import Document
    from tests.engine.EP.test_families import BrokenEmbedder
    from tests.engine.EP.test_snapshot import context
    from railway_engine.documents.publication.indexing import GenerationIndexer
    docs=[]
    for word in ('orchard','locomotive'):
        doc=Document(Inputs(db,store))
        first=doc.publish(word)
        head=doc.advance({k:first[k] for k in ('passages','tables')})
        families=doc.manifest(head)['families']
        GenerationIndexer(db,store,embedder=BrokenEmbedder()).index_generation(doc.id,
            families['passages'],families['tables'],dict(embedding_model=BrokenEmbedder.model,
            model_revision=BrokenEmbedder.revision,keyword_engine='builtin'))
        docs.append(doc)
    ctx=context(db)
    ranked=db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
        (ctx['source_asof'],ctx['system_asof'],docs[0].id+' locomotive','locomotive')).fetchone()[0]
    assert ranked[0]['document_id']==docs[1].id and ranked[0]['score']>ranked[1]['score']
    assert ranked[1]['named']
    named_ctx=context(db);db.commit()
    named_handle=snapshot.freeze(db,named_ctx,question=docs[0].id+' locomotive',
        expires_at=(datetime.now(UTC)+timedelta(minutes=2)).isoformat())
    named=snapshot.load(db,named_ctx,named_handle)['document_selection']
    assert set(named['selected'])=={d.id for d in docs}
    assert named['search_scope']==[docs[0].id] and named['searched_documents']==1
    db.commit()
    base=dict(catalogue={},readings=[],captures=[],decisions=[],representations={})
    for family in ('catalogue','statistics','records','decisions'):
        fragment=db.execute('SELECT agent_v.manifest_candidates(%s,%s,%s)',
            (family,ctx['source_asof'],ctx['system_asof'])).fetchone()[0]
        snapshot.merge_identities(base,fragment)
    # A small artificial budget exercises the same admission path as a large
    # real corpus; production constants and the database fences stay unchanged.
    monkeypatch.setattr(snapshot,'MAX_IDENTITIES',snapshot.identity_count(base)+ranked[1]['identity_bound'])
    db.commit()
    handle=snapshot.freeze(db,ctx,question=docs[0].id+' locomotive',
        expires_at=(datetime.now(UTC)+timedelta(minutes=2)).isoformat())
    saved=snapshot.load(db,ctx,handle)
    receipt=saved['document_selection']
    assert receipt['selected']==[docs[0].id]
    assert receipt['excluded']==[dict(document_id=docs[1].id,reason='snapshot_bound')]
    assert len(receipt['considered'])==2
    assert saved['representations']['documents']==[docs[0].id]
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_document_reader')
        assert db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
            (ctx['source_asof'],ctx['system_asof'],docs[0].id,'locomotive')).fetchone()[0]
    import psycopg
    with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction():
        db.execute('SET LOCAL ROLE rail_stats_reader')
        db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
            (ctx['source_asof'],ctx['system_asof'],docs[0].id,'locomotive'))


def test_candidate_preparation_does_not_block_the_run_heartbeat(document,db,monkeypatch):
    import psycopg
    from datetime import UTC,datetime,timedelta
    from psycopg.types.json import Jsonb
    from tests.engine.EP.test_snapshot import context
    first=document.publish('heartbeat')
    document.advance({'passages':first['passages']})
    ctx=context(db);db.commit()
    expiry=(datetime.now(UTC)+timedelta(minutes=2)).isoformat()
    original=snapshot.select_documents
    def select(*args,**kwargs):
        with psycopg.connect(db.info.dsn,autocommit=True,options='-c statement_timeout=100') as heartbeat:
            heartbeat.execute('SELECT conv.guard_run(%s,%s)',(Jsonb(ctx),expiry))
        return original(*args,**kwargs)
    monkeypatch.setattr(snapshot,'select_documents',select)
    handle=snapshot.freeze(db,ctx,question=document.id,expires_at=expiry)
    assert snapshot.load(db,ctx,handle)['document_selection']['selected']==[document.id]


def test_interactive_document_budget_keeps_named_and_top_whole_reports():
    ranked=[candidate('a',identities=7000),candidate('large',identities=53000),
            candidate('b',identities=9000),candidate('c',identities=11000),
            candidate('d',identities=9000)]
    assert snapshot.document_admission_budget(ranked,100000)==30000
    chosen,rec=snapshot.select_documents(ranked,identity_budget=snapshot.document_admission_budget(ranked,100000),metadata_budget=8000000)
    assert chosen==['a','b','c']
    assert rec['searched_documents']==3 and rec['total_documents']==5
    assert set(e['document_id'] for e in rec['excluded'])=={'large','d'}
    assert snapshot.document_admission_budget([ranked[1],ranked[0]],100000)==53000
    assert snapshot.document_admission_budget([dict(ranked[1],named=True),ranked[0]],100000)==100000
    assert snapshot.document_admission_budget(ranked,10000)==10000
