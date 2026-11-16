from copy import deepcopy
import pytest
from railway_engine.calculations import CalculationError
from railway_engine.widgets.versions.storage import execution_from_source


def test_passage_table_preserves_window_fence_and_no_record_edges(stored,window):
    from railway_engine.tools.workspace.document_checks import passage_source, derived_title, check_passage_widget
    before=deepcopy(stored)
    result=passage_source(stored)
    assert stored==before
    row_id=f"{window['passage_id']}:0:{window['end']}"
    assert result.source.table==[dict(row_id=row_id,values=dict(quote=window['text'],page=3),cells={},evidence_ids=[window['evidence_id']])]
    assert result.source.row_lineage=={row_id:[]} and not result.record_values
    assert result.descriptor['handle']==stored['handle']
    full=dict(ok=True,spec=dict(title=derived_title(stored),view=dict(preset='table')),execution=execution_from_source(result.source))
    check_passage_widget(full,stored)
    full['execution']['table'][0]['values']['quote']='made up'
    with pytest.raises(CalculationError): check_passage_widget(full,stored)


@pytest.mark.parametrize('change',['kind','generated','empty','fence'])
def test_unsafe_table_inputs_refuse(stored,change):
    from railway_engine.tools.workspace.document_checks import passage_source
    if change=='kind': stored['kind']='search_hits'
    elif change=='generated': stored['data'][0]['strength']='generated'
    elif change=='empty': stored['data'][0].update(text='',start=0,end=0)
    else: stored['render_tables']['evidence_manifest_sha']='b'*64
    with pytest.raises(CalculationError): passage_source(stored)


def test_rendered_packet_cannot_substitute_quote(stored,window,hit,draft,search_args):
    import asyncio
    from tests.engine.DT.test_runtime import Ports
    from railway_engine.tools.workspace.document_checks import check_passage_widget
    ports=Ports(window,stored,hit,draft,search_args,'normal')
    full=asyncio.run(ports.widget({},ports.widget_id,1))
    full['presentation']['render_tables']['main'][0]['values']['quote']='forged render'
    with pytest.raises(CalculationError):check_passage_widget(full,stored)
