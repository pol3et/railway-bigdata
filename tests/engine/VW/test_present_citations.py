from copy import deepcopy
from uuid import UUID

from railway_engine.widgets.presets import compile_view
from railway_engine.widgets.presets.summary import single_period_summary
from .fixtures import WIDGET_ID, execution, source


def test_numeric_annotation_cites_only_its_series_inputs():
    src=source()
    src.table=src.table[:1]
    src.row_lineage={src.table[0]['row_id']:src.row_lineage[src.table[0]['row_id']]}
    src.table[0]['evidence_ids']=[str(UUID(int=91))]
    other=deepcopy(src.table[0]);other['row_id']='other';other['values']['geo']='HU';other['evidence_ids']=[str(UUID(int=92))]
    src.table.append(other);src.row_lineage['other']=deepcopy(next(iter(src.row_lineage.values())))
    packet=compile_view('table',execution(src),src,widget_id=WIDGET_ID,version=1,summary=single_period_summary(src))
    annotations=packet['render_tables']['annotations']
    assert [a['evidence_ids'] for a in annotations]==[[str(UUID(int=91))],[str(UUID(int=92))]]
