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


@pytest.mark.parametrize('change', ['missing', 'ambiguous', 'long', 'split', 'unqualified', 'altered'])
def test_unsafe_selection_refuses(config, change):
    from railway_engine.project_real.selection import locate
    text = config['quote_start']+' Kosten 1 EUR. Erhöhung 24 %.'
    rows = [dict(text=text, page_no=42, strength='native_verified', page_status='accepted', retention='original_bytes')]
    if change == 'missing': rows = []
    if change == 'ambiguous': rows *= 2
    if change == 'long': rows[0]['text'] = config['quote_start']+'x'*401+'24 %.'
    if change == 'split': rows = [rows[0] | {'text': text[:32]}, rows[0] | {'text': text[32:]}]
    if change == 'unqualified': rows[0]['strength'] = 'ocr_unverified'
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
