"""Document registration remains a short, role-checked database operation."""
from psycopg.types.json import Jsonb
from tests.engine.EI.conftest import store, inputs  # noqa: F401
from tests.engine.EP.conftest import Document
from tests.engine.EP.test_families import BrokenEmbedder
from tests.engine.EP.test_snapshot import context
from tests.engine.EP.scale import manifest
from railway_engine.documents.publication.indexing import GenerationIndexer


def test_large_document_registers_with_the_normal_snapshot_deadline(db, inputs):
    document = Document(inputs)
    first = document.publish('registration ' + 'railway ' * 500,pages=tuple(range(1,5001)))
    head = document.advance({k:first[k] for k in ('passages','tables')})
    chosen = document.manifest(head)['families']
    GenerationIndexer(db,document.inputs.store,embedder=BrokenEmbedder()).index_generation(
        document.id,chosen['passages'],chosen['tables'],
        dict(embedding_model=BrokenEmbedder.model,model_revision=BrokenEmbedder.revision,keyword_engine='builtin'))
    ctx = context(db)
    body = manifest(db,ctx)
    assert len(body['representations']['chunk_passages']) == 5000
    assert len(body['representations']['passages']) == 5000
    db.execute("SET LOCAL statement_timeout='2s'")
    db.execute('SET LOCAL ROLE rail_result_writer')
    sha = db.execute('SELECT serve.register_manifest(%s,%s)',(Jsonb(ctx),Jsonb(body))).fetchone()[0]
    assert len(sha) == 64
