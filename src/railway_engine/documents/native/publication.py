"""Native rows use T's existing transaction API, with replay before publication.

This adapter is deliberately not registered for capture routing until database,
job retry/rollback and native numeric-normalization acceptance are complete.
"""

from copy import deepcopy
from dataclasses import replace
from io import BytesIO

from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import DocumentPublisher, canonical_json, stable_id
from railway_engine.documents.parse.safety import instruction_like

from .admission import MAX_BYTES, NativeInputError
from .preparation import PIPELINE, _region
from .sources import VERSION, digest, replay_many


def native_input_manifest(body, prepared):
    """Pin regenerable citation sidecars in the reading's retained dependency graph."""
    from railway_engine.documents.publication.lineage import input_entry, require_inputs
    from railway_engine.storage.manifests import validate_manifest

    require_inputs(body, [(prepared.model["document_key"], "data")])
    enriched = deepcopy(body)
    for sha, version in [
        (digest(prepared.projection), "native-projection/1"),
        (digest(canonical_json(prepared.source_map)), VERSION),
    ]:
        entry = input_entry(sha, "attachment", version)
        if entry not in enriched["inputs"]:
            enriched["inputs"].append(entry)
    return validate_manifest("input_manifest", enriched)


def publication_rows(prepared, data, context, result, *, source_map_sha, doc_type,
                     policy, existing_document, lookup_evidence, normalized_tables=None):
    model, mapping = prepared.model, prepared.source_map
    validate("doc-model", model)
    validate("doc-model", result, "ParseResult")
    sha, source = model["document_key"], model["source"]
    reading = result["parse_run_id"]
    if (sha != digest(data) or mapping["artifact_sha256"] != sha
            or source["artifact_sha256"] != sha or mapping["projection_sha256"] != digest(prepared.projection)
            or model["pages"] or model["parse"]["pipeline_version"] != PIPELINE
            or model["parse"]["parse_run_id"] != reading
            or mapping.get("reading_id", reading) != reading):
        raise NativeInputError("native_prepared_binding_mismatch")
    blocks = model["blocks"]
    if normalized_tables is not None:
        validate("internal-ports", normalized_tables, "NormalizedTables")
        if model["tables"] != normalized_tables["tables"]:
            raise NativeInputError("native_normalization_mismatch")
    if set(mapping["blocks"]) != {b["block_id"] for b in blocks}:
        raise NativeInputError("native_block_set_mismatch")
    locations = [mapping["blocks"][b["block_id"]] for b in blocks]
    cells = [(f"{table['table_id']}:{cell['r']}:{cell['c']}", cell)
             for table in model["tables"] for cell in table["cells"]]
    if set(mapping["cells"]) != {key for key, cell in cells}:
        raise NativeInputError("native_cell_content_mismatch")
    cell_locations = [mapping["cells"][key] for key, cell in cells]
    quotes = replay_many(data, locations + cell_locations)
    for (key, cell), quote in zip(cells, quotes[len(blocks):]):
        location = mapping["cells"][key]
        position = location.get("cell") or location
        tid = location.get("table_id")
        if (cell["text_raw"] != quote or cell["source"] != "native"
                or (normalized_tables is None and cell["strength"] != "native_verified")
                or key != f"{tid}:{position.get('r')}:{position.get('c')}"
                or cell["rowspan"] != location.get("rowspan", 1)
                or cell["colspan"] != location.get("colspan", 1)
                or cell["is_header"] != location["is_header"]):
            raise NativeInputError("native_cell_content_mismatch")
    projection_paths = {canonical_json(e["original"]):e["projection_path"] for e in mapping["entries"]}
    offset = 0
    for ordinal, (block, location, quote) in enumerate(zip(blocks, locations, quotes)):
        flags = ["instruction_like"] if instruction_like(quote) else []
        projection_path = projection_paths.get(canonical_json(location))
        if (projection_path is None or block["text"] != quote or block["text_raw"] != quote
                or block["strength"] != "native_verified" or block["flags"] != flags
                or block["order"] != ordinal
                or block["char_span"] != dict(start=offset, end=offset + len(quote))
                or block["regions"] != [_region(location, projection_path)]):
            raise NativeInputError("native_block_content_mismatch")
        offset += len(quote) + 1
    # Raw text and typed caches are retained, but this adapter cannot certify
    # numbers until Q's native grounding and ED's eligibility gate are wired.
    if normalized_tables is None and any(c["value_num"] is not None or c["missing_reason"] is not None
           for table in model["tables"] for c in table["cells"]):
        raise NativeInputError("native_numeric_normalizer_required")
    if existing_document and any(existing_document[k] != source[k]
                                 for k in ("retention", "display", "rights_case")):
        raise NativeInputError("native_document_policy_mismatch")
    document = str(existing_document["id"]) if existing_document else stable_id("document", context["edition_id"], sha)
    rows = dict(documents=[], parse_runs=[], pages=[], passages=[], evidence=[], tables=[], table_cells=[],
                counters=dict(parse_result=result))
    if not existing_document:
        rows["documents"].append(dict(
            id=document, edition_id=context["edition_id"], artifact_sha=sha, doc_type=doc_type,
            title=next((b["text"] for b in blocks if b["kind"] == "heading"), None),
            languages=[l["lang"] for l in model["languages"]],
            **{k:source[k] for k in ("retention", "display", "rights_case")},
        ))
    rows["parse_runs"].append(dict(
        pipeline_version=PIPELINE, policy=policy,
        reader_plan=dict(native=dict(source_map_sha=source_map_sha,
                                    projection_sha=mapping["projection_sha256"], backend=mapping["backend"])),
        status=result["status"], page_status_summary=dict(pages=[]), counts=result["counts"],
        instruction_like_text=result["instruction_like_text"] > 0,
        seconds=str(result["cost"]["seconds"]), parse_output_sha=result["doc_model_sha256"],
    ))
    evidence_cache = {}
    numeric_cells = {digest(canonical_json(mapping["cells"][key]["selector"])):mapping["cells"][key]
                     for key, cell in cells if (cell["value_num"] is not None or cell["missing_reason"] is not None)
                     and mapping["cells"][key]["selector"] is not None}
    def evidence(location, quote):
        selector = location["selector"]
        if selector is None:
            raise NativeInputError("native_numeric_selector_required")
        validate("locator", selector)
        key = digest(canonical_json(selector))
        eid = evidence_cache.get(key)
        if eid is None:
            previous = lookup_evidence(key)
            if previous and (any(previous[k] != source[k] for k in ("retention", "display"))
                             or previous["strength"] != "native_verified"
                             or previous["quote_exact"] != quote):
                raise NativeInputError("native_evidence_policy_mismatch")
            eid = str(previous["id"]) if previous else stable_id("evidence", sha, key)
            if previous is None:
                rows["evidence"].append(dict(
                    id=eid, artifact_sha=sha, selector_type=selector["selector_type"], selector=selector,
                    selector_digest=key, quote_exact=quote, strength="native_verified",
                    original_locator=dict(native=location, source_map_sha=source_map_sha,
                                          projection_sha=mapping["projection_sha256"],
                                          **({"native_cell":numeric_cells[key]} if key in numeric_cells else {})),
                    created_by_run_id=model["parse"]["job_id"],
                    **{k:source[k] for k in ("retention", "display")},
                ))
            evidence_cache[key] = eid
        return eid
    for block, location in zip(blocks, locations):
        eid = evidence(location, block["text"])
        rows["passages"].append(dict(
            id=stable_id(reading, block["block_id"]), document_id=document, ordinal=block["order"],
            kind=block["kind"], text=block["text"], page_no=None, bbox=None, bbox_norm=None,
            heading_path=block["heading_path"], char_start=block["char_span"]["start"],
            char_end=block["char_span"]["end"], language=block["lang"], strength=block["strength"],
            ocr_conf=None, flags=block["flags"], evidence_id=eid,
            **{k:source[k] for k in ("retention", "display")},
        ))
    for table in model["tables"]:
        table_id = stable_id(reading, "table", table["table_id"])
        rows["tables"].append(dict(
            id=table_id, table_key=table["table_id"],
            document_id=document, passage_id=stable_id(reading, table["block_id"]),
            pages=[], title=table["title"], unit_source=table["unit_source"], checks=dict(items=table["checks"]),
        ))
        for cell in table["cells"]:
            if cell["value_num"] is None and cell["missing_reason"] is None:
                continue
            location = mapping["cells"][f"{table['table_id']}:{cell['r']}:{cell['c']}"]
            eid = evidence(location, cell["text_raw"])
            rows["table_cells"].append(dict(
                table_id=table_id, r=cell["r"], c=cell["c"], text_raw=cell["text_raw"],
                symbol_raw=cell["symbol_raw"], value_num=cell["value_num"], value_status=cell["publisher_status"],
                missing_reason=cell["missing_reason"], missing_detail=None, unit=cell["unit"],
                row_header=cell["row_path"], col_header=cell["col_path"], bbox=None, bbox_norm=None,
                page_no=None, strength=cell["strength"], flags=cell["flags"], evidence_id=eid,
            ))
    return rows


class NativePublisher(DocumentPublisher):
    """Reuse E's cache, writer transaction, reading identity and terminal result."""

    def __init__(self, connection, storage, prepared, *, table_options=None, **kwargs):
        super().__init__(connection, storage, **kwargs)
        self.prepared = prepared
        self.table_options = deepcopy(table_options)

    def _validate_publication(self, request):
        validate("native-publication", request)

    def _capture_policy(self, model, context):
        source = model["source"]
        capture = self._read(
            "SELECT r.retention,r.display,r.rights_case,f.requested_uri FROM core.edition e "
            "JOIN raw.fetch f ON f.id=e.first_fetch_id JOIN acq.rights_check r ON r.id=f.rights_check_id "
            "WHERE e.id=%s",
            (context["edition_id"],),
        )
        if (not capture or capture["requested_uri"] != source["source_url"]
                or any(capture[k] != source[k] for k in ("retention", "display", "rights_case"))):
            raise NativeInputError("native_capture_policy_mismatch")

    def publish_document(self, draft, images, normalized_tables, reading_context, *, input_manifest, family_update):
        # Policy refusal precedes even the base publisher's cached-result branch.
        self._capture_policy(draft, reading_context)
        enriched = native_input_manifest(input_manifest, self.prepared)
        self._store_sidecars(reading_context)
        return super().publish_document(draft, images, normalized_tables, reading_context,
                                        input_manifest=enriched, family_update=family_update)

    def _store_sidecars(self, context):
        if self.storage.db is not self.connection:
            raise NativeInputError("native_storage_connection_mismatch")
        owner = self._read(
            "SELECT f.source_id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE e.id=%s",
            (context["edition_id"],),
        )
        mapping = self.prepared.source_map
        for raw, media, expected in [
            (self.prepared.projection, "application/xhtml+xml", mapping["projection_sha256"]),
            (canonical_json(mapping), "application/json", digest(canonical_json(mapping))),
        ]:
            artifact = self.storage.put(BytesIO(raw), dict(
                source_id=str(owner["source_id"]), artifact_class="parse_output", durability="regenerable",
                retention_class="regenerable", source_artifact_sha=self.prepared.model["document_key"],
                run_id=self.prepared.model["parse"]["job_id"], media_type=media,
            ))
            if artifact["sha256"] != expected:
                raise NativeInputError("native_sidecar_hash_mismatch")

    def _rows(self, model, images, context, result, selectors, draft_id):
        with self.storage.open(model["document_key"], dict(purpose="parse", actor_context=context["context"])) as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise NativeInputError("native_input_size_limit")
        mapping = deepcopy(self.prepared.source_map)
        prepared = replace(self.prepared, model=model, source_map=mapping)
        source_map_bytes = canonical_json(mapping)
        source_map_sha = digest(source_map_bytes)
        existing = self._read(
            "SELECT id,retention,display,rights_case FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
            (context["edition_id"], model["document_key"]),
        )
        rows = publication_rows(
            prepared, data, context, result, source_map_sha=source_map_sha,
            doc_type=self.doc_type, policy=self.policy, existing_document=existing,
            lookup_evidence=lambda key:self._read(
                "SELECT id,retention,display,strength,quote_exact FROM raw.evidence WHERE artifact_sha=%s AND selector_digest=%s",
                (model["document_key"], key),
            ),
            normalized_tables=self._normalized(data),
        )
        return rows

    def _normalized(self, data):
        if self.table_options is None:
            return None
        from .tables import normalize_native
        return normalize_native(self.prepared, data, self.table_options)
