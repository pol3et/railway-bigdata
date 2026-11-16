import copy
import json
import pytest
import psycopg
from jsonschema import ValidationError
from uuid import uuid4
from tests.engine.AR.fixtures import project_fixture, accept_bundle
from railway_engine.review.project.service import prepare, verify


def test_blind_packet_preserves_issued_hash_and_assignment(db, tmp_path):
    from railway_engine.project_real.packet import export_bundle
    f = project_fixture(db, tmp_path/'raw')
    bundle = prepare(f['review'], f['spec'])['bundle']
    original = copy.deepcopy(bundle)
    result = export_bundle(bundle, out=tmp_path/'packet', assignee=f['reviewer'],
                           evidence={}, assets={}, require_document=False)
    assert json.loads((tmp_path/'packet/bundle.json').read_text()) == original
    assert result['bundle_sha256'] == original['bundle_sha256']
    html = (tmp_path/'packet/review.html').read_text()
    assert 'issued_sha256' in html and original['bundle_sha256'] in html
    assert bundle == original
    assert db.execute('SELECT count(*) FROM review.decision').fetchone()[0] == 0
    again = export_bundle(bundle, out=tmp_path/'packet', assignee=f['reviewer'],
                          evidence={}, assets={}, require_document=False)
    assert result == again
    with pytest.raises(ValueError): verify(f['review'], bundle)
    # Test-only return never enters production packet code or real counts.
    assert accept_bundle(f, bundle)['accepted'] == 2
    assert len(verify(f['review'], bundle)['links']) == 2
    assert accept_bundle(f, bundle)['duplicate']


def test_changed_hash_foreign_reviewer_and_missing_document_refuse(db, tmp_path):
    from railway_engine.project_real.packet import export_bundle
    f = project_fixture(db, tmp_path/'raw')
    b = prepare(f['review'], f['spec'])['bundle']
    for bundle, reviewer in [(b | {'bundle_sha256':'0'*64}, f['reviewer']), (b,str(uuid4()))]:
        with pytest.raises(ValueError):
            export_bundle(bundle, out=tmp_path/'packet', assignee=reviewer, evidence={}, assets={})
    with pytest.raises(ValueError, match='evidence'):
        export_bundle(b, out=tmp_path/'packet', assignee=f['reviewer'], evidence={}, assets={})
    assert not (tmp_path/'packet/bundle.json').exists()


def test_interrupted_html_export_recovers_original_bundle(db, tmp_path, monkeypatch):
    from railway_engine.project_real import packet
    f = project_fixture(db, tmp_path/'raw')
    b = prepare(f['review'], f['spec'])['bundle']
    real = packet.build_page
    def interrupted(*a, **kw): raise OSError('Synthetic interrupted export')
    monkeypatch.setattr(packet, 'build_page', interrupted)
    with pytest.raises(OSError):
        packet.export_bundle(b, out=tmp_path/'packet', assignee=f['reviewer'],
                             evidence={}, assets={}, require_document=False)
    assert json.loads((tmp_path/'packet/bundle.json').read_text()) == b
    monkeypatch.setattr(packet, 'build_page', real)
    packet.export_bundle(b, out=tmp_path/'packet', assignee=f['reviewer'],
                         evidence={}, assets={}, require_document=False)
    assert db.execute('SELECT count(*) FROM review.bundle').fetchone()[0] == 1


@pytest.mark.parametrize('label,confirmed', [('unsure',True), ('not_about',True), ('about',False)])
def test_unaccepted_returns_remain_ineligible(db, tmp_path, label, confirmed):
    from db.tests.H.test_review import returned
    f = project_fixture(db, tmp_path/'raw')
    b = prepare(f['review'], f['spec'] | {'relations':f['spec']['relations'][:1]})['bundle']
    data = returned(b)
    data['sessions'][0]['labels'][0].update(label=label, human_confirmed=confirmed)
    try:
        f['review'].as_actor(f['reviewer']).import_return(data)
    except (ValueError, ValidationError, psycopg.Error) as exc:
        # Invalid/unconfirmed returns may be rejected by schema or SQL intake.
        if confirmed: raise
    with pytest.raises(ValueError): verify(f['review'], b)
