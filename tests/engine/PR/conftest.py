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


@pytest.fixture
def published_pdf(db, raw_root, config, tmp_path, monkeypatch):
    """Actual synthetic publication, including an unrelated duplicate header."""
    import io
    import json
    import time
    from pathlib import Path
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    from railway_engine.storage import Storage
    from railway_engine.documents import parse
    from railway_engine.project_real.selection import select
    from tests.engine.E.conftest import LayoutFixture
    parser = parse.DocumentParser
    monkeypatch.setattr(parse, 'DocumentParser', lambda *a, **kw:
                        parser(*a, **kw, reader=LayoutFixture()))
    pdf = PdfWriter()
    font = pdf._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica'),
        NameObject('/Encoding'): NameObject('/WinAnsiEncoding')}))
    quote = config['quote_start']+' waren Kosten geplant. Dies entspricht 24 %.'
    for lines in [('Projekt Koralmbahn', quote, 'Repeated header', 'Repeated header'), ('Context page',)]:
        page = pdf.add_blank_page(595, 842)
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):
            DictionaryObject({NameObject('/F1'): font})})
        content = DecodedStreamObject()
        content.set_data(('BT /F1 8 Tf 72 770 Td '+ ' 0 -38 Td '.join('('+t+') Tj' for t in lines)+' ET').encode('cp1252'))
        page[NameObject('/Contents')] = pdf._add_object(content)
    stream = io.BytesIO(); pdf.write(stream); data = stream.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    original = raw_root/Storage.key(sha); original.parent.mkdir(parents=True); original.write_bytes(data)
    item = dict(id='audit', sha256=sha, byte_count=len(data), handoff=dict(
        artifact_sha256=sha, media_type='application/pdf', source_url='https://example.invalid/audit.pdf',
        captured_at='2026-01-01T00:00:00Z', doc_type_hint='audit', language_hint='de',
        retention='original_bytes', display='full', rights_case='R0', priority_class='scheduled', trigger='batch', pages=None))
    manifest = tmp_path/'captures.json'; manifest.write_text(json.dumps(dict(items=[item])))
    Path(config['loader_config']).write_text(json.dumps(dict(capture_manifest=str(manifest), source_root=str(raw_root),
        raw_root=str(raw_root), capture_ids=['audit'], output_dir=str(tmp_path/'loaded'))))
    config.update(capture_id='audit', source_sha256=sha, pdf_page=1, printed_page='1')
    storage = Storage(raw_root, db)
    selected = select(config, connection=db, storage=storage, cancel=None, deadline=time.monotonic()+90)
    owner = str(db.execute("INSERT INTO app.user_account(display_name,platform_role) VALUES ('Synthetic issuer','admin') RETURNING id").fetchone()[0])
    reviewer = str(db.execute("INSERT INTO app.user_account(display_name,platform_role) VALUES ('Synthetic reviewer','reviewer') RETURNING id").fetchone()[0])
    workspace = str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0])
    selected['assignee'] = reviewer
    config['assignee'] = reviewer
    return dict(selection=selected, storage=storage, config=config, owner=owner, reviewer=reviewer, workspace=workspace)
