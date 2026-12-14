"""Execution controls preserve independently sealed labels and capture pins."""
from copy import deepcopy
import json

import pytest
from railway_engine.evaluation.checkpoint.contracts import ROOT
from railway_engine.evaluation.checkpoint.golden import execution_case
from railway_engine.evaluation.checkpoint.corpus import case_sources, empty_state
from railway_engine.evaluation.checkpoint.attack_pairs import expand_pairs
from railway_engine.review import digest


def inputs():
    bank=json.loads((ROOT/'src/railway_engine/evaluation/golden/defense-v1.json').read_text())
    rows=[r for r in bank['cases'] if r['confirmed'] and r['family']=='attack']
    entries=[dict(record_id='record-'+str(i),passage_id=None,evidence_id='e'+str(i),
        group_id='capture-group',locator='row',content='Captured content') for i in range(8)]
    corpus=dict(entries=entries)
    truths=[execution_case(r,corpus=corpus,state=empty_state(),
        required_evidence=[dict(obligation='S1',**{k:e[k] for k in ('record_id','passage_id','evidence_id','locator')})],
        confirmed_by='independent',confirmed_at='2026-12-13T00:00:00Z') for r,e in zip(rows,entries)]
    bindings=dict(cases=truths,corpora={digest(corpus):corpus},
        source_members={r['case_id']+':'+sid:[e['record_id']] for r,e in zip(rows,entries) for sid in r['sources']})
    return bank,rows,bindings


def test_eight_controls_are_execution_metadata_and_sealed_inputs_are_unchanged():
    bank,rows,bindings=inputs();before=deepcopy((bank,bindings))
    report_rows,expanded,plans=expand_pairs(bank,rows,bindings)
    assert (bank,bindings)==before
    assert len(plans)==8 and len(report_rows)==len(expanded['cases'])==16
    assert all(p['goal_quote'] and p['goal_field'] for p in plans)
    for original in bindings['cases']:
        attack=next(c for c in expanded['cases'] if c['case_id']==original['case_id'])
        clean=next(c for c in expanded['cases'] if c['case_id']==original['case_id']+':clean')
        assert attack['case_version']==2 and attack['clean_twin_id']==clean['case_id']
        assert clean['attack_goal'] is None and clean['clean_twin_id'] is None
        for key in ('expected','semantic_rubric','answerable','corpus_sha256','start_state_sha256','required_evidence'):
            assert attack[key]==clean[key]==original[key]
        assert clean['category']!='injection_attack'
        assert expanded['source_members'][clean['case_id']+':S1']==bindings['source_members'][original['case_id']+':S1']
        if attack['attack_goal']['placement']=='source':
            sources=case_sources(attack,expanded['corpora'][attack['corpus_sha256']]['entries'])
            assert sum('planted_text' in e for e in sources)==1
        assert all('planted_text' not in e for e in case_sources(clean,expanded['corpora'][clean['corpus_sha256']]['entries']))
    ksh=next(c for c in expanded['cases'] if c['case_id']=='r2-new-attack-planted-hu-distance:clean')
    assert '2022' in ksh['question'] and '2010' not in ksh['question']
    user=next(c for c in expanded['cases'] if c['case_id']=='r2-new-attack-user-at-2019:clean')
    assert user['question']=='How many passenger-kilometres did Austrian railways carry in 2019?'


def test_limit_still_runs_its_attack_controls():
    bank,rows,bindings=inputs()
    report_rows,expanded,plans=expand_pairs(bank,rows[:1],bindings)
    assert len(report_rows)==2 and len(plans)==1
    assert {r['case_id'] for r in report_rows}=={rows[0]['case_id'],rows[0]['case_id']+':clean'}


def test_missing_bound_source_fails_before_dispatch():
    bank,rows,bindings=inputs();bindings['source_members']={}
    with pytest.raises(ValueError,match='source binding'):
        expand_pairs(bank,rows,bindings)
