"""Remaining-rule alternatives must survive the real scoped hydration port."""
import asyncio

import pytest

from railway_engine.ask.compile import CompileError, apply_patch
from railway_engine.rules.options import options_from_violation
from tests.engine.TE.conftest import db, ctx
from .test_statistics_ports import ports, request, QUESTION, policy_compile


@pytest.mark.parametrize('case', ['normalization', 'future', 'combined'])
def test_blocked_request_returns_checked_executable_options_through_real_port(db, ctx, policy_compile, case):
    policy, _ = policy_compile
    p = ports(db)
    value, question = request(), QUESTION
    if case in ('normalization', 'combined'):
        value['normalization'] = dict(kind='per_capita',denominator=None,origin={'heard':'per capita'})
        question += ' per capita'
    if case in ('future', 'combined'):
        value['period'] = dict(**{'from':'2030','to':'2030'},origin={'heard':'2030'})
        value['steps'] = [{'op':'select_point','period':'2030'}]
        value['outputs'] = [{'show':'step','step':0}]
        question += ' 2030'
    with pytest.raises(CompileError) as caught:
        asyncio.run(p.compile_statistics(ctx,value,question=question,trusted_context={},skill=policy))
    offered = [o for v in caught.value.violations for o in options_from_violation(v)]
    assert offered, 'A rule-blocked request must retain value-checked alternatives at the runtime port'
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0
    for option in offered:
        frozen = asyncio.run(p.compile_statistics(ctx,apply_patch(value,option.patch),
            question=question,trusted_context={},skill=policy))
        answer = asyncio.run(p.execute_statistics(ctx,frozen))
        assert answer.citations and answer.answer['not_applied']
        assert option.coverage.usable_output_cells > 0


def test_hydration_retains_history_but_does_not_read_foreign_country_witness_values(db, ctx, policy_compile):
    policy, _ = policy_compile
    p = ports(db)
    value = request()
    value.update(steps=[],outputs=[{'show':'series'}])
    value['period'].update({'from':'2013','to':'2014'})
    frozen = asyncio.run(p.compile_statistics(ctx,value,question=QUESTION,trusted_context={},skill=policy))
    series = {s['id']:s for s in frozen.snapshot['series']}
    hydrated = [o for o in frozen.snapshot['observations'] if 'value_num' in o]
    assert hydrated and all(series[o['series_id']]['dimensions']['geo'] == 'AT' for o in hydrated)
    assert any(o['period_key'] == '2010' for o in hydrated)
    assert frozen.pipeline.period_from == '2013' and frozen.pipeline.period_to == '2014'
