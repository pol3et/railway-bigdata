"""Recorded hosted arguments must survive extra context in a frozen search.

The synthetic corpus isolates lexical matching. Scope/filter compatibility is
checked separately; production document IDs never authorize test evidence.
"""
from pathlib import Path
import json
import pytest
from tests.engine.EP.test_families import BrokenEmbedder
from tests.engine.EP.test_snapshot import frozen
from railway_engine.documents.publication.indexing import GenerationIndexer
from railway_engine.documents.search.service import SearchService

CASES = json.loads((Path(__file__).parent / 'fixtures/live_document_search.json').read_text())


@pytest.mark.parametrize('case', CASES, ids=lambda c: c['id'])
def test_hosted_context_does_not_require_every_word(document, db, case):
    first = document.publish('Synthetic evidence about ' + case['overlap'])
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    families = document.manifest(head)['families']
    GenerationIndexer(db, document.inputs.store, embedder=BrokenEmbedder()).index_generation(
        document.id, families['passages'], families['tables'],
        dict(embedding_model=BrokenEmbedder.model, model_revision=BrokenEmbedder.revision, keyword_engine='builtin'))
    c, manifest = frozen(db)
    service = SearchService.for_task(db, c, manifest['evidence_manifest_sha'], embedder=None)
    # Real strings, quoting and limits; synthetic identity and compatible scope.
    args = dict(case['arguments'], document_id=document.id, language=None, doc_type=None)
    result = service.search_passages(**args)
    assert {h['passage_id'] for h in result['hits']} == set(first['ids'])
    assert service.search_passages(**dict(args, query='zzunheldzz'))['hits'] == []
    assert service.search_passages(**dict(args, language='hu'))['hits'] == []


def test_matching_line_precedes_other_lines_from_its_chunk(document, db):
    first = document.publish('context', pages=tuple(range(1, 12)))
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    families = document.manifest(head)['families']
    GenerationIndexer(db, document.inputs.store, embedder=BrokenEmbedder()).index_generation(
        document.id, families['passages'], families['tables'],
        dict(embedding_model=BrokenEmbedder.model, model_revision=BrokenEmbedder.revision, keyword_engine='builtin'))
    c, manifest = frozen(db)
    service = SearchService.for_task(db, c, manifest['evidence_manifest_sha'], embedder=None)
    hits = service.search_passages(query='9', document_id=document.id, limit=1)['hits']
    assert [h['page'] for h in hits] == [9]


def test_search_keeps_the_value_after_a_matching_pdf_label(document, db):
    first = document.publish('split-line', pages=(1,), lines=[
        (1, 'Unrelated synthetic header'), (1, 'Fictional pledge:'),
        (1, '17 synthetic units'), (1, 'Unrelated synthetic footer')],
        line_languages=['en', 'en', 'hu', 'en'])
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    families = document.manifest(head)['families']
    GenerationIndexer(db, document.inputs.store, embedder=BrokenEmbedder()).index_generation(
        document.id, families['passages'], families['tables'],
        dict(embedding_model=BrokenEmbedder.model, model_revision=BrokenEmbedder.revision, keyword_engine='builtin'))
    c, manifest = frozen(db)
    service = SearchService.for_task(db, c, manifest['evidence_manifest_sha'], embedder=None)
    hits = service.search_passages(query='pledge', document_id=document.id, limit=2)['hits']
    assert [h['snippet'] for h in hits] == ['Fictional pledge:', '17 synthetic units']


def test_neighbor_reads_keep_manifest_role_and_cardinality_fences(document, db):
    import psycopg
    from psycopg.types.json import Jsonb
    first = document.publish('neighbor-fence', pages=(1,), lines=[
        (1, 'Synthetic label'), (1, 'Synthetic original value')])
    document.advance({k: first[k] for k in ('passages', 'tables')})
    c, manifest = frozen(db)
    args = (Jsonb(c), manifest['evidence_manifest_sha'], [first['ids'][0]])
    query = 'SELECT agent_v.manifest_neighbors(%s,%s,%s::uuid[])'
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_document_reader')
        assert [p['id'] for p in db.execute(query, args).fetchone()[0]] == [first['ids'][1]]
    newer = document.publish('not-in-frozen-manifest', pages=(1,), lines=[
        (1, 'Synthetic later label'), (1, 'Synthetic later value')])
    assert db.execute(query, (args[0], args[1], [newer['ids'][0]])).fetchone()[0] == []
    assert [p['id'] for p in db.execute(query, args).fetchone()[0]] == [first['ids'][1]]
    with pytest.raises(psycopg.errors.InvalidParameterValue), db.transaction():
        db.execute(query, (args[0], args[1], [first['ids'][0]] * 21))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute('SET LOCAL ROLE rail_stats_reader')
        db.execute(query, args)


def test_repeated_term_does_not_hide_an_earlier_matching_definition(document, db):
    first = document.publish('repetition', pages=(1, 2), lines=[
        (1, 'Synthetic marker: an exact definition.'),
        (2, 'marker marker marker repeated running header')])
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    families = document.manifest(head)['families']
    GenerationIndexer(db, document.inputs.store, embedder=BrokenEmbedder()).index_generation(
        document.id, families['passages'], families['tables'],
        dict(embedding_model=BrokenEmbedder.model, model_revision=BrokenEmbedder.revision, keyword_engine='builtin'))
    c, manifest = frozen(db)
    service = SearchService.for_task(db, c, manifest['evidence_manifest_sha'], embedder=None)
    assert service.search_passages(query='marker', document_id=document.id, limit=1)['hits'][0]['page'] == 1


def test_singular_acronym_can_find_its_plural_in_a_frozen_passage(document, db):
    first = document.publish('TFIs mark synthetic spans', pages=(1,))
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    families = document.manifest(head)['families']
    GenerationIndexer(db, document.inputs.store, embedder=BrokenEmbedder()).index_generation(
        document.id, families['passages'], families['tables'],
        dict(embedding_model=BrokenEmbedder.model, model_revision=BrokenEmbedder.revision, keyword_engine='builtin'))
    c, manifest = frozen(db)
    service = SearchService.for_task(db, c, manifest['evidence_manifest_sha'], embedder=None)
    hits = service.search_passages(query='TFI', document_id=document.id, limit=1)['hits']
    assert [h['passage_id'] for h in hits] == first['ids']


def test_equal_keyword_hits_preview_different_pages_before_more_contents_lines(document, db):
    first = document.publish('page-diversity', pages=(1, 2, 3), lines=[
        *[(1, f'Synthetic ZXQs contents entry {n}') for n in range(8)],
        (2, 'Synthetic ZXQs contents continuation'),
        (3, 'Synthetic ZXQs means fictional infrastructure.')])
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    families = document.manifest(head)['families']
    GenerationIndexer(db, document.inputs.store, embedder=BrokenEmbedder()).index_generation(
        document.id, families['passages'], families['tables'],
        dict(embedding_model=BrokenEmbedder.model, model_revision=BrokenEmbedder.revision, keyword_engine='builtin'))
    c, manifest = frozen(db)
    service = SearchService.for_task(db, c, manifest['evidence_manifest_sha'], embedder=None)
    hits = service.search_passages(query='ZXQ', document_id=document.id, limit=8)['hits']
    assert any(h['page'] == 3 for h in hits)


def test_named_page_browse_uses_frozen_passages_without_keyword_guessing(document, db):
    first = document.publish('page-browse', pages=(1, 2), lines=[
        (1, 'Synthetic cover'), (1, 'Synthetic series identifier'),
        (2, 'Synthetic contents')])
    document.advance({k: first[k] for k in ('passages', 'tables')})
    c, manifest = frozen(db)
    service = SearchService.for_task(db, c, manifest['evidence_manifest_sha'], embedder=None)
    hits = service.search_passages(query='', document_id=document.id, page=1, limit=8)['hits']
    assert [h['passage_id'] for h in hits] == first['ids'][:2]
    assert service.search_passages(query='', document_id=document.id, page=3, limit=8)['hits'] == []


def test_page_browse_keeps_old_generation_and_rejects_foreign_document(document, db):
    import psycopg
    from uuid import uuid4
    first = document.publish('frozen page', pages=(1,))
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    c, manifest = frozen(db)
    service = SearchService.for_task(db, c, manifest['evidence_manifest_sha'], embedder=None)
    newer = document.publish('later page', pages=(1,))
    document.advance({'passages': newer['passages']}, expected=head)
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_document_reader')
        hits=service.search_passages(query='',document_id=document.id,page=1,limit=8)['hits']
        assert [h['passage_id'] for h in hits] == first['ids']
    with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction():
        service.search_passages(query='',document_id=str(uuid4()),page=1,limit=8)


def test_candidates_offer_bounded_untrusted_cover_words_for_query_construction(document, db):
    from tests.engine.EP.test_snapshot import context
    first=document.publish('native cover wording',pages=(1,2),lines=[
        (1,'Synthetic native title'),(1,'Synthetic cover series'),(2,'Unrelated later body')])
    document.advance({k:first[k] for k in ('passages','tables')})
    c=context(db)
    rows=db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
        (c['source_asof'],c['system_asof'],document.id,document.id)).fetchone()[0]
    found=next(r for r in rows if r['document_id']==document.id)
    assert found.get('search_preview')=='Synthetic native title\nSynthetic cover series'
    assert found.get('search_preview_untrusted') is True
    assert len(found['search_preview'])<=256


def test_cover_preview_never_exposes_link_only_passage_text(document, db):
    from tests.engine.EP.test_snapshot import context
    first=document.publish('Synthetic restricted text',pages=(1,),display='link_only')
    document.advance({k:first[k] for k in ('passages','tables')})
    c=context(db)
    rows=db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
        (c['source_asof'],c['system_asof'],document.id,document.id)).fetchone()[0]
    assert next(r for r in rows if r['document_id']==document.id)['search_preview']==''
