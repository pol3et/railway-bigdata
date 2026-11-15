"""Synthetic PDF and provider fixtures: never course evidence."""
import hashlib
import io
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
TEXT = 'The railway report records the project cost as 123.45 EUR. The audit preserves the original words and numbers.'

@pytest.fixture
def pdf_bytes():
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')}))
    for lines in [('Railway audit', TEXT, 'Figure 1: Project overview'), ('Second page', TEXT), ()]:
        page = writer.add_blank_page(600, 800)
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
        stream = DecodedStreamObject()
        stream.set_data(('BT /F1 9 Tf 30 750 Td ' + ' '.join(f'({line}) Tj 0 -30 Td' for line in lines) + ' ET').encode())
        page[NameObject('/Contents')] = writer._add_object(stream)
    out = io.BytesIO(); writer.write(out)
    return out.getvalue()

@pytest.fixture
def handoff(pdf_bytes):
    return dict(artifact_sha256=hashlib.sha256(pdf_bytes).hexdigest(),media_type='application/pdf',source_url='https://example.invalid/synthetic.pdf',captured_at='2026-11-01T00:00:00Z',language_hint='en',doc_type_hint='audit_report',retention='original_bytes',display='full',rights_case='R0',priority_class='scheduled',trigger='batch',pages=None,conversation_id=None,turn_id=None,context=dict(workspace_id='00000000-0000-0000-0000-000000000001',request_id=str(uuid4()),user_id=None,conversation_id=None,agent_run_id=None,turn_id=None,root_run_id=None))

class MemoryStorage:
    """R's frozen storage port, test-only; captures every metadata field."""
    def __init__(self, data, connection=None):
        self.data = {hashlib.sha256(data).hexdigest(): data}
        self.puts = []
        self.connection = connection
    def open(self, sha256, options):
        assert options['purpose'] in {'parse','replay'}
        return io.BytesIO(self.data[sha256])
    def put(self, stream, metadata):
        data = stream.read(); sha = hashlib.sha256(data).hexdigest()
        self.data[sha] = data; self.puts.append(metadata)
        if self.connection:
            self.connection.execute('INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING', (sha,len(data),metadata['media_type'],f'sha256/{sha[:2]}/{sha[2:4]}/{sha}',metadata['artifact_class'],metadata['durability']))
        return dict(sha256=sha,storage_key=f'sha256/{sha[:2]}/{sha[2:4]}/{sha}',byte_count=len(data),media_type=metadata['media_type'],artifact_class=metadata['artifact_class'],source_id=metadata['source_id'],durability=metadata['durability'],retention_class=metadata['retention_class'],stored_at='2026-11-15T00:00:00Z')

class LayoutFixture:
    """Synthetic Docling export; unit tests do not claim local model accuracy."""
    version = 'synthetic-layout/1'
    def read_page(self, data, page_no, deadline_s):
        import pdfplumber
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            page = pdf.pages[page_no-1]
            lines = page.extract_text_lines()
            return {'texts':[dict(label='section_header' if i==0 else 'caption' if line['text'].startswith('Figure') else 'text',text=line['text'],prov=[dict(page_no=page_no,bbox=dict(l=line['x0'],t=line['top'],r=line['x1'],b=line['bottom'],coord_origin='TOPLEFT'))]) for i,line in enumerate(lines)],'tables':[],'pictures':[],'body':{'children':[{'$ref':f'#/texts/{i}'} for i in range(len(lines))]}}

@pytest.fixture
def parser(pdf_bytes, handoff):
    from railway_engine.documents.parse import DocumentParser
    from geometry_standin import geometry
    return DocumentParser(MemoryStorage(pdf_bytes), handoff, run_id=str(uuid4()), reader=LayoutFixture(), geometry=geometry)

@pytest.fixture
def hints():
    return dict(media_type='application/pdf',language_hint='en',doc_type_hint='audit_report',page_range=None)

@pytest.fixture
def policy():
    return dict(mode='batch',max_rung='R3',vision_token_budget=0,deadline_s=60)

@pytest.fixture(scope='session')
def database():
    from infra.containers.test_support import migrated_test_database
    with migrated_test_database({'DA','DB','DC','T','S','J'}, 'postgresql://postgres@127.0.0.1:55445/postgres') as dsn:
        yield dsn

@pytest.fixture
def db(database):
    with psycopg.connect(database) as conn:
        yield conn
        if not conn.closed: conn.rollback()
