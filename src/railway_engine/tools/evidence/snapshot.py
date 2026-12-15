"""Freeze accepted catalogue identities and exact values in one short snapshot."""
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
import json
from uuid import UUID

from psycopg.pq import TransactionStatus
from psycopg.errors import InsufficientPrivilege
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from railway_engine.calculations import CalculationError
from .capture_refs import pack, unpack
from railway_engine.catalogue import Catalogue
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete

MAX_ROWS = 50000
MAX_IDENTITIES = 100000
# Whole-document admission revalidates all admitted identities at publication.
# A smaller initial search window avoids hitting the bounded SQL deadline in
# large unnamed collections. The hard limit remains unchanged, and an
# explicitly named or top-ranked larger report can still be searched whole.
INTERACTIVE_DOCUMENT_IDENTITIES = 30000
MAX_METADATA_BYTES = 8 * 1024 * 1024


def merge_identities(target, fragment):
    """Union TC candidate fragments without changing ordered source text/values."""
    for key, values in fragment.items():
        if isinstance(values, dict):
            merge_identities(target.setdefault(key, {}), values)
        elif isinstance(values, list):
            unique = {json.dumps(v, sort_keys=True): v for v in target.get(key, []) + values}
            target[key] = [unique[k] for k in sorted(unique)]
        else:
            raise CalculationError("INVALID_ARGUMENT", "Invalid manifest identity fragment.")


def identity_count(value):
    if isinstance(value, list):
        return len(value) + sum(identity_count(v) for v in value)
    if isinstance(value, dict):
        return sum(identity_count(v) for v in value.values())
    return 0


def selected_widget(db, context, widget_ref, body):
    if widget_ref is None:
        return
    if (not isinstance(widget_ref, dict) or set(widget_ref) != {"widget_id", "version", "render_hash"}
            or type(widget_ref["version"]) is not int or widget_ref["version"] < 1):
        raise CalculationError("INVALID_ARGUMENT", "Invalid selected widget identity.")
    store = ServingStore(db)
    widget = store.read_widget(context, widget_ref["widget_id"], widget_ref["version"])
    from railway_engine.tools.workspace.rendering import materialize
    from railway_engine.widgets.versions import WidgetVersions
    versions = WidgetVersions(db)
    rendered = materialize(versions, versions.read(context, widget_ref["widget_id"], widget_ref["version"]), context)
    if rendered["presentation"]["render_hash"] != widget_ref["render_hash"]:
        raise CalculationError("STALE_VERSION", "Selected widget render identity differs.")
    handles = [widget["spec"]["provenance"]["lineage_root"]]
    handles.extend(s["handle"] for s in widget["spec"]["sources"])
    for handle in list(dict.fromkeys(handles)):
        result=read_complete(store,context,handle)
        extra=result['render_tables']
        if result['kind']=='analysis' and extra.get('pipeline_sha256'):
            for native_handle in extra.get('native_handles',[]):
                native=read_complete(store,context,native_handle)
                metadata=native['render_tables']
                if (native['kind']!='stats_query' or metadata.get('pipeline_sha256')!=extra['pipeline_sha256']
                        or metadata.get('manifest_handle')!=extra.get('manifest_handle')
                        or native.get('evidence_manifest_sha')!=result.get('evidence_manifest_sha')):
                    raise CalculationError('SCOPE_MISMATCH','Selected analysis has an invalid native source link.')
                handles.append(native_handle)
    for handle in dict.fromkeys(handles):
        result = read_complete(store, context, handle)
        sha = result.get("evidence_manifest_sha")
        manifest_handle = result["render_tables"].get("manifest_handle")
        if not sha or not manifest_handle:
            raise CalculationError("UNSUPPORTED_FEATURE", "Legacy results have no evidence manifest to select.")
        previous = read_complete(store, context, manifest_handle)
        if previous.get("evidence_manifest_sha") != sha or previous["render_tables"].get("manifest", {}).get("version") != 2:
            raise CalculationError("SCOPE_MISMATCH", "Selected result manifest is unavailable.")
        old = previous["render_tables"]["manifest"]
        merge_identities(body, {k: old[k] for k in ("catalogue", "readings", "captures", "decisions", "representations")})
        selection = dict(result_id=result["id"], manifest_sha=sha, widget_ref=None)
        if handle == handles[0]:
            selection["widget_ref"] = widget_ref
        merge_identities(body, {"selected_results": [selection, *old["selected_results"]]})
    return dict(widget_ref=widget_ref, widget_sources=widget["spec"]["sources"])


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


def guard_settings(db, expires_at):
    if expires_at is None:
        raise CalculationError("INVALID_ARGUMENT", "Trusted turn expiry is required.")
    remaining = (datetime.fromisoformat(expires_at.replace("Z", "+00:00")) - datetime.now(UTC)).total_seconds()
    # Never turn a zero timeout into PostgreSQL's unlimited timeout.
    ms = max(1, min(3000, int(remaining * 1000)))
    db.execute("SELECT set_config('statement_timeout',%s,true),set_config('lock_timeout',%s,true),set_config('rail.turn_expires_at',%s,true)",
               (str(ms), str(ms), expires_at))


def guard(db, context, expires_at):
    guard_settings(db, expires_at)
    db.execute("SELECT conv.guard_run(%s,%s)", (Jsonb(context), expires_at))


def _persist(db, context, manifest, rows, extra, expires_at, cancel):
    """Shared atomic admission for a new task and its claimed continuation."""
    if 'snapshot_data' in extra:
        catalogue, captures = unpack(extra['snapshot_data'])
        if catalogue and 'lookup_data' not in catalogue:
            from railway_engine.catalogue.lookup import load_lookup_data
            catalogue['lookup_data'] = load_lookup_data()
            extra['snapshot_data'] = pack([catalogue, captures], compress=True)
    if len(rows) > MAX_ROWS or identity_count(manifest) > MAX_IDENTITIES:
        raise CalculationError("ROW_LIMIT_EXCEEDED", "Frozen evidence exceeds its row/identity bound.")
    if len(json.dumps(extra, ensure_ascii=False).encode("utf-8")) > MAX_METADATA_BYTES:
        raise CalculationError("ROW_LIMIT_EXCEEDED", "Frozen evidence exceeds the metadata bound.")
    sha = db.execute("SELECT serve.register_manifest(%s,%s)",
                     (Jsonb(context), Jsonb(manifest))).fetchone()[0]
    extra["evidence_manifest_sha"] = sha
    payload = dict(kind="stats_query", normalised_args={"private_manifest_version": 2},
        source_time_basis="captured", engine_version="live-manifest/2", status="success", evidence_manifest_sha=sha,
        output=json_value(rows), row_count=len(rows), columns=[], coverage={}, warnings=[], catalog_refs=[],
        render_tables=extra)
    handle=ServingStore(db).save_result(context, payload, [dict(output_row_key=str(r["record_id"]),
        output_column="*", input_record_id=str(r["record_id"]), role="value", step_id=None, decision_id=None)
        for r in rows])["handle"]
    if cancel is not None and cancel.is_set():
        raise TimeoutError('Snapshot cancelled')
    guard(db, context, expires_at)
    return handle


def select_documents(ranked, *, identity_budget, metadata_budget):
    """Reserve named reports first, then admit ranked whole documents."""
    selected = []
    excluded = []
    for item in [r for r in ranked if r['named']] + [r for r in ranked if not r['named']]:
        if item['identity_bound'] > identity_budget or item['metadata_bound'] > metadata_budget:
            if item['named']:
                raise CalculationError('ROW_LIMIT_EXCEEDED', 'The named document exceeds the snapshot bound.')
            excluded.append(dict(document_id=item['document_id'], reason='snapshot_bound'))
            continue
        selected.append(item['document_id'])
        identity_budget -= item['identity_bound']
        metadata_budget -= item['metadata_bound']
    return selected, dict(considered=ranked, selected=selected, excluded=excluded,
        searched_documents=len(selected), total_documents=len(ranked))


def document_admission_budget(ranked, hard_limit):
    """Bound broad interactive admission without excluding the top whole report.

    Explicitly named reports retain the existing hard budget. A ranked report
    larger than the interactive window can still be admitted if it fits the hard
    cap; this does not increase existing limits. Scope receipts disclose all
    considered and excluded documents.
    """
    if not ranked or any(item['named'] for item in ranked):
        return hard_limit
    top = next((item['identity_bound'] for item in ranked
                if item['identity_bound'] <= hard_limit), 0)
    return min(hard_limit, max(INTERACTIVE_DOCUMENT_IDENTITIES, top))


def freeze_documents(db, context, question, *, expires_at, cancel):
    """Prepare at one read snapshot; admit atomically under fresh run locks."""
    from railway_engine.documents.search.service import literal_query
    with db.transaction():
        guard(db, context, expires_at)
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        guard_settings(db, expires_at)
        manifest = dict(version=2, source_asof=context['source_asof'], system_asof=context['system_asof'],
            catalogue={}, readings=[], captures=[], decisions=[], representations={}, selected_results=[])
        ranked = db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
            (context['source_asof'], context['system_asof'], question, literal_query(question))).fetchone()[0]
        reserve = len(json.dumps(manifest).encode()) + len(json.dumps(ranked).encode()) * 3 + 16384
        selected, selection = select_documents(ranked, identity_budget=document_admission_budget(ranked,MAX_IDENTITIES),
            metadata_budget=MAX_METADATA_BYTES-reserve)
        explicit = [identity for identity in selected if identity in question]
        selection['search_scope'] = explicit if len(explicit) == 1 else selected
        selection['searched_documents'] = len(selection['search_scope'])
        fragment = db.execute('SELECT agent_v.document_snapshot_candidates(%s,%s,%s::uuid[])',
            (context['source_asof'], context['system_asof'], selected)).fetchone()[0]
        merge_identities(manifest, fragment)
        extra = json_value(dict(manifest=manifest, widget_selection={}, snapshot_data=pack([{}, []]),
            document_selection=selection, task_id=context['task_id'], evidence_manifest_sha='0'*64))
    # Preparation holds no run-row lock. Admission rechecks every identity and
    # publication pointer in a new transaction, together with the live run fence.
    # A concurrent family replacement is refused by the existing validators.
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        guard(db, context, expires_at)
        return _persist(db, context, manifest, [], extra, expires_at, cancel)


def freeze(db, context, *, expires_at, cancel=None, widget_ref=None, append_geos=(), question=None, chart_change=None):
    """Caller supplies a connection with no open transaction; commits before G."""
    if db.info.transaction_status != TransactionStatus.IDLE:
        raise CalculationError("INVALID_ARGUMENT", "Snapshot requires an idle connection.")
    if cancel is not None and cancel.is_set():
        raise TimeoutError("Snapshot cancelled")
    if question is not None:
        return freeze_documents(db, context, question, expires_at=expires_at, cancel=cancel)
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        guard(db, context, expires_at)
        if widget_ref is not None:
            from .edit_snapshot import freeze_selected
            return freeze_selected(db, context, widget_ref, expires_at=expires_at, cancel=cancel, append_geos=append_geos, chart_change=chart_change)
        manifest = dict(version=2, source_asof=context["source_asof"], system_asof=context["system_asof"],
                        catalogue={}, readings=[], captures=[], decisions=[], representations={}, selected_results=[])
        for family in ("catalogue", "statistics", "records", "documents", "decisions"):
            fragment = db.execute("SELECT agent_v.manifest_candidates(%s,%s,%s)",
                (family, context["source_asof"], context["system_asof"])).fetchone()[0]
            merge_identities(manifest, fragment)
        widget_selection = selected_widget(db, context, widget_ref, manifest) or {}
        if identity_count(manifest) > MAX_IDENTITIES:
            raise CalculationError("ROW_LIMIT_EXCEEDED", "Frozen evidence exceeds the identity bound.")
        catalogue = Catalogue.from_connection(db, source_asof=context["source_asof"], system_asof=context["system_asof"])
        series = [s["id"] for s in catalogue.snapshot["series"]]
        with db.cursor(row_factory=dict_row) as cur:
            rows = cur.execute("""SELECT * FROM agent_v.observations_at(%s,%s)
                WHERE series_id=ANY(%s::uuid[]) ORDER BY series_id,period_key LIMIT 50001""",
                (context["source_asof"], context["system_asof"], series)).fetchall()
        if len(rows) > MAX_ROWS:
            raise CalculationError("ROW_LIMIT_EXCEEDED", "Frozen statistics exceed the bounded manifest.")
        with db.cursor(row_factory=dict_row) as cur:
            selection = cur.execute("SELECT * FROM agent_v.observation_occurrences(%s,%s)",
                (context["source_asof"], context["system_asof"])).fetchall()
        row_ids = {str(r["record_id"]) for r in rows}
        selection = [json_value(r) for r in selection if str(r["record_id"]) in row_ids]
        captures = db.execute("SELECT agent_v.record_captures(%s::jsonb)", (Jsonb(selection),)).fetchone()[0]
        if {c["record_id"] for c in captures} != {str(r["record_id"]) for r in rows}:
            raise CalculationError("INVALID_ARGUMENT", "Statistics lack complete capture provenance.")
        extra = json_value(dict(manifest=manifest, widget_selection=widget_selection,
            snapshot_data=pack(json_value([catalogue.snapshot, captures]), compress=True),
            task_id=context["task_id"], evidence_manifest_sha="0" * 64))
        return _persist(db, context, manifest, rows, extra, expires_at, cancel)


def resume(db, context, task, *, expires_at, cancel=None):
    """Register a claimed edit's explicitly selected snapshot for this run.

    Read the origin as a selected saved result, never as this run's manifest.
    Reuse all frozen values/identities; do not recollect later enrichments.
    """
    if db.info.transaction_status != TransactionStatus.IDLE:
        raise CalculationError("INVALID_ARGUMENT", "Snapshot requires an idle connection.")
    if cancel is not None and cancel.is_set():
        raise TimeoutError("Snapshot cancelled")
    try:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            guard(db, context, expires_at)
            handle = task["payload"]["manifest_handle"]
            if (task.get("claimed_run_id") != context["agent_run_id"]
                    or any(task.get(k) != context[k] for k in ("workspace_id", "conversation_id", "task_id"))
                    or not db.execute("SELECT conv.edit_manifest_allowed(%s,%s)",
                        (Jsonb(context), handle)).fetchone()[0]):
                raise CalculationError("SCOPE_MISMATCH", "Edit continuation scope refused.")
            original = read_complete(ServingStore(db), context, handle)
            extra = deepcopy(original["render_tables"])
            manifest = extra.get("manifest")
            if (not manifest or manifest.get("version") != 2
                    or original["normalised_args"].get("private_manifest_version") != 2
                    or original["agent_run_id"] != task["origin_run_id"]
                    or extra.get("task_id") != context["task_id"]
                    or not original.get("evidence_manifest_sha")
                    or extra.get("evidence_manifest_sha") != original["evidence_manifest_sha"]):
                raise CalculationError("SCOPE_MISMATCH", "The selected task snapshot is unavailable.")
            merge_identities(manifest, {"selected_results": [dict(result_id=original["id"],
                manifest_sha=original["evidence_manifest_sha"], widget_ref=None)]})
            pinned = {k: task["payload"][k] for k in ("widget_id", "version", "render_hash")}
            extra["widget_selection"] = selected_widget(db, context, pinned, manifest)
            return _persist(db, context, manifest, original["data"], extra, expires_at, cancel)
    except InsufficientPrivilege:
        raise CalculationError("SCOPE_MISMATCH", "Edit continuation scope refused.") from None


def load(db, context, handle):
    try:
        with db.transaction():
            result = read_complete(ServingStore(db), context, handle)
    except InsufficientPrivilege:
        raise CalculationError("SCOPE_MISMATCH", "Task manifest scope refused.") from None
    manifest = result["render_tables"].get("manifest")
    if (not manifest or manifest["version"] != 2
            or any(result.get(k) != context.get(k) for k in
                   ("workspace_id", "conversation_id", "agent_run_id"))
            or result["render_tables"].get("task_id") != context.get("task_id")
            or not result.get("evidence_manifest_sha")
            or result["render_tables"].get("evidence_manifest_sha") != result["evidence_manifest_sha"]):
        raise CalculationError("INVALID_ARGUMENT", "This handle is not the current task manifest.")
    extra = result["render_tables"]
    catalogue, captures = (unpack(extra["snapshot_data"]) if "snapshot_data" in extra
                           else (extra["catalogue_snapshot"], unpack(extra["capture_details"])))
    loaded = manifest | {"observations": result["data"], "evidence_manifest_sha": result["evidence_manifest_sha"],
        "identity_manifest": manifest, "manifest_handle": handle,
        "catalogue": catalogue, "captures": captures,
        "widget_ref": extra.get("widget_selection", {}).get("widget_ref"),
        "widget_sources": extra.get("widget_selection", {}).get("widget_sources", [])}
    if 'document_selection' in extra:
        loaded['document_selection'] = extra['document_selection']
    return loaded


def require_result(manifest, result, context, handle):
    """A conversation handle is not permission to import another task's evidence."""
    sha = result.get("evidence_manifest_sha")
    if (sha == manifest["evidence_manifest_sha"]
            and result.get("task_id", result["render_tables"].get("task_id")) == context.get("task_id")
            and result.get("agent_run_id") == context.get("agent_run_id")):
        return
    if any(item.get("result_id") == result.get("id") and item.get("manifest_sha") == sha
           for item in manifest["selected_results"]):
        return
    raise CalculationError("SCOPE_MISMATCH", "Handle is outside the frozen task and its selected prior results.")
