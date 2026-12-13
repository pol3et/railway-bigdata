"""Large immutable families keep validation bounded without losing refusals."""
from copy import deepcopy
import pytest
from psycopg import Error
from railway_engine.documents.publication.indexing import GenerationIndexer
from tests.engine.EP.test_families import BrokenEmbedder


def test_large_keyword_generation_publishes_with_bounded_statement(document, db, monkeypatch):
    first = document.publish('scale ' + 'railway ' * 500, pages=tuple(range(1, 5001)))
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    chosen = document.manifest(head)['families']
    indexer = GenerationIndexer(db, document.inputs.store, embedder=BrokenEmbedder())
    prepared = indexer.prepare_generation(document.id, chosen['passages'], chosen['tables'],
        dict(embedding_model=BrokenEmbedder.model, model_revision=BrokenEmbedder.revision, keyword_engine='builtin'))
    assert len(prepared['chunks']) == 5000
    from railway_engine.documents.publication.families import FamilyPublisher
    original = FamilyPublisher._one
    def bounded(self, query, params=()):
        if query.startswith('SELECT doc.advance_manifest'):
            db.execute("SET LOCAL statement_timeout='2s'")
        return original(self, query, params)
    monkeypatch.setattr(FamilyPublisher, '_one', bounded)
    result = indexer.publish_generation(prepared)
    assert result['chunks'] == 5000 and result['embeddings'] == 0
    assert len(result['failures']) == 5000


@pytest.mark.parametrize('fault', ['foreign_reading', 'table_page', 'chunk_owner', 'chunk_dependency'])
def test_set_validation_preserves_lineage_refusals(document, db, fault):
    first = document.publish('lineage', table_pages=(1, 2))
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    if fault == 'foreign_reading':
        gen = deepcopy(first['passages']); gen['pages'][0]['reading_id'] = '00000000-0000-4000-8000-000000000000'
        updates = {'passages': gen}
    elif fault == 'table_page':
        gen = deepcopy(first['tables']); gen['pages'] = gen['pages'][1:]
        updates = {'tables': gen}
    else:
        indexer = GenerationIndexer(db, document.inputs.store, embedder=BrokenEmbedder())
        chosen = document.manifest(head)['families']
        result = indexer.index_generation(document.id, chosen['passages'], chosen['tables'],
            dict(embedding_model=BrokenEmbedder.model, model_revision=BrokenEmbedder.revision, keyword_engine='builtin'))
        head = db.execute('SELECT generation_manifest_sha FROM doc.document WHERE id=%s',(document.id,)).fetchone()[0]
        gen = deepcopy(document.manifest(result['generation_sha']))
        if fault == 'chunk_owner':
            # Existing chunk cannot acquire a different dependency by declaration.
            newer = document.publish('new passages')
            head = document.advance({'passages': newer['passages']}, head)
            gen['depends_on']['passages'] = document.manifest(head)['families']['passages']
        else:
            # Store a real owned chunk whose same-reading link is outside the
            # selected passage family. The dependency validator must reject it.
            from uuid import uuid4
            from railway_engine.db.time import CanonicalWriter
            from railway_engine.documents.publication.families import FamilyPublisher
            subset = deepcopy(first['passages'])
            subset['members'] = subset['members'][:2]
            head = document.advance({'passages': subset}, head)
            gen['depends_on']['passages'] = document.manifest(head)['families']['passages']
            chunk_id = str(uuid4())
            gen['members'] = [dict(kind='chunk',id=chunk_id)]
            owner = FamilyPublisher(db,document.inputs.store).manifests.put(
                'document_generation',gen,source_id=document.inputs.source,run_id=None)
            CanonicalWriter(db).append_search(first['reading_id'],dict(
                chunks=[dict(id=chunk_id,document_id=document.id,ordinal=5000,
                             search_text='unselected',language='en',token_count=1,generation_sha=owner)],
                chunk_passages=[dict(chunk_id=chunk_id,passage_id=first['ids'][2],ordinal=0,char_start=0,char_end=1)]))
        updates = {'chunks_embeddings': gen}
    with pytest.raises((Error, ValueError)), db.transaction():
        document.advance(updates, head)
    assert db.execute('SELECT generation_manifest_sha FROM doc.document WHERE id=%s',(document.id,)).fetchone()[0] == head
