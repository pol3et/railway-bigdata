"""PostgreSQL publication and source replay for the retained Eurostat fixture."""
import gzip
from io import BytesIO
import json
from decimal import Decimal
from pathlib import Path

import pytest

from db.tests.A.test_generic_intake import setup, snapshot, saved_targets

FIXTURE = Path(__file__).resolve().parents[3] / "tests/fixtures/A/rail_if_line_tr"


def test_electrification_import_rollback_retry_units_flags_and_source_window(db, tmp_path):
    from railway_engine.acquisition.stats.intake import import_manifest
    from railway_engine.api.evidence.statistics import decode_resolved

    package = json.loads((FIXTURE / "manifest.json").read_text())
    store, recipe, profile, actor = setup(db, tmp_path, package)
    for capture in package["captures"]:
        role = capture["item_key"].split(":")[-1]
        raw = gzip.decompress((FIXTURE / ("data.csv.gz" if role == "data" else "structure.xml.gz")).read_bytes())
        store.put(BytesIO(raw), dict(source_id=recipe.config["source"]["source_id"],
                                    artifact_class="publisher_response", durability="original",
                                    retention_class="original", run_id=None, media_type=capture["media_type"]))
    before = snapshot(db)
    with pytest.raises(RuntimeError, match="killed before publication commit"), db.transaction():
        assert import_manifest(db, store, package, actor_context=actor)["record_count"] == 210
        raise RuntimeError("killed before publication commit")
    assert snapshot(db) == before
    result = import_manifest(db, store, package, actor_context=actor)
    assert result["record_count"] == 210
    published = snapshot(db)
    assert import_manifest(db, store, package, actor_context=actor)["reading_id"] == result["reading_id"]
    assert snapshot(db) == published
    assert db.execute("SELECT count(*) FROM stats.observation WHERE flags @> ARRAY['i']").fetchone()[0] == 21
    assert db.execute("SELECT count(*) FROM stats.observation WHERE flags @> ARRAY['i'] AND value_status<>'estimated_publisher'").fetchone()[0] == 0
    row = db.execute(
        "SELECT o.value_num,o.value_raw,o.value_status,s.unit_code,s.unit_multiplier FROM stats.observation o "
        "JOIN stats.series s ON s.id=o.series_id WHERE o.period_key='2003' AND "
        "s.dimensions @> '{\"geo\":\"AT\",\"tra_infr\":\"RL_ELC\",\"n_tracks\":\"TOTAL\"}'"
    ).fetchone()
    assert row == (Decimal("3416"), "3416", "estimated_publisher", "KM", Decimal("1000"))
    assert db.execute("SELECT input_manifest_sha FROM core.reading WHERE id=%s", (result["reading_id"],)).fetchone()[0]
    context, targets = saved_targets(db)
    target = next(t for t in targets if t["capture"]["selector"]["key"]["geo"] == "AT"
                  and t["capture"]["selector"]["key"]["tra_infr"] == "RL_ELC"
                  and t["capture"]["selector"]["key"]["TIME_PERIOD"] == "2003")
    window = decode_resolved(target, dict(rows_before=0, rows_after=0, columns=[]), db,
                             str(store.root), str(tmp_path / "README.md"), context)["window"]
    assert window["rows"][0][window["focus"]["c"]] == "3416"
    assert "imputed" in window["flags_legend"]["i"].lower()
