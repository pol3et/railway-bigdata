"""Batch candidate checks must agree with every scalar publication predicate."""
from uuid import uuid4
import json
import pytest
from psycopg.types.json import Jsonb
from tests.engine.EP.test_families import BrokenEmbedder
from railway_engine.documents.publication.indexing import GenerationIndexer
from tests.engine.EP.test_snapshot import context


@pytest.mark.parametrize('selected_documents', [True, False])
def test_document_candidate_sets_match_scalar_validators(document, db, selected_documents):
    first = document.publish('selected', table_pages=(1, 2), numeric_strength='text_layer_verified')
    head = document.advance({k:first[k] for k in ('passages','tables')})
    chosen = document.manifest(head)['families']
    GenerationIndexer(db,document.inputs.store,embedder=BrokenEmbedder()).index_generation(
        document.id,chosen['passages'],chosen['tables'],dict(embedding_model=BrokenEmbedder.model,model_revision=BrokenEmbedder.revision,keyword_engine='builtin'))
    unused = document.publish('unselected',table_pages=(2,))
    c = context(db)
    body = db.execute("SELECT agent_v.manifest_candidates('documents',%s,%s)",(c['source_asof'],c['system_asof'])).fetchone()[0]
    reps = body['representations']
    reps['passages'] += unused['ids'] + [str(uuid4())]
    reps['tables'] += [unused['table_id'],str(uuid4())]
    reps['chunks'] += [str(uuid4())]
    reps['cells'] += [dict(table_id=unused['table_id'],r=0,c=0),dict(reps['cells'][0],extra=True)]
    reps['pages'] += [dict(reading_id=unused['reading_id'],page_no=2),dict(reps['pages'][0],extra=True)]
    reps['document_manifests'] += [dict(document_id=document.id,sha='0'*64),dict(document_id=document.id,sha=reps['document_manifests'][0]['sha'],extra=True)]
    reps['chunk_passages'] += [dict(reps['chunk_passages'][0],extra=True),dict(chunk_id=str(uuid4()),passage_id=first['ids'][0])]
    reps['embeddings'] += [dict(chunk_id=reps['chunks'][0],model='unavailable',model_revision='1')]
    reps['input_manifests'] += ['0'*64]
    if not selected_documents:
        reps['documents'] = []
    for family in ('documents','document_manifests','passages','tables','chunks'):
        reps[family] += [value.upper() if isinstance(value,str) else dict(value,document_id=value['document_id'].upper()) for value in reps[family][:1]]
    result = db.execute('SELECT serve._manifest_document_candidates(%s,%s,%s,%s)',(Jsonb(body),Jsonb(body),c['source_asof'],c['system_asof'])).fetchone()[0]
    families = {'documents','document_manifests','passages','tables','chunks','cells','chunk_passages','embeddings','pages','input_manifests'}
    for family in families:
        expected = [value for value in reps[family] if db.execute('SELECT serve._manifest_representation(%s,%s,%s,%s,%s)',
            (family,Jsonb(value),Jsonb(body),c['source_asof'],c['system_asof'])).fetchone()[0]]
        key = lambda x: json.dumps(x,sort_keys=True)
        assert sorted(result[family],key=key) == sorted(expected,key=key),family


@pytest.mark.parametrize('missing', ['readings','documents','evidence','pages','tables','chunks','passages'])
def test_set_closure_preserves_every_required_document_identity(document, db, missing):
    import psycopg
    from tests.engine.EP.scale import manifest
    first = document.publish('closure',table_pages=(1,2),numeric_strength='text_layer_verified')
    head = document.advance({k:first[k] for k in ('passages','tables')})
    chosen = document.manifest(head)['families']
    GenerationIndexer(db,document.inputs.store,embedder=BrokenEmbedder()).index_generation(
        document.id,chosen['passages'],chosen['tables'],
        dict(embedding_model=BrokenEmbedder.model,model_revision=BrokenEmbedder.revision,keyword_engine='builtin'))
    body = manifest(db,context(db))
    db.execute('SELECT serve._manifest_closure(%s)',(Jsonb(body),))
    target = body if missing=='readings' else body['representations']
    assert target[missing]
    target[missing] = []
    with pytest.raises(psycopg.errors.CheckViolation),db.transaction():
        db.execute('SELECT serve._manifest_closure(%s)',(Jsonb(body),))
