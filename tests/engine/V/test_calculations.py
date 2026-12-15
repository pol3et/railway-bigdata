"""Hand oracles: spike 02/13/14/15/24/25/38 and additional frozen-cut guards."""

import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest
from .helpers import analyze_args, append, cell, index, source, uid, values


def refuse(calc, code, steps, sources):
    from railway_engine.calculations import CalculationError

    with pytest.raises(CalculationError) as error:
        calc.execute(steps, sources)
    assert error.value.code == code
    assert error.value.as_dict()["ok"] is False
    return error.value


def test_index_missing_zero_estimated_base(calc):
    for base, code in [(None, "BASE_MISSING"), ("0", "BASE_ZERO")]:
        s = source([("A", "2010", base), ("A", "2023", "30")])
        refuse(calc, code, [index()], {"s": s})
    refuse(calc, "BASE_MISSING", [index()], {"s": source([("A", "2011", "20")])})
    result = calc.execute(
        [index()],
        {
            "s": source(
                [("A", "2010", cell("20", "estimated_publisher")), ("A", "2023", "30")]
            )
        },
    )
    assert values(result) == ["100", "150"]
    assert [r["cells"]["indexed"]["value_status"] for r in result["table"]] == [
        "estimated_publisher"
    ] * 2


def test_append_compatible_and_duplicate_keys(calc):
    s, r = source([("A", "2010", "10")]), source([("A", "2023", "20")], source_id="r")
    before = deepcopy(s.table)
    result = calc.execute([append()], {"s": s, "r": r})
    assert values(result, "value") == ["10", "20"]
    assert [row["values"]["source_id"] for row in result["table"]] == ["s", "r"]
    assert s.table == before
    assert result["row_lineage"]["r-0"] == r.row_lineage["r-0"]
    refuse(
        calc,
        "DUPLICATE_KEYS",
        [append()],
        {"s": s, "r": source([("A", "2010", "20")], source_id="r")},
    )


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("definition_id", "other", "DEFINITION_DIFFERS"),
        ("metric_id", "other", "DEFINITION_DIFFERS"),
        ("frequency", "Q", "DEFINITION_DIFFERS"),
        ("unit_code", "km", "UNITS_DIFFER"),
        ("scale_to_base", "1000", "UNITS_DIFFER"),
        ("adjustment", "seasonal", "DEFINITION_DIFFERS"),
        ("price_basis", "constant", "DEFINITION_DIFFERS"),
    ],
)
def test_definition_and_unit_mismatch(calc, field, value, code):
    r = source([("B", "2010", "20")], source_id="r")
    if field in ("definition_id", "metric_id", "frequency"):
        setattr(r, field, value)
    else:
        r.columns[-1][field] = value
    refuse(calc, code, [append()], {"s": source(), "r": r})


def test_weakest_status_and_flags(calc):
    points = [
        ("A", "2010", cell("20", "provisional", raw=["p"])),
        ("A", "2015", cell("25", flags=["break"], raw=["b"])),
        ("A", "2023", cell("30", "estimated_publisher", raw=["e"])),
    ]
    result = calc.execute([index()], {"s": source(points)})
    end = result["table"][-1]["cells"]["indexed"]
    assert end["value_status"] == "estimated_publisher"
    assert end["cell_flags"] == ["break", "derived"]
    assert end["flags"] == ["e", "p"]
    assert any(d["code"] == "MIXED_STATUSES" for d in result["diagnostics"])


@pytest.mark.parametrize(
    "unsafe", [0.1, float("nan"), float("inf"), Decimal("0.1"), "NaN", "1e2"]
)
def test_decimal_no_float_boundary(calc, unsafe):
    refuse(
        calc,
        "DECIMAL_COERCION",
        [index()],
        {"s": source([("A", "2010", "20"), ("A", "2023", unsafe)])},
    )


@pytest.mark.parametrize(
    "target,base,scale,want",
    [
        ("1", "6", "100", "16.666666666667"),
        ("1", "8", "0.000000000004", "0.000000000001"),
        ("-1", "8", "0.000000000004", "-0.000000000001"),
        ("90071992547409.93", "2", "1", "45035996273704.965"),
        ("1", "200000000000001", "100", "0"),
        ("1", "199999999999999", "100", "0.000000000001"),
    ],
)
def test_round_half_away_at_twelve_places(calc, target, base, scale, want):
    result = calc.execute(
        [index(scale=scale)],
        {"s": source([("A", "2010", base), ("A", "2023", target)])},
    )
    assert values(result)[1] == want


def test_exact_difference_beyond_binary_and_decimal_context(calc):
    s = source(
        [
            ("A", "2010", "9007199254740993.0000000000001"),
            ("A", "2023", "9007199254740995.0000000000002"),
        ]
    )
    result = calc.analyze(s, analyze_args("difference"))
    assert result["rows"][0]["cells"]["difference"]["value"] == "2.0000000000001"


def test_endpoint_missing_no_nearest_substitute(calc):
    s = source(
        [
            ("HU", "2010", "7653"),
            ("HU", "2014", "7710"),
            ("HU", "2023", None),
            ("AT", "2010", "10263"),
            ("AT", "2023", "14435"),
        ]
    )
    result = calc.analyze(s, analyze_args())
    assert len(result["rows"]) == 1
    assert result["rows"][0]["cells"]["percent_change"]["value"] == "40.650881808438"
    assert result["refused"][0]["series"] == {"geo": "HU"}
    assert result["refused"][0]["reason"] == "ENDPOINT_MISSING"
    assert result["rows"][0]["input_row_ids"] == ["s-3", "s-4"]


def test_transitive_value_and_base_lineage(calc):
    s = source([("A", "2010", "20"), ("A", "2015", "25"), ("A", "2023", "30")])
    result = calc.execute(
        [
            index(),
            index("j", field="indexed", base_period="2015", **{"as": "reindexed"}),
        ],
        {"s": s},
    )
    assert values(result, "reindexed") == ["80", "100", "120"]
    lineage = {
        (r["record_id"], r["role"], r["step_id"]) for r in result["row_lineage"]["s-2"]
    }
    assert (uid("s-2"), "value", "i") in lineage
    assert (uid("s-0"), "base", "i") in lineage
    assert (uid("s-1"), "base", "j") in lineage
    assert (uid("s-0"), "base", "j") in lineage
    assert set(result["table"][-1]["evidence_ids"]) == {
        uid("evidence-s-0"),
        uid("evidence-s-1"),
        uid("evidence-s-2"),
    }


def test_summary_equals_analyze(calc):
    s = source(
        [
            ("HU", "2010", "7653"),
            ("HU", "2014", "7710"),
            ("HU", "2023", None),
            ("AT", "2010", "10263"),
            ("AT", "2023", "14435"),
        ]
    )
    summary = calc.summary(s, from_period="2010", to_period="2023")
    assert summary["percent_change"] == calc.analyze(s, analyze_args())
    assert summary["difference"] == calc.analyze(s, analyze_args("difference"))
    hu = next(r for r in summary["series"] if r["series"] == {"geo": "HU"})
    assert hu["first"]["period"] == "2010"
    assert hu["last"]["period"] == "2023" and hu["last"]["cell"]["value"] is None
    assert (hu["observed"], hu["expected"], hu["missing"]) == (2, 14, 12)


def test_unchanged_gap_survives_append_index(calc):
    s = source(
        [
            ("A", "2010", "20"),
            ("A", "2015", cell(None, reason="not_observed", raw=[":"])),
        ]
    )
    r = source(
        [
            ("B", "2010", "40"),
            ("B", "2015", cell(None, reason="suppressed", raw=["c"])),
        ],
        source_id="r",
    )
    result = calc.execute([append(), index()], {"s": s, "r": r})
    assert result["table"][1]["cells"]["indexed"] == s.table[1]["cells"]["value"]
    assert result["table"][3]["cells"]["indexed"] == r.table[1]["cells"]["value"]


def test_partial_endpoint_and_zero_base_refused_per_series(calc):
    s = source(
        [
            ("A", "2010", "0"),
            ("A", "2023", "2"),
            ("B", "2010", "1"),
            ("B", "2023", cell("2", flags=["partial"])),
        ]
    )
    result = calc.analyze(s, analyze_args())
    assert result["rows"] == []
    assert {r["reason"] for r in result["refused"]} == {"BASE_ZERO", "PARTIAL_ENDPOINT"}


def test_closed_steps_and_no_deferred_widget_operations(calc):
    refuse(calc, "UNSUPPORTED_FEATURE", [{"id": "x", "op": "change"}], {"s": source()})
    refuse(calc, "INVALID_ARGUMENT", [index(extra="SELECT 1")], {"s": source()})
    refuse(
        calc,
        "COLUMN_NOT_AT_POSITION",
        [index(field="value); DROP TABLE core.record;--")],
        {"s": source()},
    )
    refuse(calc, "AMBIGUOUS_AVERAGE", [index(field="average")], {"s": source()})


def test_stable_hashes_and_frozen_execution_schema(calc):
    from jsonschema import Draft202012Validator, FormatChecker
    from referencing import Registry, Resource

    from railway_engine.calculations import result_hashes

    root = Path(__file__).resolve().parents[3]
    schemas = [
        json.loads(p.read_text()) for p in (root / "contracts/schema").glob("*.json")
    ]
    registry = Registry().with_resources(
        (s["$id"], Resource.from_contents(s)) for s in schemas
    )
    schema = next(s for s in schemas if s["title"] == "ExecutionResult")
    first = calc.execute([index()], {"s": source()})
    Draft202012Validator(
        schema, registry=registry, format_checker=FormatChecker()
    ).validate(first)
    second = calc.execute([index()], {"s": source()})
    assert result_hashes(first) == result_hashes(second)
    second["durations_ms"] = {"i": 999}
    assert result_hashes(first) == result_hashes(second)
    second["table"][0]["cells"]["indexed"]["value"] = "101"
    assert result_hashes(first)["value_hash"] != result_hashes(second)["value_hash"]


def test_real_postgres_role_temp_cleanup_and_run_op(calc, connection):
    table, lineage, _diagnostics = calc.run_op(
        "rescale.index_base", [source()], index()
    )
    assert table[-1]["cells"]["indexed"]["value"] == "150"
    assert uid("s-0") in {x["record_id"] for x in lineage["s-1"]}
    assert (
        connection.execute(
            "SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema()"
        ).fetchone()[0]
        == 0
    )
    from psycopg.errors import InsufficientPrivilege

    with pytest.raises(InsufficientPrivilege):
        connection.execute("SELECT * FROM core.record LIMIT 1")


def test_run_op_span_uses_same_registry_and_surfaces_refusals(calc):
    s = source(
        [
            ("A", "2010", "20"),
            ("A", "2023", "30"),
            ("B", "2010", "1"),
            ("B", "2023", None),
        ]
    )
    table, lineage, diagnostics = calc.run_op(
        "change.pct", [s], dict(analyze_args(), id="span")
    )
    assert table[0]["cells"]["percent_change"]["value"] == "50"
    assert any(d["code"] == "ENDPOINT_MISSING" for d in diagnostics)
    assert {x["record_id"] for x in lineage["s-1"]} == {uid("s-0"), uid("s-1")}


def test_numeric_driver_float_is_refused(connection):
    from psycopg.types.numeric import FloatLoader

    from railway_engine.calculations import Executor

    connection.adapters.register_loader("numeric", FloatLoader)
    refuse(Executor(connection), "DECIMAL_COERCION", [index()], {"s": source()})
    assert (
        connection.execute(
            "SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema()"
        ).fetchone()[0]
        == 0
    )


def test_partial_index_requires_membership_proof(calc):
    s = source([("A", "2010", cell("20", flags=["partial"])), ("A", "2023", "30")])
    refuse(calc, "PARTIAL_ENDPOINT", [index()], {"s": s})


def test_output_overflow_refuses_and_does_not_publish(calc):
    s = source([("A", "2010", "1"), ("A", "2023", "9" * 256)])
    refuse(calc, "DECIMAL_COERCION", [index(scale="10")], {"s": s})


def test_run_op_cannot_bypass_schema_guards(calc):
    from railway_engine.calculations import CalculationError

    with pytest.raises(CalculationError) as error:
        calc.run_op("rescale.index_base", [source()], index(method="minmax"))
    assert error.value.code == "UNSUPPORTED_FEATURE"
    with pytest.raises(CalculationError) as error:
        calc.run_op(
            "change.pct", [source()], dict(analyze_args(), left_row_id="s-0", id="span")
        )
    assert error.value.code == "INVALID_ARGUMENT"


def test_coverage_counts_gaps_excludes_nonapplicable_and_edges(calc):
    s = source(
        [
            ("A", "2010", "20"),
            ("A", "2011", None),
            ("A", "2012", cell(None, reason="not_applicable")),
            ("A", "2013", cell(None, reason="outside_span")),
            ("A", "2014", "30"),
        ]
    )
    result = calc.execute([index()], {"s": s})
    coverage = result["coverage"][0]
    assert (coverage["observed"], coverage["expected"], coverage["fraction"]) == (
        2,
        3,
        "0.666666666667",
    )
    assert coverage["floor"] == "2/3"
    assert coverage["missing_members"] == ["2011"]
    assert coverage["not_applicable_members"] == ["2012"]


def test_rollback_does_not_commit_caller_or_leak_temporary_tables(calc, connection):
    connection.execute("CREATE TEMP TABLE caller_owned (id integer)")
    try:
        with pytest.raises(RuntimeError), connection.transaction():
            connection.execute("INSERT INTO caller_owned VALUES (1)")
            calc.execute([index()], {"s": source()})
            assert (
                connection.execute("SELECT count(*) FROM caller_owned").fetchone()[0]
                == 1
            )
            raise RuntimeError("caller rollback")
        assert (
            connection.execute("SELECT count(*) FROM caller_owned").fetchone()[0] == 0
        )
        assert connection.execute(
            "SELECT relname FROM pg_class WHERE relnamespace=pg_my_temp_schema() ORDER BY relname"
        ).fetchall() == [("caller_owned",)]
    finally:
        connection.execute("DROP TABLE caller_owned")


def test_declared_fields_bound_as_data_and_deferred_analyze_refused(calc):
    from railway_engine.calculations import CalculationError

    s = source(
        [
            ("A'); DROP TABLE core.record;--", "2010", "20"),
            ("A'); DROP TABLE core.record;--", "2023", "30"),
        ]
    )
    assert values(calc.execute([index()], {"s": s})) == ["100", "150"]
    for recipe in ("ratio", "share", "cagr", "index_to_base"):
        with pytest.raises(CalculationError):
            calc.analyze(s, analyze_args(recipe))


def test_duplicate_ids_and_row_limit_refused(calc):
    s = source()
    s.table[1]["row_id"] = s.table[0]["row_id"]
    refuse(calc, "DUPLICATE_KEYS", [index()], {"s": s})
    s = source()
    s.table = [s.table[0]] * 50001
    refuse(calc, "ROW_LIMIT_EXCEEDED", [index()], {"s": s})


@pytest.mark.parametrize(
    "frequency,start,end,missing",
    [("Q", "2023-Q1", "2023-Q4", 2), ("M", "2023-01", "2023-12", 10)],
)
def test_native_subannual_span_and_summary(calc, frequency, start, end, missing):
    s = source([("A", start, "20"), ("A", end, "30")], frequency=frequency)
    result = calc.summary(s, from_period=start, to_period=end)
    assert result["series"][0]["missing"] == missing
    assert (
        result["percent_change"]["rows"][0]["cells"]["percent_change"]["value"] == "50"
    )


@pytest.mark.parametrize(
    "mutation",
    [
        "not_row",
        "not_cells",
        "not_cell",
        "missing_measure_cell",
        "missing_column_metadata",
    ],
)
def test_malformed_source_returns_guard_not_python_error(calc, mutation):
    from railway_engine.calculations import CalculationError

    s = source()
    if mutation == "not_row":
        s.table[0] = None
    elif mutation == "not_cells":
        s.table[0]["cells"] = None
    elif mutation == "not_cell":
        s.table[0]["cells"]["value"] = "20"
    elif mutation == "missing_measure_cell":
        from .helpers import column

        s.columns.append(column("other", "decimal"))
        for row in s.table:
            row["values"]["other"] = "5"
    else:
        del s.columns[-1]["unit_code"]
    with pytest.raises(CalculationError) as error:
        calc.execute(
            [index(field="other" if mutation == "missing_measure_cell" else "value")],
            {"s": s},
        )
    assert error.value.code == "INVALID_ARGUMENT"


def test_run_op_decimal_scale_refusal_matches_execute(calc):
    from railway_engine.calculations import CalculationError

    with pytest.raises(CalculationError) as error:
        calc.run_op("rescale.index_base", [source()], index(scale=0.1))
    assert error.value.code == "DECIMAL_COERCION"


def test_malformed_step_and_source_reference_are_guarded(calc):
    refuse(calc, "INVALID_ARGUMENT", [None], {"s": source()})
    refuse(calc, "INVALID_ARGUMENT", [append()], {"s": source(), "r": None})


def test_append_warns_mixed_status_without_changing_cells(calc):
    s = source([("A", "2010", "20")])
    r = source([("A", "2023", cell("30", "estimated_publisher"))], source_id="r")
    result = calc.execute([append()], {"s": s, "r": r})
    assert result["table"][1]["cells"]["value"] == r.table[0]["cells"]["value"]
    assert result["diagnostics"][0]["code"] == "MIXED_STATUSES"


def test_source_metadata_scale_cannot_be_float(calc):
    s = source()
    s.columns[-1]["scale_to_base"] = 0.1
    refuse(calc, "DECIMAL_COERCION", [index()], {"s": s})


def test_timeout_rolls_back_temporary_work_and_preserves_connection(connection):
    from railway_engine.calculations import CalculationError
    from railway_engine.calculations.templates import PostgresTemplates

    engine = PostgresTemplates(connection)
    before = connection.execute("SHOW statement_timeout").fetchone()[0]
    with pytest.raises(CalculationError) as error, engine._rows([]):
        connection.execute("SELECT pg_sleep(10)")
    assert error.value.code == "TIMEOUT"
    assert connection.execute("SHOW statement_timeout").fetchone()[0] == before
    assert (
        connection.execute(
            "SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema()"
        ).fetchone()[0]
        == 0
    )


def test_shared_statistics_fixture_and_split_chain(calc):
    from railway_engine.calculations import result_hashes

    root = Path(__file__).resolve().parents[3]
    fixture = json.loads(
        (root / "tests/fixtures/contracts/examples/statistics.json").read_text()
    )
    case = fixture["cases"][0]
    points = [
        (
            r["geo"],
            r["period"],
            {
                k: r[k]
                for k in (
                    "value",
                    "value_status",
                    "cell_flags",
                    "missing_reason",
                    "missing_detail",
                    "flags",
                )
            },
        )
        for r in case["expected"]["rows"]
    ]
    s = source(points)
    result = calc.execute([index()], {"s": s})
    assert len(result["table"]) == case["expected"]["requested_rows"] == 28
    missing = [
        r
        for r in result["table"]
        if r["values"]["geo"] == "HU" and r["values"]["period"] >= "2015"
    ]
    assert len(missing) == 9 and all(
        r["cells"]["indexed"]["missing_reason"] == "not_observed" for r in missing
    )
    summary = calc.summary(s, from_period="2010", to_period="2023")
    assert (
        summary["percent_change"]["rows"][0]["cells"]["percent_change"]["value"]
        == case["expected"]["derived"][0]["percent_change"]
    )
    assert (
        summary["percent_change"]["refused"][0]["reason"]
        == case["expected"]["refused"][0]["code"]
    )
    next_step = index("j", field="indexed", **{"as": "again"})
    chain = calc.execute([index(), next_step], {"s": s})
    split = calc.execute(
        [next_step], {"s": s.with_result(result, value_field="indexed")}
    )
    assert result_hashes(chain)["value_hash"] == result_hashes(split)["value_hash"]
    assert result_hashes(chain)["lineage_hash"] == result_hashes(split)["lineage_hash"]


def test_append_validates_column_shape_before_compatibility(calc):
    s, r = source(), source([("B", "2010", "20")], source_id="r")
    del r.columns[-1]["unit_code"]
    refuse(calc, "INVALID_ARGUMENT", [append()], {"s": s, "r": r})

def test_reverse_summary_preserves_direction_base_evidence_and_coverage(calc):
    s=source([('A','2010','20'),('A','2011','25'),('A','2012','40')])
    a=calc.summary(s,from_period='2012',to_period='2010')
    diff=a['difference']['rows'][0]; pct=a['percent_change']['rows'][0]
    assert diff['cells']['difference']['value']=='-20'
    assert pct['cells']['percent_change']['value']=='-50'
    assert diff['input_row_ids']==['s-2','s-0']
    assert pct['input_row_ids']==['s-2','s-0']
    coverage=a['series'][0]
    assert (coverage['first']['period'],coverage['last']['period'])==('2012','2010')
    assert (coverage['observed'],coverage['expected'],coverage['missing'])==(3,3,0)

def test_reverse_change_zero_base_still_refuses_percentage(calc):
    s=source([('A','2010','20'),('A','2012','0')])
    a=calc.summary(s,from_period='2012',to_period='2010')
    assert a['difference']['rows'][0]['cells']['difference']['value']=='20'
    assert a['percent_change']['refused'][0]['reason']=='BASE_ZERO'
