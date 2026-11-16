"""Freeze accepted catalogue identities and exact values in one short snapshot."""
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from railway_engine.calculations import CalculationError
from railway_engine.catalogue import Catalogue
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete

MAX_ROWS = 50000


def json_value(value):
    if isinstance(value, dict):
        return {k: json_value(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(v) for v in value]
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return value


def guard(db, context, expires_at):
    if expires_at is None:
        raise CalculationError("INVALID_ARGUMENT", "Trusted turn expiry is required.")
    remaining = (datetime.fromisoformat(expires_at.replace("Z", "+00:00")) - datetime.now(UTC)).total_seconds()
    # Never turn a zero timeout into PostgreSQL's unlimited timeout.
    ms = max(1, min(3000, int(remaining * 1000)))
    db.execute("SELECT set_config('statement_timeout',%s,true),set_config('lock_timeout',%s,true),set_config('rail.turn_expires_at',%s,true)",
               (str(ms), str(ms), expires_at))
    db.execute("SELECT conv.guard_run(%s,%s)", (Jsonb(context), expires_at))


def freeze(db, context, *, expires_at, cancel=None, widget_ref=None):
    """Caller supplies a connection with no open transaction; commits before G."""
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        guard(db, context, expires_at)
        catalogue = Catalogue.from_connection(db, source_asof=context["source_asof"], system_asof=context["system_asof"])
        series = [s["id"] for s in catalogue.snapshot["series"]]
        with db.cursor(row_factory=dict_row) as cur:
            rows = cur.execute("""SELECT * FROM agent_v.observations_at(%s,%s)
                WHERE series_id=ANY(%s::uuid[]) ORDER BY series_id,period_key LIMIT 50001""",
                (context["source_asof"], context["system_asof"], series)).fetchall()
        if len(rows) > MAX_ROWS:
            raise CalculationError("ROW_LIMIT_EXCEEDED", "Frozen statistics exceed the bounded manifest.")
        captures = db.execute("SELECT agent_v.record_captures(%s::uuid[])",
                              ([r["record_id"] for r in rows],)).fetchone()[0]
        if {c["record_id"] for c in captures} != {str(r["record_id"]) for r in rows}:
            raise CalculationError("INVALID_ARGUMENT", "Statistics lack complete capture provenance.")
        manifest = json_value(dict(version=1, source_asof=context["source_asof"], system_asof=context["system_asof"],
            catalogue=catalogue.snapshot, readings=sorted({str(r["reading_id"]) for r in rows}), captures=captures))
        if widget_ref is not None:
            from railway_engine.widgets.versions import WidgetVersions
            from railway_engine.tools.workspace.service import WorkspaceTools
            pinned = WorkspaceTools(WidgetVersions(db)).read(context,widget_ref['widget_id'],widget_ref['version'])
            if not pinned['ok'] or pinned['presentation']['render_hash'] != widget_ref['render_hash']:
                raise CalculationError('STALE_VERSION','The selected widget is unavailable or changed.')
            manifest['widget_ref'] = widget_ref
            manifest['widget_sources'] = pinned['spec']['sources']
        payload = dict(kind="stats_query", normalised_args={"private_manifest_version": 1},
            source_time_basis="captured", engine_version="live-manifest/1", status="success",
            output=json_value(rows), row_count=len(rows), columns=[], coverage={}, warnings=[], catalog_refs=[],
            render_tables={"manifest": manifest})
        handle=ServingStore(db).save_result(context, payload, [dict(output_row_key=str(r["record_id"]),
            output_column="*", input_record_id=str(r["record_id"]), role="value", step_id=None, decision_id=None)
            for r in rows])["handle"]
        if cancel is not None and cancel.is_set():
            raise TimeoutError('Snapshot cancelled')
        return handle


def load(db, context, handle):
    result = read_complete(ServingStore(db), context, handle)
    manifest = result["render_tables"].get("manifest")
    allowed = result['agent_run_id'] == context['agent_run_id']
    if not allowed:
        allowed = db.execute('SELECT conv.edit_manifest_allowed(%s,%s)',(Jsonb(context),handle)).fetchone()[0]
    if not manifest or manifest["version"] != 1 or not allowed:
        raise CalculationError("INVALID_ARGUMENT", "This handle is not the current task manifest.")
    return manifest | {"observations": result["data"]}
