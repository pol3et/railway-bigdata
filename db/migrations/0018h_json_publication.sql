-- T correction: a complete CINEA reading exceeds the JSONB container limit.
-- Transport the outer envelope as JSON and convert one typed row at a time.
-- One publication transaction, one timestamp, and the same canonical checks.
SET ROLE data_owner;
CREATE FUNCTION core.publish_reading_json(reading_id uuid, rows json) RETURNS core.reading
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE rd core.reading; ed core.edition; owner text; stamp timestamptz; prior uuid;
        item jsonb; body jsonb; group_name text; target regclass; member record; previous_context text; row_keys text[];
BEGIN
    PERFORM core._require_writer();
    IF rows IS NULL OR json_typeof(rows)<>'object' THEN
        RAISE EXCEPTION 'Invalid object or unknown fields' USING ERRCODE='22023';
    END IF;
    SELECT coalesce(array_agg(k),'{}') INTO row_keys FROM json_object_keys(rows) k;
    IF NOT row_keys <@ ARRAY['evidence','series','observations','records','documents','parse_runs','pages','passages',
        'tables','table_cells','reader_cells','chunks','chunk_passages','chunk_embeddings','assertion_evidence','scope_evidence_id','counters'] THEN
        RAISE EXCEPTION 'Invalid object or unknown fields' USING ERRCODE='22023';
    END IF;
    FOR member IN SELECT * FROM json_each(rows) LOOP
        IF member.key NOT IN ('scope_evidence_id','counters') AND json_typeof(member.value)<>'array' THEN
            RAISE EXCEPTION 'Publication row groups must be arrays' USING ERRCODE='22023';
        END IF;
    END LOOP;
    -- Dataset lock serializes revisions and membership reuse across editions.
    SELECT e.* INTO ed FROM core.edition e JOIN core.reading r ON r.edition_id=e.id WHERE r.id=reading_id;
    IF ed.id IS NOT NULL THEN PERFORM 1 FROM core.dataset WHERE id=ed.dataset_id FOR UPDATE; END IF;
    SELECT * INTO STRICT rd FROM core.reading WHERE id=reading_id FOR UPDATE;
    SELECT owner_role INTO STRICT owner FROM ops.processor WHERE processor_key=rd.processor_key;
    PERFORM core._require_writer(ARRAY[owner]);
    IF rd.status<>'running' THEN RAISE EXCEPTION 'Reading is already terminal' USING ERRCODE='55000'; END IF;
    IF core._actor()='doc_writer' AND row_keys && ARRAY['observations','series'] THEN
        RAISE EXCEPTION 'Document writer cannot write statistics' USING ERRCODE='42501';
    END IF;
    IF core._actor()='acq_writer' AND row_keys && ARRAY['documents','parse_runs','pages','passages','tables','table_cells',
        'reader_cells','chunks','chunk_passages','chunk_embeddings'] THEN
        RAISE EXCEPTION 'Acquisition writer cannot write document representations' USING ERRCODE='42501';
    END IF;
    IF rd.role='inference' AND EXISTS(SELECT FROM json_object_keys(rows) k WHERE k NOT IN ('records','assertion_evidence','evidence','counters')) THEN
        RAISE EXCEPTION 'Inference publication only accepts link proposals' USING ERRCODE='23514';
    END IF;
    SELECT r.id INTO prior FROM core.reading r WHERE r.edition_id=rd.edition_id AND r.processor_key=rd.processor_key
      AND r.role=rd.role AND r.status='published' ORDER BY r.published_at DESC,r.id DESC LIMIT 1;
    -- Take one wall-clock publication instant after the lock, so transaction
    -- start order cannot reverse the system axis. Every envelope copies it.
    stamp:=clock_timestamp();
    UPDATE core.reading SET status='published',published_at=stamp,finished_at=stamp,
        supersedes_reading_id=prior,counters=coalesce((rows->'counters')::jsonb,'{}'::jsonb)
    WHERE id=rd.id RETURNING * INTO rd;
    previous_context:=current_setting('railway.publishing_reading',true);
    PERFORM set_config('railway.publishing_reading',rd.id::text,true);
    FOR item IN SELECT value::jsonb FROM json_array_elements(coalesce(rows->'evidence','[]')) LOOP
        IF item ? 'created_at' THEN RAISE EXCEPTION 'Evidence creation time is host-owned' USING ERRCODE='22023'; END IF;
        PERFORM core._insert_row('raw.evidence',item);
    END LOOP;
    FOR item IN SELECT value::jsonb FROM json_array_elements(coalesce(rows->'series','[]')) LOOP
        IF (item->>'dataset_id')::uuid IS DISTINCT FROM ed.dataset_id THEN
            RAISE EXCEPTION 'Series must belong to reading dataset' USING ERRCODE='23514';
        END IF;
        PERFORM stats.create_series(item);
    END LOOP;
    -- Parent-first groups; claims can refer to a passage in this same transaction.
    FOREACH group_name IN ARRAY ARRAY['documents','parse_runs','pages','passages','tables','table_cells','reader_cells',
                                      'chunks','chunk_passages','chunk_embeddings'] LOOP
        target:=CASE group_name WHEN 'documents' THEN 'doc.document'::regclass WHEN 'parse_runs' THEN 'doc.parse_run'::regclass
            WHEN 'pages' THEN 'doc.page'::regclass WHEN 'passages' THEN 'doc.passage'::regclass WHEN 'tables' THEN 'doc.doc_table'::regclass
            WHEN 'table_cells' THEN 'doc.table_cell'::regclass WHEN 'reader_cells' THEN 'doc.reader_cell'::regclass
            WHEN 'chunks' THEN 'doc.chunk'::regclass WHEN 'chunk_passages' THEN 'doc.chunk_passage'::regclass
            WHEN 'chunk_embeddings' THEN 'doc.chunk_embedding'::regclass END;
        FOR item IN SELECT value::jsonb FROM json_array_elements(coalesce(rows->group_name,'[]')) LOOP
            body:=item;
            IF group_name='documents' THEN
                IF (item->>'edition_id')::uuid IS DISTINCT FROM ed.id THEN
                    RAISE EXCEPTION 'Document must belong to reading edition' USING ERRCODE='23514';
                END IF;
                IF NOT EXISTS(SELECT FROM raw.fetch f WHERE f.id=ed.first_fetch_id AND f.artifact_sha=item->>'artifact_sha') THEN
                    RAISE EXCEPTION 'Document bytes must be the edition capture' USING ERRCODE='23514';
                END IF;
            ELSIF group_name IN ('parse_runs','pages','passages','tables','reader_cells','chunks') THEN
                IF item ? 'reading_id' THEN RAISE EXCEPTION 'Reading id is host-owned' USING ERRCODE='22023'; END IF;
                body:=body||jsonb_build_object('reading_id',rd.id);
            END IF;
            IF group_name IN ('passages','table_cells') AND body->>'evidence_id' IS NOT NULL THEN
                PERFORM core._evidence(rd.id,(body->>'evidence_id')::uuid);
            END IF;
            IF group_name='parse_runs' AND body->>'status' NOT IN ('text_ready','published') THEN
                RAISE EXCEPTION 'Only ready document parses can publish' USING ERRCODE='23514';
            END IF;
            IF group_name IN ('table_cells','reader_cells') AND NOT EXISTS(SELECT FROM doc.doc_table t
                WHERE t.id=(body->>'table_id')::uuid AND t.reading_id=rd.id) THEN
                RAISE EXCEPTION 'Table must belong to this publication' USING ERRCODE='23514';
            END IF;
            IF group_name IN ('chunk_passages','chunk_embeddings') AND NOT EXISTS(SELECT FROM doc.chunk c
                WHERE c.id=(body->>'chunk_id')::uuid AND c.reading_id=rd.id) THEN
                RAISE EXCEPTION 'Chunk must belong to this publication' USING ERRCODE='23514';
            END IF;
            PERFORM core._insert_row(target,body);
        END LOOP;
    END LOOP;
    FOR item IN SELECT value::jsonb FROM json_array_elements(coalesce(rows->'records','[]')) LOOP
        PERFORM core._record(rd.id,item);
    END LOOP;
    FOR item IN SELECT value::jsonb FROM json_array_elements(coalesce(rows->'observations','[]')) LOOP
        PERFORM stats._observation(rd.id,item);
    END LOOP;
    FOR item IN SELECT value::jsonb FROM json_array_elements(coalesce(rows->'assertion_evidence','[]')) LOOP
        IF NOT EXISTS(SELECT FROM core.record r WHERE r.id=(item->>'assertion_id')::uuid AND r.reading_id=rd.id AND r.kind='assertion') THEN
            RAISE EXCEPTION 'Assertion must belong to this publication' USING ERRCODE='23514';
        END IF;
        PERFORM core._insert_row('fact.assertion_evidence',item);
    END LOOP;
    PERFORM core._withdraw_missing(rd.id,(rows->>'scope_evidence_id')::uuid);
    PERFORM set_config('railway.publishing_reading',coalesce(previous_context,''),true);
    RETURN rd;
END $$;

-- Preserve the existing SQL entry point and every atomicity/role/time invariant.
CREATE OR REPLACE FUNCTION core.publish_reading(reading_id uuid, rows jsonb DEFAULT '{}') RETURNS core.reading
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT core.publish_reading_json(reading_id, rows::json)
$$;

RESET ROLE;
