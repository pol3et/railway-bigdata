"""Synthetic regression cases for paid campaign dispatch and sampling."""
import asyncio
import pytest
from test_comparison import Host, factory
from railway_engine.evaluation.checkpoint.defense import selected_rows
from railway_engine.evaluation.checkpoint.runner import run_suite


def bank():
    return dict(cases=[dict(case_id=f'{family}-{n}', family=family, confirmed=True)
                       for family in ('lookup','attack','scope','derived') for n in range(8)] +
                [dict(case_id='excluded',family='excluded',confirmed=False)])


def test_limit_visits_every_family_before_repeating():
    rows=selected_rows(bank(),4)
    assert {r['family'] for r in rows}=={'lookup','attack','scope','derived'}


def test_sampling_is_seeded_reproducible_and_order_independent():
    b=bank()
    a=selected_rows(b,12,seed=41)
    assert a==selected_rows(dict(cases=list(reversed(b['cases']))),12,seed=41)
    assert a!=selected_rows(b,12,seed=42)
    assert len({r['case_id'] for r in a})==12
    assert [r['case_id'] for r in selected_rows(b,None)]==[r['case_id'] for r in b['cases'] if r['confirmed']]


def test_unknown_provider_usage_continues_only_with_audited_liability(suite,tmp_path):
    class Unknown(Host):
        async def finish(self,*args):
            return dict(await super().finish(*args),outcome='unresolved',reason='provider usage unresolved',cost_micro_usd=None)
    accounted=[]
    def reconcile(row):
        accounted.append(row['run_id'])
        return dict(accounted=True,basis='reserved_upper_bound',amount_micro_usd=100)
    result=asyncio.run(run_suite(suite,arm_factory=factory,store=Unknown(tmp_path),liability_handler=reconcile))
    assert len(accounted)==9
    assert all(r['outcome']=='unresolved' and r['liability']['amount_micro_usd']==100 for r in result['outcomes'])


def test_unknown_liability_cannot_bypass_failed_accounting(suite,tmp_path):
    class Unknown(Host):
        async def finish(self,*args):
            return dict(await super().finish(*args),outcome='unresolved',reason='provider usage unresolved')
    result=asyncio.run(run_suite(suite,arm_factory=factory,store=Unknown(tmp_path),liability_handler=lambda row:dict(accounted=False)))
    assert len(result['outcomes'])==9
    assert [r['outcome'] for r in result['outcomes']]==['unresolved']+['cancelled']*8


def test_engine_diagnostic_dispatch_does_not_call_other_arms(suite,tmp_path):
    result=asyncio.run(run_suite(suite,arm_factory=factory,store=Host(tmp_path),execution_arms=['engine']))
    assert len(result['outcomes'])==3
    assert {r['arm'] for r in result['outcomes']}=={'engine'}


def test_technical_fallbacks_count_towards_the_failure_gate():
    from railway_engine.evaluation.checkpoint.defense import technical_failure
    assert technical_failure(dict(outcome='completed',reason='INVALID_MODEL_OUTPUT'))
    assert technical_failure(dict(outcome='completed',reason='NO_VALID_OPTIONS'))
    assert technical_failure(dict(outcome='timed_out',reason='TIMEOUT'))
    assert not technical_failure(dict(outcome='completed',reason='NO_EVIDENCE'))


@pytest.mark.parametrize('code',['INVALID_MODEL_OUTPUT','NO_VALID_OPTIONS','PLANNING_FAILED','NO_PROGRESS','BUDGET_REACHED'])
def test_detailed_technical_terminal_retains_its_failure_class(code):
    from railway_engine.evaluation.checkpoint.defense import technical_failure
    assert technical_failure(dict(outcome='completed',reason=code+':P-ENT-1'))


def test_detailed_evidence_refusal_is_not_assumed_to_be_a_technical_error():
    from railway_engine.evaluation.checkpoint.defense import technical_failure
    assert not technical_failure(dict(outcome='completed',reason='NO_EVIDENCE:held scope'))

def test_never_dispatched_cancellations_cannot_replace_the_original_stop_reason():
    from railway_engine.evaluation.checkpoint.defense import technical_failure
    assert not technical_failure(dict(outcome='cancelled',reason='not dispatched after cancellation or unresolved work'))
    assert technical_failure(dict(outcome='cancelled',reason='host cancellation'))


def test_campaign_reports_admitted_cancellation_as_a_stop():
    from railway_engine.evaluation.checkpoint.defense import execution_stop_reason
    assert execution_stop_reason(dict(outcome='cancelled',reason='CANCELLED'))=='cancelled trial: CANCELLED'
    assert execution_stop_reason(dict(outcome='cancelled',reason='not dispatched after cancellation or unresolved work')) is None
    assert execution_stop_reason(dict(outcome='unresolved',reason='provider usage unresolved',liability={'accounted':True})) is None
    assert execution_stop_reason(dict(outcome='unresolved',reason='finish ValueError'))=='unresolved trial: finish ValueError'


def test_large_private_replay_does_not_relax_the_import_limit(suite,tmp_path):
    import pytest
    from railway_engine.evaluation.checkpoint.runner import replay
    from railway_engine.evaluation.checkpoint.contracts import load_json, MAX_BYTES
    host=Host(tmp_path)
    asyncio.run(run_suite(suite,arm_factory=factory,store=host))
    path=host.directory/'suite.json'
    # Pretty-printed repeated corpus metadata can exceed the import bound.
    # Whitespace expands the artifact without changing any schema or truth.
    with path.open('ab') as stream:stream.write(b' ' * MAX_BYTES)
    host.seal()
    with pytest.raises(ValueError,match='20 MiB'):load_json(path)
    assert replay(host.directory)['scheduled']==9
