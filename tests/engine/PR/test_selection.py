import json
import time
import threading
import pytest


def test_closed_bounded_config(config, tmp_path):
    from railway_engine.project_real.selection import read_config
    path = tmp_path/'config.json'
    path.write_text(json.dumps(config))
    assert read_config(path) == config
    for value in [config | {'accepted': True}, config | {'pdf_page': True},
                  config | {'loader_config': 'relative'}, config | {'assignee': 'invented'}]:
        path.write_text(json.dumps(value))
        with pytest.raises(ValueError): read_config(path)
    for raw in [b' ' * 1048577, b'{"x":1,"x":2}', b'{"x":NaN}']:
        path.write_bytes(raw)
        with pytest.raises(ValueError): read_config(path)


def test_exact_codepoint_quote_and_partial_pages(config):
    from railway_engine.project_real.selection import locate
    text = '🚆 '+config['quote_start']+' wurden die Kosten geplant. Dies entspricht 24 %.'
    row = dict(text=text, page_no=42, strength='native_verified', page_status='accepted', retention='original_bytes')
    result = locate(config, [row, row | {'page_no': 43, 'page_status': 'failed'}])
    assert result['quote'] == dict(text=text[2:], start=2, end=len(text))


@pytest.mark.parametrize('change', ['missing', 'ambiguous', 'long', 'split', 'unqualified', 'unchecked', 'altered'])
def test_unsafe_selection_refuses(config, change):
    from railway_engine.project_real.selection import locate
    text = config['quote_start']+' Kosten 1 EUR. Erhöhung 24 %.'
    rows = [dict(text=text, page_no=42, strength='native_verified', page_status='accepted', retention='original_bytes')]
    if change == 'missing': rows = []
    if change == 'ambiguous': rows *= 2
    if change == 'long': rows[0]['text'] = config['quote_start']+'x'*401+'24 %.'
    if change == 'split': rows = [rows[0] | {'text': text[:32]}, rows[0] | {'text': text[32:]}]
    if change == 'unqualified': rows[0]['strength'] = 'ocr_unverified'
    if change == 'unchecked': rows[0]['strength'] = 'text_layer_unchecked'
    if change == 'altered': rows[0]['text'] = text.replace('24 %.', '25 %.')
    with pytest.raises(ValueError): locate(config, rows)


def test_cancellation_and_deadline_have_no_loader_effect(config):
    from railway_engine.project_real.selection import check, select, PrerequisiteMissing
    signal = threading.Event(); signal.set()
    with pytest.raises(PrerequisiteMissing, match='cancelled'): check(signal, time.monotonic()+10)
    with pytest.raises(PrerequisiteMissing, match='deadline'): check(None, time.monotonic()-1)
    with pytest.raises(PrerequisiteMissing):
        select(config, connection=None, storage=None, cancel=signal, deadline=time.monotonic()+10)


def test_shared_loader_missing_is_explicit(monkeypatch, config):
    from railway_engine.project_real import selection as module
    def missing(name): raise ModuleNotFoundError(name)
    monkeypatch.setattr(module, 'import_module', missing)
    with pytest.raises(module.PrerequisiteMissing, match='shared document loader'):
        module.inventory(config)


def test_inventory_delegates_and_rejects_wrong_source(monkeypatch, config):
    from types import SimpleNamespace
    from railway_engine.project_real import selection as module
    called = []
    row = dict(id=config['capture_id'], sha256=config['source_sha256'], status='verified')
    loader = SimpleNamespace(read_config=lambda path: {'capture_ids':[config['capture_id']]},
        inventory=lambda c: called.append(c) or {'items':[row], 'verified':1})
    monkeypatch.setattr(module, 'import_module', lambda _: loader)
    assert module.inventory(config)['verified'] == 1
    assert len(called) == 1
    row['sha256'] = 'b'*64
    with pytest.raises(ValueError, match='source'): module.inventory(config)
    row['sha256'] = config['source_sha256']; row['status'] = 'integrity_failed'
    with pytest.raises(ValueError): module.inventory(config)


def test_registered_selection_from_shared_loader(db, raw_root, config, tmp_path, monkeypatch):
    """A real synthetic PDF exercises the registered loader-to-selector interface."""
    import hashlib
    import io
    from pathlib import Path
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    from railway_engine.storage import Storage
    from railway_engine.project_real.selection import select
    from railway_engine.documents import parse
    from tests.engine.E.conftest import LayoutFixture
    parser = parse.DocumentParser
    # Explicit synthetic layout availability. R1 still extracts and verifies PDF
    # text itself; this does not assert the real retained page is qualified.
    monkeypatch.setattr(parse, 'DocumentParser', lambda *a, **kw:
                        parser(*a, **kw, reader=LayoutFixture()))
    stream = io.BytesIO()
    pdf = PdfWriter()
    font = pdf._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica'),
        NameObject('/Encoding'): NameObject('/WinAnsiEncoding')}))
    page = pdf.add_blank_page(595, 842)
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):
        DictionaryObject({NameObject('/F1'): font})})
    quote = config['quote_start']+' waren Kosten geplant. Dies entspricht 24 %.'
    content = DecodedStreamObject()
    content.set_data(('BT /F1 8 Tf 72 770 Td (Projekt Koralmbahn) Tj 0 -38 Td ('+
                      quote+') Tj ET').encode('cp1252'))
    page[NameObject('/Contents')] = pdf._add_object(content)
    pdf.write(stream); data = stream.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    original = raw_root/Storage.key(sha)
    original.parent.mkdir(parents=True); original.write_bytes(data)
    item = dict(id='audit', sha256=sha, byte_count=len(data), handoff=dict(
        artifact_sha256=sha, media_type='application/pdf',
        source_url='https://example.invalid/audit.pdf', captured_at='2026-01-01T00:00:00Z',
        doc_type_hint='audit', language_hint='de', retention='original_bytes',
        display='full', rights_case='R0', priority_class='scheduled', trigger='batch', pages=None))
    manifest = tmp_path/'captures.json'; manifest.write_text(json.dumps(dict(items=[item])))
    loader = dict(capture_manifest=str(manifest), source_root=str(raw_root),
        raw_root=str(raw_root), capture_ids=['audit'], output_dir=str(tmp_path/'loaded'))
    Path(config['loader_config']).write_text(json.dumps(loader))
    config.update(capture_id='audit', source_sha256=sha, pdf_page=1, printed_page='1')
    storage = Storage(raw_root, db)
    selected = select(config, connection=db, storage=storage, cancel=None, deadline=time.monotonic()+90)
    assert selected['quote']['text'] == quote
    assert selected['quote']['start'] == 0
    assert selected['source_sha256'] == sha
    assert selected['captured_at'] == '2026-01-01T00:00:00Z'
    assert selected['page_status'] == 'accepted'
    assert selected['page_escalations'] == []
    assert selected['strength'] == 'text_layer_verified'
    assert db.execute('SELECT input_manifest_sha FROM core.reading WHERE id=%s',
                      (selected['reading_id'],)).fetchone()[0] == selected['input_manifest_sha']
    assert select(config, connection=db, storage=storage, cancel=None,
                  deadline=time.monotonic()+90) == selected
    from railway_engine.documents.load import service
    read_bytes = Path.read_bytes
    monkeypatch.setattr(Path, 'read_bytes', lambda path: read_bytes(path) +
                        (b'\n# synthetic reparse recipe\n' if path == Path(service.__file__) else b''))
    newer = select(config, connection=db, storage=storage, cancel=None, deadline=time.monotonic()+90)
    assert newer['document_id'] == selected['document_id']
    assert newer['edition_id'] == selected['edition_id']
    assert newer['captured_at'] == selected['captured_at']
    assert newer['passage_id'] != selected['passage_id']
    assert newer['passages_sha'] != selected['passages_sha']
    assert newer['input_manifest_sha'] != selected['input_manifest_sha']


def test_split_paragraph_does_not_become_a_selection(config):
    from railway_engine.project_real.selection import locate
    rows = [dict(text=text, page_no=42, strength='text_layer_verified',
                 page_status='needs_review', retention='original_bytes') for text in (
        config['quote_start']+' waren die Kosten', 'geplant. Die Erhöhung beträgt 24 %.')]
    with pytest.raises(ValueError, match='split across passages'):
        locate(config, rows)


@pytest.mark.parametrize('strength', ['native_verified', 'text_layer_verified'])
def test_verified_quote_on_needs_review_page_keeps_caveat(config, strength):
    from railway_engine.project_real.selection import locate
    row = dict(text=config['quote_start']+' Kosten geplant. Erhöhung 24 %.',
               page_no=42, strength=strength, page_status='needs_review',
               page_escalations=['quote_not_unique_or_mismatched'],
               retention='original_bytes')
    selected = locate(config, [row])
    assert selected['page_status'] == 'needs_review'
    assert selected['page_escalations'] == ['quote_not_unique_or_mismatched']
    assert selected['quote']['text'] == row['text']


@pytest.mark.parametrize('status', ['failed', 'text_unavailable', None])
def test_complete_quote_on_failed_or_missing_page_refuses(config, status):
    from railway_engine.project_real.selection import locate
    row = dict(text=config['quote_start']+' Kosten geplant. Erhöhung 24 %.',
               page_no=42, strength='text_layer_verified', page_status=status,
               retention='original_bytes')
    with pytest.raises(ValueError, match='unqualified'):
        locate(config, [row])
