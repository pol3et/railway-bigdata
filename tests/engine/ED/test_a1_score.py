"""Regression checks for the real A1 return and bounded parsing scores."""
import json

import pytest

from railway_engine.evaluation.documents import a1_score as a1


def inputs():
    return tuple(json.loads((a1.FIXTURES / name).read_text()) for name in
                 ('a1-assignment.json', 'a1-snippet-labels.json', 'a1-sources.json'))


def test_real_return_import_and_problem_notes():
    issued, returned, sources = inputs()
    imported = a1.import_return(issued, returned)
    assert imported['labelled'] == 10
    assert sum(len(p['regions']) for p in imported['confirmed_pages']) == 37
    assert sum(len(p['cells']) for p in imported['confirmed_pages']) == 17
    assert len(imported['error_analysis']) == 4
    assert {x['page_id'] for x in imported['error_analysis']} == {'DE1', 'HU1', 'HU2', 'CH1'}
    assert imported['metrics'] == returned['metrics']


@pytest.mark.parametrize('mutation', ['bundle', 'annotation', 'geometry', 'extra_page', 'missing_page'])
def test_rejects_unbound_returns(mutation):
    issued, returned, _ = inputs()
    key = next(iter(returned['pages']))
    if mutation == 'bundle':
        returned['labels']['bundle_sha256'] = '0' * 64
    elif mutation == 'annotation':
        returned['pages'][key]['regions'][0]['text'] = 'changed'
    elif mutation == 'geometry':
        returned['pages'][key]['regions'][0]['bbox_norm'] = [0, 0, 1, 1]
    elif mutation == 'extra_page':
        returned['pages']['unknown'] = returned['pages'][key]
    else:
        del returned['pages'][key]
    with pytest.raises(ValueError):
        a1.import_return(issued, returned)


def cell(text='12', value='12', box=None):
    return dict(table_id='s1', r=0, c=0, bbox_norm=box or [0, 0, .2, .2],
                text=text, value_num=value, unit='km', row_header=['length'],
                col_header=['2020'], year=2020, year_required=True)


def test_cells_one_to_one_and_precision_excludes_unsampled_predictions():
    gold = {'cells': [cell()], 'regions': []}
    prediction = {'cells': [cell(), cell(), cell(box=[.5, .5, .7, .7])]}
    result = a1.score_cells(gold, prediction)
    assert result['cell_value_recall']['value'] == 1
    assert result['cell_value_precision']['value'] == .5
    assert result['cell_exact']['value'] == .5
    assert result['cell_association_recall']['value'] == 1
    prediction['cells'][0]['unit'] = 'm'
    assert a1.score_cells(gold, prediction)['cell_association_recall']['value'] == 0


def test_empty_predictions_are_failures_and_empty_gold_has_no_support():
    result = a1.score_cells({'cells': [cell()]}, {'cells': []})
    assert result['cell_value_recall']['value'] == 0
    assert result['cell_value_precision']['value'] is None
    assert result['cell_exact']['value'] == 0
    assert a1.score_cells({'cells': []}, {'cells': []})['cell_exact']['value'] is None


def test_reader_input_contains_no_answers():
    _, returned, _ = inputs()
    gold = next(iter(returned['pages'].values()))
    page = a1.reader_input(gold)
    assert page['regions'] == []
    assert all(set(c) == {'table_id', 'r', 'c', 'bbox_norm'} for c in page['cells'])
    assert 'metrics' not in page
    assert 'confirmed_by' not in page


def test_every_page_accounted_for_when_sources_missing(tmp_path):
    issued, returned, sources = inputs()
    report = a1.evaluate(issued, returned, sources, tmp_path)
    assert len(report['pages']) == 10
    assert report['overall']['scored_pages'] == 0
    assert report['overall']['unscorable_pages'] == 10
    assert all(p['reason'] for p in report['pages'])
    assert report['overall']['metrics']['cell_exact']['value'] is None
    a1.write_report(tmp_path / 'run', report)
    assert json.loads((tmp_path / 'run/results.json').read_text()) == report
    assert 'Unscorable' in (tmp_path / 'run/results.md').read_text()


def test_hash_mismatch_never_reaches_reader(tmp_path):
    issued, returned, sources = inputs()
    sha = sources['pages'][0]['artifact_sha256']
    path = a1.source_path(tmp_path, sha)
    path.parent.mkdir(parents=True)
    path.write_bytes(b'wrong')
    report = a1.evaluate(issued, returned, sources, tmp_path)
    assert report['pages'][0]['reason'] == 'source_hash_mismatch'


def test_successful_read_and_aggregate_counts(tmp_path, monkeypatch):
    issued, returned, sources = inputs()
    monkeypatch.setattr(a1, 'load_source', lambda root, sha: b'PDF fixture')
    class Reader:
        revision = 'test/1'
        def read(self, data, page, *, deadline):
            assert not page['regions']
            assert all('text' not in c for c in page['cells'])
            return {'cells': [], 'regions': [], 'status': 'accepted', 'revision': self.revision}
    report = a1.evaluate(issued, returned, sources, tmp_path, reader=Reader())
    assert report['overall']['scored_pages'] == 8
    assert report['overall']['unscorable_pages'] == 2
    assert report['overall']['metrics']['cell_value_recall'] == a1.count(0, 17)
    assert report['overall']['metrics']['snippets_found'] == a1.count(0, 33)
    assert all(p['metric_names']['status'] == 'unscorable' for p in report['pages'])


def test_reader_failure_has_reason_and_does_not_expose_paths(tmp_path, monkeypatch):
    issued, returned, sources = inputs()
    monkeypatch.setattr(a1, 'load_source', lambda root, sha: b'PDF fixture')
    class Reader:
        revision = 'test/1'
        def read(self, *args, **kwargs):
            raise ValueError('private host path')
    report = a1.evaluate(issued, returned, sources, tmp_path, reader=Reader())
    assert report['pages'][0]['reason'] == 'reader_error:ValueError'
    assert 'private host path' not in json.dumps(report)


def test_selection_identity_mismatch_is_explicit(tmp_path):
    issued, returned, sources = inputs()
    sources['pages'][0]['page_no'] += 1
    report = a1.evaluate(issued, returned, sources, tmp_path)
    assert report['pages'][0]['reason'] == 'source_identity_mismatch'


def test_numeric_equality_is_distinct_from_printed_exact():
    gold = {'cells': [cell(text='12,0', value='12.0')]}
    result = a1.score_cells(gold, {'cells': [cell(text='12', value='12')]})
    assert result['cell_value_recall']['value'] == 1
    assert result['cell_exact']['value'] == 0


@pytest.mark.parametrize('status, scored', [('accepted', 8), ('needs_review', 8), ('failed', 0)])
def test_real_reader_status_contract(tmp_path, monkeypatch, status, scored):
    issued, returned, sources = inputs()
    monkeypatch.setattr(a1, 'load_source', lambda root, sha: b'PDF fixture')
    class Reader:
        revision = 'test/1'
        def read(self, *args, **kwargs):
            return {'cells': [], 'regions': [], 'status': status}
    report = a1.evaluate(issued, returned, sources, tmp_path, reader=Reader())
    assert report['overall']['scored_pages'] == scored
    if not scored:
        assert report['pages'][0]['reason'] == 'reader_status:failed'


def test_encrypted_document_has_specific_reason(tmp_path, monkeypatch):
    issued, returned, sources = inputs()
    monkeypatch.setattr(a1, 'load_source', lambda root, sha: b'PDF fixture')
    class Reader:
        revision = 'test/1'
        def read(self, *args, **kwargs):
            raise ValueError('encrypted document unavailable')
    report = a1.evaluate(issued, returned, sources, tmp_path, reader=Reader())
    assert report['pages'][0]['reason'] == 'encrypted_document_unsupported'
