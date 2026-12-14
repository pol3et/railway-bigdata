"""Curated-reference validation and explicit, append-only owner acceptance."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from psycopg import sql
from psycopg.rows import dict_row, tuple_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
TABLE_KEYS = {
    "column_semantics": ["semantics_key"],
    "metric": ["metric_key"],
    "metric_binding": ["binding_key"],
    "preference_policy": ["policy_key"],
    "term": ["term_norm", "language", "target_kind", "target_key"],
}
IMPORT_FIELDS = {
    "column_semantics": "id version status semantics_key measure_kind unit_code unit_dimension scale_to_base additive_axes time_rollup geo_rollup price_basis currency adjustment flag_rules",
    "metric": "id version status metric_key label definition semantics_id numerator_metric_id denominator_metric_id",
    "metric_binding": "id version status binding_key metric_id dataset_id native_filter dimension_map frequency semantics_id conversion_scale conversion_offset comparability_class compiled_from_source_ids default_codes population_note definition_note derived_from_binding_id rationale",
    "preference_policy": "id version status policy_key metric_id scope tie_behaviour agreement_tolerance rationale",
    "preference_rule": "policy_id binding_id status version use_when conditions ordinal",
    "term": "id version status term language target_kind target_key is_default weight origin",
}


def _import_reviewed_rows(db, actor_id):
    """Stage only missing identities from the shipped reference, never arbitrary SQL.

    Resolve graph references by stable keys against the latest live versions.
    Existing rows are left intact and full validation checks their definitions.
    The caller holds the catalogue lock and owns the transaction/admin check.
    """
    config = reference_config()
    tables = config["tables"]
    if (set(tables) != set(IMPORT_FIELDS)
            or sum(map(len, tables.values())) > 10000
            or len(json.dumps(config)) > 2000000):
        raise ValueError("Reviewed proposal exceeds the table/size allowlist")
    for table, rows in tables.items():
        if any(set(row) - set(IMPORT_FIELDS[table].split()) for row in rows):
            raise ValueError("Reviewed proposal contains an unapproved field")
    current = _latest(db)
    aliases = {}
    for expected in config["datasets"]:
        source = next(s for s in config["sources"] if s["id"] == expected["source_id"])
        matches = _rows(db, """SELECT d.id FROM core.dataset d JOIN raw.source s ON s.id=d.source_id
            WHERE s.source_key=%s AND d.publisher_code=%s AND d.release_lineage=%s""",
            (source["source_key"], expected["publisher_code"], expected["release_lineage"]))
        if len(matches) != 1:
            raise ValueError("Reviewed dataset identity is unresolved or ambiguous")
        aliases[expected["id"]] = matches[0]["id"]

    def identity(table, row):
        if table == "term":
            return (row["term"].strip().lower(), row["language"], row["target_kind"], row["target_key"])
        if table == "preference_rule":
            return (str(aliases.get(str(row["policy_id"]), row["policy_id"])), row["ordinal"])
        return tuple(row[k] for k in TABLE_KEYS[table])

    refs = {"semantics_id", "metric_id", "policy_id", "binding_id", "dataset_id",
            "numerator_metric_id", "denominator_metric_id", "derived_from_binding_id"}
    appended = 0
    for table in IMPORT_FIELDS:
        existing = {identity(table, r): r for r in current[table]}
        for expected in tables[table]:
            prior = existing.get(identity(table, expected))
            if prior is not None:
                if "id" in expected:
                    aliases[expected["id"]] = prior["id"]
                continue
            if expected.get("status") != "proposed" or expected.get("version") != 1:
                raise ValueError("New reviewed rows must be version-one proposals")
            row = dict(expected, proposed_by=UUID(actor_id))
            if "id" in row:
                aliases[row["id"]] = uuid4()
                row["id"] = aliases[row["id"]]
            for ref in refs & row.keys():
                if row[ref] is not None:
                    if row[ref] not in aliases:
                        raise ValueError("Unresolved reviewed proposal reference: " + ref)
                    row[ref] = aliases[row[ref]]
            columns = list(row)
            db.execute(sql.SQL("INSERT INTO catalog.{} ({}) VALUES ({})").format(
                sql.Identifier(table), sql.SQL(",").join(map(sql.Identifier, columns)),
                sql.SQL(",").join(sql.Placeholder() for _ in columns)),
                [Jsonb(row[k]) if isinstance(row[k], dict) else row[k] for k in columns])
            appended += 1
    return appended


def reference_config():
    return json.loads((ROOT / "config/catalogue/reference.json").read_text())


def _rows(db, query, params=()):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(query, params).fetchall()


def _latest(db):
    tables = {}
    for table, keys in TABLE_KEYS.items():
        columns = sql.SQL(",").join(map(sql.Identifier, keys))
        tables[table] = _rows(
            db,
            sql.SQL(
                "SELECT DISTINCT ON ({keys}) * FROM catalog.{table} ORDER BY {keys},version DESC"
            ).format(keys=columns, table=sql.Identifier(table)),
        )
    policy_ids = [p["id"] for p in tables["preference_policy"]]
    tables["preference_rule"] = _rows(
        db,
        "SELECT * FROM catalog.preference_rule WHERE policy_id=ANY(%s::uuid[]) ORDER BY ordinal",
        (policy_ids,),
    )
    return tables


def _reviewed_graph_errors(db, tables):
    """Approval is for this exact curated graph, not arbitrary database proposals."""
    config = reference_config()
    expected_tables = config["tables"]
    aliases = {}

    def key(table, row):
        if table == "term":
            return (
                row["term"].strip().lower(),
                row["language"],
                row["target_kind"],
                row["target_key"],
            )
        if table == "preference_rule":
            return (
                aliases.get(str(row["policy_id"]), str(row["policy_id"])),
                row["ordinal"],
            )
        return tuple(row[k] for k in TABLE_KEYS[table])

    for table in TABLE_KEYS:
        expected = {key(table, r): r for r in expected_tables[table]}
        for row in tables[table]:
            if key(table, row) in expected:
                aliases[str(row["id"])] = expected[key(table, row)]["id"]
    sources = {s["id"]: s["source_key"] for s in config["sources"]}
    for dataset in _rows(
        db,
        """SELECT d.id,d.publisher_code,d.release_lineage,s.source_key
            FROM core.dataset d JOIN raw.source s ON s.id=d.source_id""",
    ):
        for expected in config["datasets"]:
            if (
                dataset["publisher_code"],
                dataset["release_lineage"],
                dataset["source_key"],
            ) == (
                expected["publisher_code"],
                expected["release_lineage"],
                sources[expected["source_id"]],
            ):
                aliases[str(dataset["id"])] = expected["id"]

    def comparable(value):
        if isinstance(value, UUID):
            return aliases.get(str(value), str(value))
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, list):
            return [comparable(v) for v in value]
        return value

    errors = []
    for table, expected_rows in expected_tables.items():
        expected = {key(table, r): r for r in expected_rows}
        actual = {key(table, r): r for r in tables[table]}
        if set(actual) != set(expected):
            errors.append(
                {
                    "table": table,
                    "problem": "Curated row identities/rules differ from the reviewed reference",
                }
            )
        for identity in set(actual) & set(expected):
            for field, value in expected[identity].items():
                if field in ("id", "version", "status"):
                    continue
                if comparable(actual[identity][field]) != value:
                    errors.append(
                        {
                            "table": table,
                            "problem": "Curated definition changed: " + field,
                        }
                    )
    return errors


def validate_reference(db):
    """Validate every current binding against published native series; never infer data."""
    tables = _latest(db)
    semantics = {s["id"]: s for s in tables["column_semantics"]}
    metrics = {m["id"]: m for m in tables["metric"]}
    configured = {
        b["binding_key"]: b for b in reference_config()["tables"]["metric_binding"]
    }
    errors, checked = [], []
    graph_errors = _reviewed_graph_errors(db, tables)
    for binding in tables["metric_binding"]:
        key = binding["binding_key"]
        problems = []
        expected = configured.get(key)
        if expected is None:
            problems.append("Binding is outside the reviewed checkpoint catalogue")
        else:
            for field in (
                "native_filter",
                "dimension_map",
                "frequency",
                "comparability_class",
                "population_note",
                "definition_note",
                "default_codes",
            ):
                if binding[field] != expected[field]:
                    problems.append("Curated definition changed: " + field)
        sem = semantics.get(binding["semantics_id"])
        metric = metrics.get(binding["metric_id"])
        if (
            not sem
            or not metric
            or (metric and metric["semantics_id"] != binding["semantics_id"])
        ):
            problems.append("Metric/semantics version is unresolved")
        metadata = _rows(
            db,
            """SELECT s.*,d.publisher_code,src.source_key FROM stats.series s
            JOIN core.dataset d ON d.id=s.dataset_id JOIN raw.source src ON src.id=d.source_id
            WHERE s.dataset_id=%s AND s.dimensions @> %s AND s.frequency=%s
            AND EXISTS(SELECT 1 FROM stats.edition_observation o
                JOIN core.reading r ON r.id=o.reading_id
                WHERE o.series_id=s.id AND r.status='published' AND r.role='primary')""",
            (
                binding["dataset_id"],
                Jsonb(binding["native_filter"]),
                binding["frequency"],
            ),
        )
        if not metadata:
            problems.append("No published native series resolves the filter/frequency")
        for series in metadata:
            if sem:
                native_unit = binding["native_filter"].get("unit")
                native_scale = {
                    "MIO_PKM": Decimal(1000000),
                    "THS_PAS": Decimal(1000),
                    "MIO_PAS": Decimal(1000000),
                    "THS_T": Decimal(1000),
                    "MIO_TKM": Decimal(1000000),
                    "KM": Decimal(1000),
                }.get(native_unit)
                target_dimension, target_units = {
                    "MIO_PKM": ("passenger_distance", ("MIO_PKM",)),
                    "THS_PAS": ("passenger_count", ("THS_PAS", "MIO_PAS")),
                    "MIO_PAS": ("passenger_count", ("THS_PAS", "MIO_PAS")),
                    "THS_T": ("mass", ("THS_T",)),
                    "MIO_TKM": ("mass_distance", ("MIO_TKM",)),
                    "KM": ("length", ("KM",)),
                }.get(native_unit, (None, ()))
                if (
                    series["unit_code"] != native_unit
                    or series["unit_multiplier"] != native_scale
                    or binding["conversion_offset"] != 0
                    or series["unit_multiplier"]
                    != sem["scale_to_base"] * binding["conversion_scale"]
                    or sem["unit_dimension"] != target_dimension
                    or sem["unit_code"]
                    not in target_units
                ):
                    problems.append(
                        "Source unit/scale does not match the reviewed conversion"
                    )
            if series["population_note"] != binding["population_note"]:
                problems.append("Source population note differs from the binding")
            if not all(
                v == "TIME_PERIOD" or v in series["dimensions"]
                for v in binding["dimension_map"].values()
            ):
                problems.append("Dimension map does not resolve native dimensions")
        if problems:
            errors.append({"binding_id": key, "problems": sorted(set(problems))})
        else:
            checked.append(key)
    absent = set(configured) - {b["binding_key"] for b in tables["metric_binding"]}
    errors.extend(
        {"binding_id": k, "problems": ["Missing curated binding"]}
        for k in sorted(absent)
    )
    errors.extend(
        {"binding_id": None, "problems": [e["table"] + ": " + e["problem"]]}
        for e in graph_errors
    )
    return {
        "ok": not errors,
        "validated_bindings": len(checked),
        "bindings": sorted(checked),
        "accepted_bindings": sum(
            b["status"] == "accepted" for b in tables["metric_binding"]
        ),
        "errors": errors,
    }


def import_reference(db, *, actor_id, workspace_id, request_id, reason):
    """Import the shipped, reviewed proposal as data; validate without acceptance."""
    return _apply_reference(db, actor_id=actor_id, workspace_id=workspace_id,
                            request_id=request_id, reason=reason, accept=False)


def accept_reference(db, *, actor_id, workspace_id, request_id, reason):
    return _apply_reference(db, actor_id=actor_id, workspace_id=workspace_id,
                            request_id=request_id, reason=reason, accept=True)


def _apply_reference(db, *, actor_id, workspace_id, request_id, reason, accept):
    """Owner-only administrative command; caller owns commit/rollback.

    A migrator connection is required. Acceptance is a new graph of versions,
    bound to one audit request; retries cannot append twice or change the payload.
    """
    actor_id, workspace_id, request_id = (
        str(UUID(v)) for v in (actor_id, workspace_id, request_id)
    )
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
        raise ValueError("A nonempty bounded acceptance reason is required")
    digest = hashlib.sha256(
        json.dumps(reference_config(), sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    params = {"actor_id": actor_id, "reference_digest": digest, "reason": reason}
    action = "catalogue.accept" if accept else "catalogue.import"
    with db.transaction(), db.cursor(row_factory=tuple_row) as cur:
        prior_role = cur.execute("SELECT current_role").fetchone()[0]
        cur.execute("SET LOCAL ROLE data_owner")
        try:
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('catalogue.accept',0))"
            )
            user = cur.execute(
                "SELECT 1 FROM app.user_account WHERE id=%s AND platform_role='admin' AND status='active'",
                (actor_id,),
            ).fetchone()
            if not user:
                raise ValueError("Acceptance requires an active project admin")
            old = cur.execute(
                "SELECT action,params,result FROM ops.admin_action WHERE workspace_id=%s AND request_id=%s",
                (workspace_id, request_id),
            ).fetchone()
            if old:
                if old[0] != action or old[1] != params:
                    raise ValueError("Acceptance request payload mismatch")
                return old[2]
            imported = _import_reviewed_rows(db, actor_id)
            validation = validate_reference(db)
            if not validation["ok"]:
                raise ValueError(
                    "Catalogue validation failed: " + json.dumps(validation["errors"])
                )
            tables = _latest(db)
            if any(r["status"] == "retired" for rows in tables.values() for r in rows):
                raise ValueError(
                    "Retired references require a separately reviewed proposal"
                )
            # Clone the graph together: old references remain immutable and new
            # policies cannot accidentally point at the superseded binding IDs.
            ids = {}
            accepted_at = cur.execute("SELECT clock_timestamp()").fetchone()[0]
            order = [
                "column_semantics",
                "metric",
                "metric_binding",
                "preference_policy",
                "preference_rule",
                "term",
            ]
            changed = accept and any(
                r["status"] != "accepted" for rows in tables.values() for r in rows
            )
            if changed:
                for table in order:
                    for old_row in tables[table]:
                        row = {
                            k: v
                            for k, v in old_row.items()
                            if k not in ("recorded_at", "term_norm", "lex", "embedding")
                        }
                        if "id" in row:
                            ids[row["id"]] = uuid4()
                            row["id"] = ids[row["id"]]
                        row.update(
                            version=row["version"] + 1,
                            status="accepted",
                            proposed_by=UUID(actor_id),
                            recorded_at=accepted_at,
                        )
                        for ref in (
                            "semantics_id",
                            "metric_id",
                            "policy_id",
                            "binding_id",
                            "numerator_metric_id",
                            "denominator_metric_id",
                            "derived_from_binding_id",
                        ):
                            if row.get(ref) in ids:
                                row[ref] = ids[row[ref]]
                        cols = list(row)
                        values = [
                            Jsonb(row[k]) if isinstance(row[k], dict) else row[k]
                            for k in cols
                        ]
                        cur.execute(
                            sql.SQL("INSERT INTO catalog.{} ({}) VALUES ({})").format(
                                sql.Identifier(table),
                                sql.SQL(",").join(map(sql.Identifier, cols)),
                                sql.SQL(",").join(sql.Placeholder() for _ in cols),
                            ),
                            values,
                        )
            result = {
                "accepted_bindings": len(tables["metric_binding"]),
                "reference_digest": digest,
                "appended": changed,
                "binding_ids": [
                    str(ids.get(b["id"], b["id"])) for b in tables["metric_binding"]
                ],
            }
            if not accept:
                result = {"imported_rows": imported, "reference_digest": digest,
                          "validated_bindings": validation["validated_bindings"]}
            cur.execute(
                """INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,reason,result)
                VALUES (%s,%s,%s,'catalogue',%s,%s,%s,%s,%s)""",
                (
                    workspace_id,
                    actor_id,
                    action,
                    digest,
                    request_id,
                    Jsonb(params),
                    reason,
                    Jsonb(result),
                ),
            )
            return result
        finally:
            # SQL errors roll back the savepoint (including SET LOCAL ROLE).
            # Do not mask the original error with a second command in an aborted transaction.
            from psycopg.pq import TransactionStatus

            if db.info.transaction_status != TransactionStatus.INERROR:
                cur.execute(
                    sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(prior_role))
                )
