"""Pure typed request/output regressions, with no live database fixture."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from railway_engine.ask.compile import CompileError
from railway_engine.ask.requirements import check_requested
from .intent_fixtures import requirement

CASES = {c["id"]: c for c in json.loads((Path(__file__).parents[2] / "fixtures/fix-coverage/recorded.json").read_text(encoding="utf-8"))["cases"]}

def test_terminal_summary_covers_exact_declared_absolute_and_percentage_changes():
    ask=deepcopy(CASES['QA004']['asks'][-1])
    ask['period'].update({'from':'2008','to':'2009'})
    ask['steps']=[dict(op='summary',**{'from':'2009','to':'2008'})]
    ask['outputs']=[dict(show='step',step=0)]
    ask['requested']=[requirement('change.diff',start='2009',end='2008',unit='MIO_TKM'),
                      requirement('change.pct',start='2009',end='2008',unit='percent')]
    pipeline=SimpleNamespace(geos=('HU',),step_shapes=(SimpleNamespace(semantics={'unit_code':'MIO_TKM'}),))
    assert check_requested(ask,pipeline=pipeline)
    for idx, wrong in [(0,'percent'),(1,'MIO_TKM')]:
        changed=deepcopy(ask); changed['requested'][idx]['unit']=wrong
        with pytest.raises(CompileError,match='REQUEST_COVERAGE'): check_requested(changed,pipeline=pipeline)
    changed=deepcopy(ask); changed['requested'][1]['start']='2008'
    with pytest.raises(CompileError,match='REQUEST_COVERAGE'): check_requested(changed,pipeline=pipeline)


def test_recorded_implicit_siblings_bind_only_to_explicitly_declared_native_source():
    from railway_engine.ask.requirements import bind_declared_endpoint_siblings
    ask=deepcopy(CASES['QA004']['asks'][-1])
    ask['period'].update({'from':'2008','to':'2009'})
    ask['steps']=[dict(op='change.diff',by='geo',**{'from':'2008','to':'2009'}),
                  dict(op='change.pct',by='geo',**{'from':'2008','to':'2009'})]
    ask['outputs']=[dict(show='step',step=0),dict(show='step',step=1)]
    ask['requested']=[requirement('change.diff',start='2008',end='2009',unit='MIO_TKM',input_operation='series'),
                      requirement('change.pct',start='2008',end='2009',unit='percent',input_operation='series')]
    before=deepcopy(ask)
    fixed=bind_declared_endpoint_siblings(ask)
    assert ask==before
    assert fixed['steps'][1]['input']=={'kind':'native','index':0}
    assert fixed['requested']==ask['requested'] and fixed['outputs']==ask['outputs']
    assert check_requested(fixed)
    for damage in ('explicit','scope','missing_request','upstream'):
        other=deepcopy(ask)
        if damage=='explicit': other['steps'][1]['input']={'kind':'step','index':0}
        if damage=='scope': other['requested'][1]['start']='2007'
        if damage=='missing_request': other['requested'].pop(0)
        if damage=='upstream': other['requested'][1]['input_operation']='change.diff'
        assert bind_declared_endpoint_siblings(other)==other
