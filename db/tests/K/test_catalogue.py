from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest

from db.tests.K.helpers import actor, publish_sources


@pytest.fixture
def loaded(db, tmp_path):
    publish_sources(db, tmp_path)
    from railway_engine.catalogue.reference import import_reference
    import_reference(db, **actor(db))
    return db


@pytest.fixture
def accepted(loaded):
    from railway_engine.catalogue import Catalogue, accept_reference

    accept_reference(loaded, **actor(loaded))
    return Catalogue.from_connection(loaded)


def test_passenger_traffic_prefers_pkm(accepted):
    result = accepted.search(query="passenger traffic Hungary", kind="metrics")
    assert result["entries"][0]["metric_id"] == "rail.passenger_km"
    assert result["geos"] == ["HU"]
    for text in ["Personenkilometer Ungarn", "utaskilométer Magyarország"]:
        assert (
            accepted.search(query=text, kind="metrics")["entries"][0]["metric_id"]
            == "rail.passenger_km"
        )
    assert (
        accepted.search(query="passengers", kind="metrics")["entries"][0]["metric_id"]
        == "rail.passengers"
    )


def test_primary_rule_uses_one_comparable_binding(accepted):
    choice = accepted.select_binding(
        "rail.passenger_km", ["HU", "AT"], "A", "2010", "2023"
    )
    assert choice["binding_id"] == "eurostat.rail_pa_total.mio_pkm"
    assert choice["publishers_check"] is None
    assert choice["corroboration"] is None
    assert choice["coverage"]["cells_expected"] == 28
    assert choice["coverage"]["cells_observed"] == 19


@pytest.mark.parametrize('metric,suffix', [
    ('rail.route_km', 'total'),
    ('rail.electrified_route_km', 'rl_elc'),
    ('rail.non_electrified_route_km', 'rl_nelc'),
])
def test_line_length_uses_native_kilometres_and_all_years(accepted, metric, suffix):
    choice = accepted.select_binding(metric, ['AT', 'HU'], 'A', '1990', '2024')
    assert choice['binding_id'] == 'eurostat.rail_if_line_tr.' + suffix
    assert choice['unit'] == 'KM'
    assert choice['conversion_scale'] == '1'
    assert choice['coverage']['cells_expected'] == 70
    assert choice['coverage']['cells_observed'] == 70
    assert choice['coverage']['gap_count'] == 0
    assert choice['rollups'] == []
    sem = accepted.semantics[accepted.metrics[metric]['semantics_id']]
    assert sem['measure_kind'] == 'stock'
    assert sem['time_rollup'] == 'none'
    assert sem['additive_axes'] == []
    assert 'reference day is not pinned' in choice['definition_note']


def test_quarterly_population_note_preserved(accepted):
    choice = accepted.select_binding(
        "rail.passenger_km", ["HU"], "Q", "2023-Q1", "2023-Q4"
    )
    assert choice["population_note"] == "Detailed reporting only"
    assert choice["rolled_up_from"] is None
    assert choice["rollups"] == []
    assert "b" in choice["flags_used"]


def test_national_binding_not_same_definition_by_default(accepted):
    choice = accepted.select_binding("rail.passenger_km", ["HU"], "A", "2015", "2023")
    assert choice["binding_id"] == "eurostat.rail_pa_total.mio_pkm"
    assert choice["coverage"]["cells_observed"] == 0
    assert any(
        x["binding_id"] == "ksh.sza0016.mio_pkm" for x in choice["related_bindings"]
    )


def test_named_binding_supported(accepted):
    choice = accepted.select_binding(
        "rail.passengers",
        ["HU", "AT"],
        "A",
        "2023",
        "2023",
        binding_id="ksh.sza0016.mio_pas",
    )
    assert choice["unit"] == "THS_PAS"
    assert choice["conversion_scale"] == "1000"
    assert choice["coverage"]["missing"] == [
        {"geo": "AT", "period": "2023", "missing_reason": "not_covered"}
    ]
    assert choice["coverage"]["cells_observed"] == 1
    assert choice["population_note"] == "Interurban passenger transport"


def test_coverage_reports_hungarian_annual_gaps(accepted):
    coverage = accepted.coverage(
        "eurostat.rail_pa_total.mio_pkm", ["HU"], "2010", "2023"
    )
    assert coverage["cells_expected"] == 14
    assert coverage["cells_observed"] == 5
    assert coverage["gap_count"] == 9
    assert coverage["missing"] == [
        {"geo": "HU", "period": str(y), "missing_reason": "suppressed"}
        for y in range(2015, 2024)
    ]


def test_unaccepted_binding_not_served(loaded):
    from railway_engine.catalogue import Catalogue, CatalogueError

    cat = Catalogue.from_connection(loaded)
    assert cat.search(query="passenger traffic", kind="metrics")["entries"] == []
    with pytest.raises(CatalogueError, match="BINDING_UNAVAILABLE"):
        cat.select_binding(
            "rail.passenger_km",
            ["HU"],
            "A",
            "2010",
            "2023",
            binding_id="eurostat.rail_pa_total.mio_pkm",
        )


def test_acceptance_appends_and_audits_once(loaded):
    from railway_engine.catalogue import accept_reference, validate_reference

    ctx = actor(loaded)
    assert validate_reference(loaded)["validated_bindings"] == 14
    result = accept_reference(loaded, **ctx)
    assert result["accepted_bindings"] == 14
    assert accept_reference(loaded, **ctx) == result
    assert (
        loaded.execute(
            "SELECT count(*) FROM catalog.metric_binding WHERE status='proposed'"
        ).fetchone()[0]
        == 14
    )
    assert (
        loaded.execute(
            "SELECT count(*) FROM catalog.metric_binding WHERE status='accepted'"
        ).fetchone()[0]
        == 14
    )
    assert (
        loaded.execute(
            "SELECT count(*) FROM ops.admin_action WHERE action='catalogue.accept'"
        ).fetchone()[0]
        == 1
    )
    with pytest.raises(ValueError, match="request"):
        accept_reference(loaded, **(ctx | {"reason": "substituted payload"}))
    assert validate_reference(loaded)["ok"] is True
    assert accept_reference(loaded, **actor(loaded))["appended"] is False


def test_acceptance_uses_actual_acceptance_time(loaded):
    from railway_engine.catalogue import Catalogue, accept_reference

    before = loaded.execute("SELECT clock_timestamp()").fetchone()[0]
    accept_reference(loaded, **actor(loaded))
    assert Catalogue.from_connection(loaded, system_asof=before).bindings == {}
    assert len(Catalogue.from_connection(loaded).bindings) == 14


def test_acceptance_rejects_missing_source_and_non_admin(db, loaded):
    from railway_engine.catalogue import accept_reference

    ctx = actor(loaded)
    reviewer = loaded.execute(
        "SELECT id FROM app.user_account WHERE platform_role='reviewer'"
    ).fetchone()[0]
    with pytest.raises(ValueError, match="admin"):
        accept_reference(loaded, **(ctx | {"actor_id": str(reviewer)}))
    assert (
        loaded.execute(
            "SELECT count(*) FROM ops.admin_action WHERE action='catalogue.accept'"
        ).fetchone()[0]
        == 0
    )


def test_validation_requires_published_native_sources(db):
    from railway_engine.catalogue import accept_reference, validate_reference

    report = validate_reference(db)
    assert report["ok"] is False
    assert len(report["errors"]) >= 14
    with pytest.raises(ValueError, match="validation"):
        accept_reference(db, **actor(db))


def test_reader_role_and_retired_binding(loaded, accepted):
    from railway_engine.catalogue import Catalogue

    loaded.execute(
        """INSERT INTO catalog.metric_binding
        SELECT (jsonb_populate_record(NULL::catalog.metric_binding,to_jsonb(b)||jsonb_build_object('id',%s::text,'version',3,'status','retired','recorded_at',clock_timestamp()))).*
        FROM catalog.metric_binding b WHERE binding_key='eurostat.rail_pa_total.mio_pkm' AND version=2""",
        (str(uuid4()),),
    )
    loaded.execute("SET LOCAL ROLE rail_catalog_reader")
    cat = Catalogue.from_connection(loaded)
    assert "eurostat.rail_pa_total.mio_pkm" not in cat.bindings
    assert (
        cat.coverage("ksh.sza0016.mio_pkm", ["HU"], "2023", "2023")["cells_observed"]
        == 1
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege), loaded.transaction():
        loaded.execute(
            "INSERT INTO catalog.term(term,language,target_kind,target_key,origin,version) VALUES ('x','en','metric','x','curated',99)"
        )


def test_no_applicable_value_is_not_a_gap(accepted):
    from railway_engine.catalogue import Catalogue

    snap = deepcopy(accepted.snapshot)
    series = next(
        s
        for s in snap["series"]
        if s["series_key"] == "A.MIO_PKM.HU"
        and s["dataset_id"]
        == accepted.bindings["eurostat.rail_pa_total.mio_pkm"]["dataset_id"]
    )
    obs = next(
        o
        for o in snap["observations"]
        if o["series_id"] == series["id"] and o["period_key"] == "2015"
    )
    obs.update(has_value=False, missing_reason="not_applicable")
    coverage = Catalogue(snap).coverage(
        "eurostat.rail_pa_total.mio_pkm", ["HU"], "2015", "2015"
    )
    assert coverage["gap_count"] == 0
    assert coverage["not_applicable"] == 1
    assert coverage["cells_observed"] == 0


def test_dimensions_explicitly_unavailable(accepted):
    result = accepted.search(query="geo", kind="dimensions")
    assert result["available"] is False
    assert result["code"] == "DIMENSIONS_UNAVAILABLE"


def test_project_alias_never_invents_an_entity(accepted):
    assert accepted.resolve_project_alias("  KORALMBAHN  ")["status"] == "unavailable"
    assert (
        accepted.resolve_project_alias("unrelated Koralm project")["status"]
        == "unknown"
    )


@pytest.mark.parametrize(
    "table,key_field,key,patch",
    [
        (
            "metric_binding",
            "binding_key",
            "eurostat.rail_pa_total.mio_pkm",
            {"conversion_scale": "2"},
        ),
        (
            "column_semantics",
            "semantics_key",
            "flow_passenger_km",
            {"additive_axes": ["geo"], "geo_rollup": "sum"},
        ),
        (
            "preference_policy",
            "policy_key",
            "pkm_default",
            {"scope": {"primary_classes": {"A": "rail.passenger_km.interurban"}}},
        ),
        ("term", "term", "passenger traffic", {"target_key": "rail.passengers"}),
    ],
)
def test_acceptance_rejects_unreviewed_definition_changes(
    loaded, table, key_field, key, patch
):
    from psycopg import sql
    from psycopg.types.json import Jsonb

    from railway_engine.catalogue import accept_reference

    loaded.execute(
        sql.SQL("""INSERT INTO catalog.{table}
        SELECT (jsonb_populate_record(NULL::catalog.{table},to_jsonb(t)||%s)).*
        FROM catalog.{table} t WHERE {key}=%s""").format(
            table=sql.Identifier(table), key=sql.Identifier(key_field)
        ),
        (Jsonb(patch | {"id": str(uuid4()), "version": 2}), key),
    ) if table != "term" else loaded.execute(
        """INSERT INTO catalog.term(id,term,language,target_kind,target_key,is_default,weight,origin,version,status)
            SELECT %s,term,language,target_kind,'rail.passengers',is_default,weight,origin,2,'proposed'
            FROM catalog.term WHERE term='passenger traffic'""",
        (str(uuid4()),),
    )
    with pytest.raises(ValueError, match="validation"):
        accept_reference(loaded, **actor(loaded))
    assert (
        loaded.execute(
            "SELECT count(*) FROM ops.admin_action WHERE action='catalogue.accept'"
        ).fetchone()[0]
        == 0
    )


def test_project_alias_resolves_published_project_not_grant_or_shadow(
    loaded, accepted, tmp_path
):
    from db.tests.K.helpers import publish_project_alias
    from railway_engine.catalogue import Catalogue

    publish_project_alias(loaded, tmp_path, entity_type="funding_record")
    publish_project_alias(loaded, tmp_path, role="shadow")
    assert (
        Catalogue.from_connection(loaded).resolve_project_alias("Koralm")["status"]
        == "unavailable"
    )
    project = publish_project_alias(loaded, tmp_path)
    result = Catalogue.from_connection(loaded).resolve_project_alias("Koralm")
    assert result["project_id"] == project


def test_ksh_line_scope_has_its_own_range_gaps_and_eurostat_stays_unchanged(accepted):
    national = accepted.select_binding('rail.operated_standard_gauge_route_km', ['HU'], 'A', '2001', '2025')
    assert national['binding_id'] == 'ksh.sza0030.operated_route_km'
    assert national['coverage']['cells_expected'] == 25
    assert national['coverage']['cells_observed'] == 19
    assert national['coverage']['gap_count'] == 6
    assert national['unit'] == 'KM' and national['conversion_scale'] == '1'
    eurostat = accepted.select_binding('rail.route_km', ['AT'], 'A', '1990', '2024')
    assert eurostat['binding_id'] == 'eurostat.rail_if_line_tr.total'
    assert eurostat['coverage']['cells_expected'] == eurostat['coverage']['cells_observed'] == 35


def test_national_line_recipe_compiles_separate_full_ranges_in_national_first_order(accepted):
    import json
    from pathlib import Path
    from railway_engine.ask.compile import compile_ask
    folder = Path(__file__).resolve().parents[3] / 'config/skills/statistics/recipes'
    ask = json.loads((folder / 'national-line.ask.json').read_text())
    pipeline = compile_ask(ask, accepted.snapshot,
        question='Show railway line length for Hungary for all years as a chart', trusted_context={})
    assert [(s['binding_id'], s['period_from'], s['period_to']) for s in pipeline.sources] == [
        ('ksh.sza0030.operated_route_km', '2001', '2025'),
        ('eurostat.rail_if_line_tr.total', '1990', '2024')]
    assert sum(bool(a['material']) for a in pipeline.assumptions) <= 2
    assert not any(a['code'] == 'ENTITY_READING' for a in pipeline.assumptions)
    assert pipeline.coverage['expected'] == 60
    assert pipeline.coverage['observed'] == 54
    assert len(pipeline.coverage['missing']) == 6
