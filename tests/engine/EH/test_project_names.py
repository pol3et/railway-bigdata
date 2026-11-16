"""Title aliases identify a single captured row, never an action code."""
from copy import deepcopy
import csv
import hashlib
import io
import json

import pytest
from labelling.tests.golden_cases import bundle, uid


NAMES = [
    ('High speed electric mobility across Europe', 'the High speed electric mobility across Europe project'),
    ('BioLNG EuroNet', 'the BioLNG EuroNet project'),
    ('Convergence of DSNA and COOPANS ATM Systems step 1B (CODACAS 1B) - Cohesion part',
     'the CODACAS 1B air-traffic systems convergence (cohesion part)'),
    ('Highly Efficient Green Operations', 'the HERON project (Highly Efficient Green Operations)'),
    ('Cross-border link of the “Athus-Meuse” railway line', 'the cross-border Athus–Meuse railway link'),
    ('Study to upgrade the railway infrastructure in the Ottignies and Namur railway stations',
     'the study to upgrade Ottignies and Namur railway stations'),
]


def captured_project(tmp_path, title, *, duplicate=False):
    fields = dict(PROJECT_NUMBER='93534787', PROJECT_ACRONYM='2016-EU-TM-0121-W', PROJECT_TITLE=title)
    rows = [fields, dict(PROJECT_NUMBER='22222222', PROJECT_ACRONYM='2020-EU-TM-0001-W',
                        PROJECT_TITLE=title if duplicate else 'A different project')]
    stream = io.StringIO(); writer = csv.DictWriter(stream, fieldnames=list(fields))
    writer.writeheader(); writer.writerows(rows)
    raw = stream.getvalue().encode(); sha = hashlib.sha256(raw).hexdigest()
    path = tmp_path/'sha256'/sha[:2]/sha[2:4]/sha
    path.parent.mkdir(parents=True); path.write_bytes(raw)
    b = bundle(); b['review_bundle']['items'] = [b['review_bundle']['items'][4]]
    d = b['review_bundle']['items'][0]['payload']['data']
    d.update(case_version=2, question='Does the EU contribution for project “2016-EU-TM-0121-W” prove delivery within budget?')
    e = next(e for e in b['evidence'] if e['evidence_id'] == uid(507))
    e.update(artifact_sha256=sha, locator=json.dumps(dict(selector_type='csv_cell', encoding='utf-8', key={'PROJECT_NUMBER':'93534787'})))
    ctx = dict(entries={uid(507):dict(artifact_sha256=sha, excerpt=dict(fields=[[k,v,False] for k,v in fields.items()]))})
    return b, ctx, path


@pytest.mark.parametrize('title,name', NAMES)
def test_project_v3_names_resolve_uniquely_without_codes(tmp_path, title, name):
    from railway_engine.evaluation.checkpoint.project_names import repair_projects
    b, ctx, _ = captured_project(tmp_path, title); before = deepcopy(b)
    repaired, resolutions = repair_projects(b, ctx, [tmp_path])
    assert len(repaired) == 1 and repaired[0]['case_version'] == 3
    assert name in repaired[0]['question']
    assert '93534787' not in repaired[0]['question'] and '2016-EU-TM-0121-W' not in repaired[0]['question']
    assert resolutions[0]['matched_rows'] == 1 and resolutions[0]['capture_rows'] == 2
    assert resolutions[0]['title'] == title and resolutions[0]['name'] == name
    assert b == before


def test_duplicate_title_requires_disambiguation_instead_of_silent_selection(tmp_path):
    from railway_engine.evaluation.checkpoint.project_names import repair_projects
    b, ctx, _ = captured_project(tmp_path, 'Shared title', duplicate=True)
    with pytest.raises(ValueError, match='ambiguous'):
        repair_projects(b, ctx, [tmp_path])


def test_tampered_capture_or_title_cannot_issue_a_project(tmp_path):
    from railway_engine.evaluation.checkpoint.project_names import repair_projects
    b, ctx, path = captured_project(tmp_path, 'Original title')
    ctx['entries'][uid(507)]['excerpt']['fields'][-1][1] = 'Wrong title'
    with pytest.raises(ValueError, match='title'):
        repair_projects(b, ctx, [tmp_path])
    path.write_bytes(b'tampered')
    with pytest.raises(ValueError, match='capture'):
        repair_projects(b, ctx, [tmp_path])
