"""Versioned presentation survives actual stream storage and report reopening."""
from copy import deepcopy

import pytest

from railway_engine.api.stream.http import terminal
from railway_engine.runtime.loop.limitations import limitation_answer, statistics_limitation
from tests.engine.RL.test_statistics_gaps import missing_result, project
from tests.engine.ST.test_recovery import db, setup


@pytest.mark.parametrize('kind', ['gap', 'limitation', 'legacy'])
def test_statistics_presentation_persists_and_replays_unchanged(db, kind):
    store, boot, admitted=setup(db)
    answer=(limitation_answer(statistics_limitation('MODEL_UNQUALIFIED',planning=True)) if kind=='limitation'
            else project([missing_result(['2015','2016','2018'])]))
    if kind=='legacy':
        for coverage in answer['coverage']:coverage.pop('gap')
    original=deepcopy(answer)
    store.append(admitted['context'], dict(seq=1,part_id='a:'+admitted['run_id'],type='data-answer',data=answer))
    store.finish(admitted['context'],terminal(admitted['run_id'],answer['status'],'fixture'))
    assert store.admit(admitted['request'])['replayed']
    saved=next(e['event']['data'] for e in store.read(admitted['run_id'])['events'] if e['event']['type']=='data-answer')
    assert saved==original
    reopened=next(p['part']['data'] for p in store.snapshot(boot['report_id'])['parts'] if p['part']['type']=='data-answer')
    if kind=='gap':
        gap=reopened['coverage'][0]['gap']
        assert gap['missingReason']=='suppressed'
        assert gap['ranges']==[{'from':'2015','to':'2016'},{'from':'2018','to':'2018'}]
        assert [c['period'] for c in gap['cells']]==['2015','2016','2018']
    elif kind=='limitation':
        assert reopened['limitation']==answer['limitation']
    else:
        assert 'gap' not in reopened['coverage'][0] and 'limitation' not in reopened
    assert db.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s',(admitted['run_id'],)).fetchone()[0]==0
