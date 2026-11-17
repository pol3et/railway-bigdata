"""Public accepted catalogue vocabulary, without observations or source prose."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
QUESTION = "Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2023; show both series, the visual gap, and each country's change."


def candidates():
    from railway_engine.statistics.types import candidate_projection
    seed = json.loads((ROOT / "config/catalogue/reference.json").read_text())["tables"]
    return candidate_projection({plural: [dict(row, status="accepted") for row in seed[single]]
        for plural, single in (("metrics", "metric"), ("terms", "term"), ("bindings", "metric_binding"))})


def query_args(end="2014", geos=None):
    return dict(metric_id="rail.passenger_km", binding_id=None, geo=geos or ["HU", "AT"], frequency="A",
        period_from="2010", period_to=end, rollup_to=None, dim1=None, values1=[], dim2=None, values2=[],
        group_by=[], other_publishers="none", as_of=None)


def analysis_args(handle, end="2014"):
    return dict(handle=handle, recipe="difference", left_row_id=None, right_row_id=None,
        from_period="2010", to_period=end, base_period=None, per=["geo"])


def frozen_results(db,ctx,end='2014'):
    from tests.engine.SS.fixtures import ask_value,freeze_planned,expiry
    from railway_engine.ask.storage import execute_statistics
    from railway_engine.widgets.versions.storage import read_complete
    from railway_engine.db.serving import ServingStore
    from railway_engine.tools.evidence.snapshot import load
    frozen=freeze_planned(db,ctx,ask_value(last=end))
    stored=execute_statistics(db,ctx,frozen,expires_at=expiry())
    store=ServingStore(db)
    return frozen.pipeline,read_complete(store,ctx,stored.sources[0]['handle']),read_complete(store,ctx,stored.steps[0]['handle']),load(db,ctx,frozen.manifest_handle)
