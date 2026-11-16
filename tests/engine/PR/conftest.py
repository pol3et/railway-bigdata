"""Every source, model reply and reviewer return in PR tests is synthetic."""
import hashlib
import pytest
from uuid import uuid4

@pytest.fixture
def selection():
    quote = 'Mit dem Rahmenplan 2007–2012 wurden die Kosten geplant. Dies entspricht 24 %.'
    return dict(schema_version=1, **{k: str(uuid4()) for k in (
        'document_id', 'edition_id', 'source_id', 'reading_id', 'passage_id', 'evidence_id')},
        source_sha256='a'*64, captured_at='2025-01-01T00:00:00Z',
        passages_sha='b'*64, input_manifest_sha='c'*64,
        quote=dict(text=quote, start=2, end=2+len(quote)), pdf_page=42,
        project_name='Koralmbahn', assignee=str(uuid4()))

@pytest.fixture
def config(tmp_path):
    return dict(loader_config=str(tmp_path/'loader.json'), capture_id='koralm-audit-2025',
        source_sha256='a'*64, pdf_page=42, printed_page='40',
        quote_start='Mit dem Rahmenplan 2007–2012', quote_end='24 %.',
        project_name='Koralmbahn', assignee=str(uuid4()), output_dir=str(tmp_path/'output'))

@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        yield url

@pytest.fixture
def db(database):
    import psycopg
    with psycopg.connect(database, autocommit=True) as conn:
        yield conn

@pytest.fixture
def raw_root():
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory
    root = Path(os.environ.get('PR_DATA', str(Path.home()/'t9/<user>/data/RAILWAY/b-project-real')))/'tests'
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='synthetic-', dir=root) as folder:
        yield Path(folder)

# Reuse the real N Gateway/ledger harness; replies and rates remain synthetic.
from tests.engine.N.conftest import harness
