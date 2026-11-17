from copy import deepcopy

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.tools.workspace.service import check_preset


def test_bar_and_table_accept_only_pinned_pipeline_analyses():
    source=dict(kind='analysis',render_tables={'pipeline_sha256':'a'*64})
    check_preset(source,'bar')
    check_preset(source,'table')
    for extra in ({},{'pipeline_sha256':'not-a-digest'}):
        with pytest.raises(CalculationError):
            check_preset(dict(kind='analysis',render_tables=extra),'bar')


def test_persisted_focus_changes_presentation_hash_without_reordering_cells():
    from railway_engine.tools.workspace.rendering import with_highlight
    from railway_engine.ask.catalogue import ReferenceData
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.execute import execute_pipeline
    from tests.engine.AP.fixtures import ask,snapshot,TERRITORIES,Q2
    value=ask(2);value['highlight']=[]
    data=snapshot()
    pipeline=compile_ask(value,data,question=Q2,reference=ReferenceData(territories=TERRITORIES))
    original=execute_pipeline(pipeline,data,None)['views'][0]
    before=deepcopy(original)
    highlighted=with_highlight(original,['AT'])
    repeated=with_highlight(before,['AT'])
    assert highlighted==repeated and highlighted['render_hash']!=before['render_hash']
    assert original==before
    assert [r['row_id'] for r in highlighted['render_tables']['main']]==[r['row_id'] for r in before['render_tables']['main']]
    assert [r['cells'] for r in highlighted['render_tables']['main']]==[r['cells'] for r in before['render_tables']['main']]
    assert all(r['values']['_vw_highlight']==('selected' if r['values']['geo']=='AT' else 'other')
               for r in highlighted['render_tables']['main'])
