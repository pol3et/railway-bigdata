"""Resolve quotations from immutable, task-authorized Unicode text windows."""
from railway_engine.calculations import CalculationError
from railway_engine.db.serving import ServingStore
from railway_engine.documents.search.service import SearchService
from railway_engine.widgets.versions.storage import read_complete

from .snapshot import load


def _available(window):
    if (window["display"] == "link_only" or window["retention"] == "metadata_only"
            or window["strength"] == "generated"):
        raise CalculationError("UNSUPPORTED_FEATURE", "This passage cannot supply quotation text.")


def read_frozen_passage(db, context, manifest_handle, passage_id, offset=0, max_chars=1500):
    """Persist the exact window the task read, without activating document routing."""
    with db.transaction():
        manifest = load(db, context, manifest_handle)
        sha = manifest["evidence_manifest_sha"]
        reader = SearchService.for_task(db, context, sha, embedder=None)
        window = reader.read_passage(passage_id, offset, max_chars)
        _available(window)
        payload = dict(kind="passage_window", normalised_args=dict(passage_id=passage_id,
            offset=offset, max_chars=max_chars), source_time_basis="captured", engine_version="frozen-passage/2",
            evidence_manifest_sha=sha, status="success", output=[window], row_count=1,
            columns=[], coverage={}, warnings=[], catalog_refs=[],
            render_tables={"manifest_handle": manifest_handle, "evidence_manifest_sha": sha,
                           "task_id": context["task_id"]})
        # Passages are representation IDs, not core.record IDs. Their evidence
        # membership is pinned by the manifest, not a fabricated record edge.
        saved = ServingStore(db).save_result(context, payload, [])
        return {"handle": saved["handle"], "window": window}


def resolve_quote(db, context, manifest_handle, passage_id, start, end, *, read_handles):
    """Half-open offsets count Python Unicode code points; never normalize text."""
    if (type(start) is not int or type(end) is not int or start < 0
            or end <= start or end - start > 1500):
        raise CalculationError("INVALID_ARGUMENT", "Quote span must contain 1..1500 Unicode code points.")
    if not isinstance(read_handles, (list, tuple)) or not 1 <= len(read_handles) <= 256:
        raise CalculationError("INVALID_ARGUMENT", "A task-owned passage read is required.")
    with db.transaction():
        manifest = load(db, context, manifest_handle)
        sha = manifest["evidence_manifest_sha"]
        for handle in read_handles:
            stored = read_complete(ServingStore(db), context, handle)
            if (stored["kind"] != "passage_window" or stored.get("evidence_manifest_sha") != sha
                    or stored.get("agent_run_id") != context["agent_run_id"]
                    or stored.get("task_id", stored["render_tables"].get("task_id")) != context["task_id"]
                    or stored["render_tables"].get("manifest_handle") != manifest_handle):
                continue
            for window in stored["data"]:
                if (window["passage_id"] != passage_id or not window["start"] <= start < end <= window["end"]):
                    continue
                _available(window)
                # Re-resolve only the pinned representation, checking the retained
                # read against server text as well as its task ownership.
                current = SearchService.for_task(db, context, sha, embedder=None).read_passage(
                    passage_id, window["start"], max(128, window["end"] - window["start"]))
                _available(current)
                if any(current[k] != window[k] for k in ("text", "start", "end", "evidence_id")):
                    raise CalculationError("INVALID_ARGUMENT", "The retained passage window differs from frozen text.")
                return dict(text=window["text"][start-window["start"]:end-window["start"]],
                    passage_id=passage_id, start=start, end=end, offset_unit="unicode_code_point",
                    evidence_ids=[window["evidence_id"]])
    raise CalculationError("INVALID_ARGUMENT", "No task-owned read window covers the quotation.")
