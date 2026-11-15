-- T: privileged canonical writers. S grants only the documented public functions.
SET ROLE data_owner;

CREATE FUNCTION core._actor() RETURNS text LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    SELECT coalesce(nullif(current_setting('role',true),'none'),session_user::text)
$$;
CREATE FUNCTION core._require_writer(allowed text[] DEFAULT ARRAY['acq_writer','doc_writer'])
RETURNS void LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
BEGIN
    IF NOT (core._actor()=ANY(allowed||ARRAY['data_owner','migrator']))
       AND NOT EXISTS(SELECT FROM pg_roles WHERE rolname=core._actor() AND rolsuper) THEN
        RAISE EXCEPTION 'Canonical writer role required' USING ERRCODE='42501';
    END IF;
END $$;
CREATE FUNCTION core._keys(value jsonb, allowed text[]) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $$
BEGIN
    IF value IS NULL OR jsonb_typeof(value)<>'object'
       OR EXISTS(SELECT FROM jsonb_object_keys(value) k WHERE NOT k=ANY(allowed)) THEN
        RAISE EXCEPTION 'Invalid object or unknown fields' USING ERRCODE='22023';
    END IF;
END $$;

-- Private fixed-relation insert. Column names come from catalog metadata, never
-- unchecked SQL. Generated fields are rejected; omitted columns keep DDL defaults.
CREATE FUNCTION core._insert_row(target regclass, value jsonb) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE cols text; result jsonb; allowed text[]; field record;
BEGIN
    SELECT array_agg(attname::text ORDER BY attnum) INTO allowed FROM pg_attribute
    WHERE attrelid=target AND attnum>0 AND NOT attisdropped AND attgenerated='';
    PERFORM core._keys(value,allowed);
    FOR field IN SELECT attname FROM pg_attribute
        WHERE attrelid=target AND atttypid='numeric'::regtype AND value ? attname
    LOOP
        IF value->field.attname<>'null'::jsonb AND
           (jsonb_typeof(value->field.attname)<>'string' OR
            value->>field.attname !~ '^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][+-]?[0-9]+)?$') THEN
            RAISE EXCEPTION 'Numeric field % requires a finite decimal string',field.attname USING ERRCODE='22023';
        END IF;
    END LOOP;
    SELECT string_agg(format('%I',k),',' ORDER BY k) INTO cols FROM jsonb_object_keys(value) k;
    IF cols IS NULL THEN
        EXECUTE format('INSERT INTO %s DEFAULT VALUES RETURNING to_jsonb(%s.*)',target,target) INTO result;
    ELSE
        EXECUTE format('INSERT INTO %s (%s) SELECT %s FROM jsonb_populate_record(NULL::%s,$1) RETURNING to_jsonb(%s.*)',
                       target,cols,cols,target,target) INTO result USING value;
    END IF;
    RETURN result;
END $$;

CREATE FUNCTION core.create_dataset(value jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    PERFORM core._require_writer(ARRAY['acq_writer']);
    PERFORM core._keys(value,ARRAY['id','source_id','publisher_code','release_lineage','title','domain','successor_dataset_id']);
    RETURN (core._insert_row('core.dataset',value)->>'id')::uuid;
END $$;
CREATE FUNCTION stats.create_series(value jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    PERFORM core._require_writer(ARRAY['acq_writer']);
    PERFORM core._keys(value,ARRAY['id','dataset_id','series_key','dimensions','unit_code','unit_multiplier',
        'geography_classification','derived_from_series_id','derivation_method','population_note','structure_id']);
    RETURN (core._insert_row('stats.series',value)->>'id')::uuid;
END $$;

CREATE FUNCTION core.register_edition(value jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE ds core.dataset; capture_row raw.fetch; existing core.edition; basis text;
BEGIN
    PERFORM core._require_writer(ARRAY['acq_writer']);
    PERFORM core._keys(value,ARRAY['id','dataset_id','edition_key','first_fetch_id','captured_basis','published_period',
        'scope','completeness','captured_at','publisher_released_at','publisher_released_precision']);
    SELECT * INTO STRICT ds FROM core.dataset WHERE id=(value->>'dataset_id')::uuid FOR UPDATE;
    SELECT * INTO STRICT capture_row FROM raw.fetch WHERE id=(value->>'first_fetch_id')::uuid;
    IF capture_row.source_id<>ds.source_id OR capture_row.outcome='failed' THEN
        RAISE EXCEPTION 'Edition requires a successful fetch from its dataset source' USING ERRCODE='23514';
    END IF;
    -- Same bytes and scope remain the same edition, including a new HTTP 200.
    SELECT e.* INTO existing FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id
    WHERE e.dataset_id=ds.id AND f.artifact_sha=capture_row.artifact_sha
      AND e.scope=value->'scope' ORDER BY e.captured_at,e.id LIMIT 1;
    IF existing.id IS NOT NULL THEN RETURN existing.id; END IF;
    IF capture_row.outcome IN ('unchanged','not_modified') THEN
        RAISE EXCEPTION 'Unchanged fetch has no original edition for this scope' USING ERRCODE='23514';
    END IF;
    basis:=value->>'captured_basis';
    IF basis='captured' THEN
        IF value ? 'captured_at' AND (value->>'captured_at')::timestamptz IS DISTINCT FROM capture_row.captured_at THEN
            RAISE EXCEPTION 'Capture time is derived from the fetch' USING ERRCODE='23514';
        END IF;
        value:=value||jsonb_build_object('captured_at',capture_row.captured_at);
    ELSIF basis IN ('inherited','inherited_unverified','import_time','derived') THEN
        IF NOT value ? 'captured_at' OR value->'captured_at'='null'::jsonb THEN
            RAISE EXCEPTION 'Inherited/import/derived time must be explicit' USING ERRCODE='23514';
        END IF;
    ELSE RAISE EXCEPTION 'Invalid capture basis' USING ERRCODE='22023'; END IF;
    RETURN (core._insert_row('core.edition',value)->>'id')::uuid;
END $$;

CREATE FUNCTION core.start_reading(edition_id uuid, processor_key text, processor_version text, config_digest text,
                                  role text DEFAULT 'primary', run_id uuid DEFAULT NULL, reason text DEFAULT 'initial')
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE result uuid; owner text;
BEGIN
    PERFORM core._require_writer();
    SELECT p.owner_role INTO STRICT owner FROM ops.processor p WHERE p.processor_key=start_reading.processor_key;
    PERFORM core._require_writer(ARRAY[owner]);
    -- One stable identity per processor input/configuration. Callers may inspect
    -- the returned status; a terminal reading is never silently reopened.
    PERFORM pg_advisory_xact_lock(hashtextextended(coalesce(edition_id::text,'inference')||processor_key||processor_version||config_digest||role,0));
    SELECT r.id INTO result FROM core.reading r WHERE r.edition_id IS NOT DISTINCT FROM start_reading.edition_id
      AND r.processor_key=start_reading.processor_key AND r.processor_version=start_reading.processor_version
      AND r.config_digest=start_reading.config_digest AND r.role=start_reading.role;
    IF result IS NOT NULL THEN RETURN result; END IF;
    INSERT INTO core.reading(edition_id,processor_key,processor_version,config_digest,role,run_id,reason,status)
    VALUES(edition_id,processor_key,processor_version,config_digest,role,run_id,reason,'running') RETURNING id INTO result;
    RETURN result;
END $$;

CREATE FUNCTION core.finish_reading(reading_id uuid, terminal_status text, counters jsonb DEFAULT '{}')
RETURNS core.reading LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE rd core.reading; owner text;
BEGIN
    PERFORM core._require_writer();
    SELECT * INTO STRICT rd FROM core.reading WHERE id=reading_id FOR UPDATE;
    SELECT owner_role INTO STRICT owner FROM ops.processor WHERE processor_key=rd.processor_key;
    PERFORM core._require_writer(ARRAY[owner]);
    IF terminal_status NOT IN ('failed','abandoned') OR terminal_status IS NULL THEN
        RAISE EXCEPTION 'Use publish_reading for successful publication' USING ERRCODE='22023';
    END IF;
    UPDATE core.reading SET status=terminal_status,finished_at=clock_timestamp(),counters=finish_reading.counters
    WHERE id=reading_id RETURNING * INTO rd;
    RETURN rd;
END $$;

CREATE FUNCTION core._evidence(reading_id uuid, evidence_id uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF evidence_id IS NULL OR NOT EXISTS(SELECT FROM raw.evidence WHERE id=evidence_id) THEN
        RAISE EXCEPTION 'Canonical data requires registered evidence' USING ERRCODE='23514';
    END IF;
    IF EXISTS(SELECT FROM core.reading r JOIN core.edition e ON e.id=r.edition_id
        JOIN raw.evidence ev ON ev.id=evidence_id
        WHERE r.id=reading_id AND NOT EXISTS(SELECT FROM raw.fetch f WHERE f.id=e.first_fetch_id AND f.artifact_sha=ev.artifact_sha)
          AND NOT EXISTS(SELECT FROM doc.document d WHERE d.edition_id=e.id AND d.artifact_sha=ev.artifact_sha)) THEN
        RAISE EXCEPTION 'Evidence does not belong to reading edition' USING ERRCODE='23514';
    END IF;
END $$;

CREATE FUNCTION core._record(reading_id uuid, value jsonb) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE rd core.reading; ed core.edition; dataset_id uuid; result uuid; target regclass; body jsonb; lineage text; kind text;
BEGIN
    PERFORM core._keys(value,ARRAY['id','kind','lineage_key','evidence_id','data']);
    SELECT * INTO STRICT rd FROM core.reading WHERE id=reading_id;
    SELECT * INTO ed FROM core.edition WHERE id=rd.edition_id;
    dataset_id:=ed.dataset_id;
    kind:=value->>'kind';
    target:=CASE kind
      WHEN 'entity' THEN 'entity.entity'::regclass WHEN 'entity_name' THEN 'entity.entity_name'::regclass
      WHEN 'entity_identifier' THEN 'entity.entity_identifier'::regclass WHEN 'organisation' THEN 'entity.organisation'::regclass
      WHEN 'project' THEN 'entity.project'::regclass WHEN 'funding_record' THEN 'entity.funding_record'::regclass
      WHEN 'contract' THEN 'entity.contract'::regclass WHEN 'party_role' THEN 'entity.party_role'::regclass
      WHEN 'statement' THEN 'fact.statement'::regclass WHEN 'money_flow' THEN 'fact.money_flow'::regclass
      WHEN 'claim' THEN 'fact.claim'::regclass WHEN 'assertion' THEN 'fact.assertion'::regclass END;
    IF target IS NULL THEN RAISE EXCEPTION 'Unsupported record kind: %',kind USING ERRCODE='22023'; END IF;
    IF core._actor()='doc_writer' AND kind NOT IN ('statement','money_flow','claim','assertion') THEN
        RAISE EXCEPTION 'Document writer cannot write identities' USING ERRCODE='42501';
    END IF;
    PERFORM core._evidence(reading_id,(value->>'evidence_id')::uuid);
    IF coalesce(btrim(value->>'lineage_key'),'')='' THEN
        RAISE EXCEPTION 'Record lineage is required' USING ERRCODE='22023';
    END IF;
    IF ed.completeness='complete_scoped' AND NOT coalesce(
        ed.scope->'lineage_keys' @> jsonb_build_array(value->>'lineage_key'),false) THEN
        RAISE EXCEPTION 'Record falls outside the complete edition scope' USING ERRCODE='23514';
    END IF;
    lineage:=coalesce(dataset_id::text,'inference:'||rd.processor_key)||':'||(value->>'lineage_key');
    result:=coalesce((value->>'id')::uuid,uuidv7());
    body:=value->'data';
    IF body IS NULL OR jsonb_typeof(body)<>'object' OR body ? 'id'
        OR (kind<>'money_flow' AND body ? 'kind') OR body ? 'record_kind' THEN
        RAISE EXCEPTION 'Typed data cannot override its envelope' USING ERRCODE='22023';
    END IF;
    IF kind='entity' AND body->>'origin_source_id' IS NOT NULL AND NOT EXISTS(
        SELECT FROM core.dataset d WHERE d.id=dataset_id AND d.source_id=(body->>'origin_source_id')::uuid) THEN
        RAISE EXCEPTION 'Identity source differs from dataset' USING ERRCODE='23514';
    END IF;
    IF kind='claim' AND NOT EXISTS(SELECT FROM doc.passage p JOIN doc.document d ON d.id=p.document_id
        JOIN core.reading pr ON pr.id=p.reading_id WHERE p.id=(body->>'passage_id')::uuid
        AND d.edition_id=rd.edition_id AND pr.status='published' AND (rd.role='shadow' OR pr.role='primary')) THEN
        RAISE EXCEPTION 'Claim passage must be published for this edition; primary facts cannot use shadow passages' USING ERRCODE='23514';
    END IF;
    IF kind='claim' AND coalesce((body->>'quote_verified')::boolean,false) AND NOT EXISTS(
        SELECT FROM doc.passage p WHERE p.id=(body->>'passage_id')::uuid
        AND position(body->>'quote_exact' in p.text)>0) THEN
        RAISE EXCEPTION 'Verified quote must occur exactly in stored passage' USING ERRCODE='23514';
    END IF;
    INSERT INTO core.record(id,kind,lineage_key,reading_id,evidence_id,state)
    VALUES(result,kind,lineage,reading_id,(value->>'evidence_id')::uuid,'present');
    PERFORM core._insert_row(target,body||jsonb_build_object('id',result));
    RETURN result;
END $$;

CREATE FUNCTION stats._observation(reading_id uuid, value jsonb) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE rd core.reading; ed core.edition; series stats.series; body jsonb; result uuid; digest text; prev uuid; evidence uuid;
BEGIN
    PERFORM core._keys(value,ARRAY['id','series_id','period_key','value_num','value_raw','value_status',
        'cell_flags','missing_reason','missing_detail','flags','attributes','evidence_id']);
    SELECT * INTO STRICT rd FROM core.reading WHERE id=reading_id;
    SELECT * INTO STRICT ed FROM core.edition WHERE id=rd.edition_id;
    SELECT * INTO STRICT series FROM stats.series WHERE id=(value->>'series_id')::uuid;
    IF series.dataset_id<>ed.dataset_id THEN
        RAISE EXCEPTION 'Series must belong to reading dataset' USING ERRCODE='23514';
    END IF;
    IF (series.frequency='A' AND value->>'period_key' !~ '^[0-9]{4}$')
      OR (series.frequency='Q' AND value->>'period_key' !~ '^[0-9]{4}-Q[1-4]$')
      OR (series.frequency='M' AND value->>'period_key' !~ '^[0-9]{4}-(0[1-9]|1[0-2])$') THEN
        RAISE EXCEPTION 'Period must match series frequency' USING ERRCODE='23514';
    END IF;
    IF ed.completeness='complete_scoped' AND
       (NOT coalesce(ed.scope->'series_ids' @> jsonb_build_array(series.id::text),false)
        OR NOT coalesce(ed.scope->'period_keys' @> jsonb_build_array(value->>'period_key'),false)) THEN
        RAISE EXCEPTION 'Observation falls outside the complete edition scope' USING ERRCODE='23514';
    END IF;
    evidence:=(value->>'evidence_id')::uuid;
    PERFORM core._evidence(reading_id,evidence);
    body:=jsonb_build_object('value_num',NULL,'value_raw',NULL,'value_status',NULL,'missing_reason',NULL,
        'missing_detail',NULL,'cell_flags','[]'::jsonb,'flags','[]'::jsonb,'attributes','{}'::jsonb)
        || (value-ARRAY['id','evidence_id'])
        || jsonb_build_object('valid_period',stats.period_range(value->>'period_key')::text);
    digest:=encode(sha256(convert_to(body::text,'UTF8')),'hex');
    -- Reuse only a prior present cell from this processor/role. A shadow parse
    -- never seeds a primary observation, and an absent cell cannot be reused.
    SELECT m.observation_id INTO prev
    FROM stats.edition_observation m JOIN core.reading r ON r.id=m.reading_id
    JOIN core.edition e ON e.id=r.edition_id
    WHERE m.series_id=series.id AND m.period_key=value->>'period_key' AND r.id<>rd.id
      AND r.processor_key=rd.processor_key AND r.role=rd.role AND r.status='published'
      AND e.captured_at<=ed.captured_at
      AND NOT EXISTS(SELECT FROM core.reading n WHERE n.edition_id=r.edition_id AND n.processor_key=r.processor_key
        AND n.role=r.role AND n.status='published' AND n.id<>rd.id AND (n.published_at,n.id)>(r.published_at,r.id))
    ORDER BY e.captured_at DESC,r.published_at DESC,r.id DESC LIMIT 1;
    IF EXISTS(SELECT FROM stats.observation o WHERE o.id=prev AND o.content_digest=digest) THEN
        result:=prev;
    ELSE
        result:=coalesce((value->>'id')::uuid,uuidv7());
        INSERT INTO core.record(id,kind,lineage_key,reading_id,evidence_id,state)
        VALUES(result,'observation',ed.dataset_id::text||':'||series.id::text||':'||(value->>'period_key'),reading_id,evidence,'present');
        PERFORM core._insert_row('stats.observation',body||jsonb_build_object('id',result,'content_digest',digest));
    END IF;
    INSERT INTO stats.edition_observation(reading_id,series_id,period_key,observation_id,state,evidence_id)
    VALUES(reading_id,series.id,value->>'period_key',result,'present',evidence);
    RETURN result;
END $$;

CREATE FUNCTION core._withdraw_missing(reading_id uuid, scope_evidence_id uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE rd core.reading; ed core.edition; old record; series_ids uuid[]; periods text[]; keys text[];
BEGIN
    SELECT * INTO STRICT rd FROM core.reading WHERE id=reading_id;
    IF rd.edition_id IS NULL OR rd.role<>'primary' THEN RETURN; END IF;
    SELECT * INTO STRICT ed FROM core.edition WHERE id=rd.edition_id;
    IF ed.completeness<>'complete_scoped' THEN RETURN; END IF;
    PERFORM core._keys(ed.scope,ARRAY['series_ids','period_keys','lineage_keys']);
    IF ed.scope ? 'series_ids' OR ed.scope ? 'period_keys' THEN
        IF jsonb_typeof(ed.scope->'series_ids') IS DISTINCT FROM 'array'
           OR jsonb_typeof(ed.scope->'period_keys') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Complete statistics scope requires series_ids and period_keys arrays' USING ERRCODE='22023';
        END IF;
        SELECT array_agg(x::uuid) INTO series_ids FROM jsonb_array_elements_text(ed.scope->'series_ids') x;
        SELECT array_agg(x) INTO periods FROM jsonb_array_elements_text(ed.scope->'period_keys') x;
        IF EXISTS(SELECT FROM unnest(series_ids) s WHERE NOT EXISTS(SELECT FROM stats.series WHERE id=s AND dataset_id=ed.dataset_id)) THEN
            RAISE EXCEPTION 'Scope includes a foreign series' USING ERRCODE='23514';
        END IF;
        PERFORM stats.period_range(x) FROM unnest(periods) x;
        FOR old IN
            SELECT DISTINCT ON(m.series_id,m.period_key) m.*
            FROM stats.edition_observation m JOIN core.readings_at('infinity') r ON r.id=m.reading_id
            JOIN core.edition e ON e.id=r.edition_id
            WHERE r.id<>rd.id AND r.processor_key=rd.processor_key AND e.captured_at<ed.captured_at
              AND m.series_id=ANY(series_ids) AND m.period_key=ANY(periods)
            ORDER BY m.series_id,m.period_key,e.captured_at DESC,r.published_at DESC,r.id DESC
        LOOP
            IF old.state='present' AND NOT EXISTS(SELECT FROM stats.edition_observation m
                WHERE m.reading_id=rd.id AND m.series_id=old.series_id AND m.period_key=old.period_key) THEN
                PERFORM core._evidence(rd.id,scope_evidence_id);
                INSERT INTO stats.edition_observation(reading_id,series_id,period_key,state,evidence_id)
                VALUES(rd.id,old.series_id,old.period_key,'absent',scope_evidence_id);
            END IF;
        END LOOP;
    END IF;
    IF ed.scope ? 'lineage_keys' THEN
        IF jsonb_typeof(ed.scope->'lineage_keys')<>'array' THEN
            RAISE EXCEPTION 'lineage_keys must be an array' USING ERRCODE='22023';
        END IF;
        SELECT array_agg(ed.dataset_id::text||':'||x) INTO keys FROM jsonb_array_elements_text(ed.scope->'lineage_keys') x;
        FOR old IN
            SELECT DISTINCT ON(rec.kind,rec.lineage_key) rec.*
            FROM core.record rec JOIN core.readings_at('infinity') r ON r.id=rec.reading_id
            JOIN core.edition e ON e.id=r.edition_id
            WHERE r.id<>rd.id AND r.processor_key=rd.processor_key AND e.dataset_id=ed.dataset_id
              AND e.captured_at<ed.captured_at AND rec.kind<>'observation' AND rec.lineage_key=ANY(keys)
            ORDER BY rec.kind,rec.lineage_key,e.captured_at DESC,r.published_at DESC,rec.id DESC
        LOOP
            IF old.state='present' AND NOT EXISTS(SELECT FROM core.record rec WHERE rec.reading_id=rd.id
                AND rec.kind=old.kind AND rec.lineage_key=old.lineage_key) THEN
                PERFORM core._evidence(rd.id,scope_evidence_id);
                INSERT INTO core.record(kind,lineage_key,reading_id,evidence_id,state)
                VALUES(old.kind,old.lineage_key,rd.id,scope_evidence_id,'withdrawn');
            END IF;
        END LOOP;
    END IF;
    IF NOT ed.scope ?| ARRAY['series_ids','lineage_keys'] THEN
        RAISE EXCEPTION 'Complete scope must enumerate cells or lineages' USING ERRCODE='22023';
    END IF;
END $$;

CREATE FUNCTION core.publish_reading(reading_id uuid, rows jsonb DEFAULT '{}') RETURNS core.reading
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE rd core.reading; ed core.edition; owner text; stamp timestamptz; prior uuid;
        item jsonb; body jsonb; group_name text; target regclass; member record; previous_context text;
BEGIN
    PERFORM core._require_writer();
    PERFORM core._keys(rows,ARRAY['evidence','series','observations','records','documents','parse_runs','pages','passages',
        'tables','table_cells','reader_cells','chunks','chunk_passages','chunk_embeddings','assertion_evidence','scope_evidence_id','counters']);
    FOR member IN SELECT * FROM jsonb_each(rows) LOOP
        IF member.key NOT IN ('scope_evidence_id','counters') AND jsonb_typeof(member.value)<>'array' THEN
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
    IF core._actor()='doc_writer' AND (rows ? 'observations' OR rows ? 'series') THEN
        RAISE EXCEPTION 'Document writer cannot write statistics' USING ERRCODE='42501';
    END IF;
    IF core._actor()='acq_writer' AND rows ?| ARRAY['documents','parse_runs','pages','passages','tables','table_cells',
        'reader_cells','chunks','chunk_passages','chunk_embeddings'] THEN
        RAISE EXCEPTION 'Acquisition writer cannot write document representations' USING ERRCODE='42501';
    END IF;
    IF rd.role='inference' AND EXISTS(SELECT FROM jsonb_object_keys(rows) k WHERE k NOT IN ('records','assertion_evidence','evidence','counters')) THEN
        RAISE EXCEPTION 'Inference publication only accepts link proposals' USING ERRCODE='23514';
    END IF;
    SELECT r.id INTO prior FROM core.reading r WHERE r.edition_id=rd.edition_id AND r.processor_key=rd.processor_key
      AND r.role=rd.role AND r.status='published' ORDER BY r.published_at DESC,r.id DESC LIMIT 1;
    -- Take one wall-clock publication instant after the lock, so transaction
    -- start order cannot reverse the system axis. Every envelope copies it.
    stamp:=clock_timestamp();
    UPDATE core.reading SET status='published',published_at=stamp,finished_at=stamp,
        supersedes_reading_id=prior,counters=coalesce(rows->'counters','{}'::jsonb)
    WHERE id=rd.id RETURNING * INTO rd;
    previous_context:=current_setting('railway.publishing_reading',true);
    PERFORM set_config('railway.publishing_reading',rd.id::text,true);
    FOR item IN SELECT * FROM jsonb_array_elements(coalesce(rows->'evidence','[]')) LOOP
        IF item ? 'created_at' THEN RAISE EXCEPTION 'Evidence creation time is host-owned' USING ERRCODE='22023'; END IF;
        PERFORM core._insert_row('raw.evidence',item);
    END LOOP;
    FOR item IN SELECT * FROM jsonb_array_elements(coalesce(rows->'series','[]')) LOOP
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
        FOR item IN SELECT * FROM jsonb_array_elements(coalesce(rows->group_name,'[]')) LOOP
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
    FOR item IN SELECT * FROM jsonb_array_elements(coalesce(rows->'records','[]')) LOOP
        PERFORM core._record(rd.id,item);
    END LOOP;
    FOR item IN SELECT * FROM jsonb_array_elements(coalesce(rows->'observations','[]')) LOOP
        PERFORM stats._observation(rd.id,item);
    END LOOP;
    FOR item IN SELECT * FROM jsonb_array_elements(coalesce(rows->'assertion_evidence','[]')) LOOP
        IF NOT EXISTS(SELECT FROM core.record r WHERE r.id=(item->>'assertion_id')::uuid AND r.reading_id=rd.id AND r.kind='assertion') THEN
            RAISE EXCEPTION 'Assertion must belong to this publication' USING ERRCODE='23514';
        END IF;
        PERFORM core._insert_row('fact.assertion_evidence',item);
    END LOOP;
    PERFORM core._withdraw_missing(rd.id,(rows->>'scope_evidence_id')::uuid);
    PERFORM set_config('railway.publishing_reading',coalesce(previous_context,''),true);
    RETURN rd;
END $$;

-- F's asynchronous search enrichment is append-only representation data. It may
-- follow text publication, but cannot add facts or change publication clocks.
CREATE FUNCTION doc.append_search(reading_id uuid, rows jsonb) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE rd core.reading; group_name text; target regclass; item jsonb; body jsonb; written integer:=0;
BEGIN
    PERFORM core._require_writer(ARRAY['doc_writer']);
    PERFORM core._keys(rows,ARRAY['chunks','chunk_passages','chunk_embeddings']);
    SELECT * INTO STRICT rd FROM core.reading WHERE id=reading_id FOR SHARE;
    IF rd.status<>'published' OR rd.role='inference' THEN
        RAISE EXCEPTION 'Search enrichment requires a published document reading' USING ERRCODE='55000';
    END IF;
    FOREACH group_name IN ARRAY ARRAY['chunks','chunk_passages','chunk_embeddings'] LOOP
        IF rows ? group_name AND jsonb_typeof(rows->group_name)<>'array' THEN
            RAISE EXCEPTION 'Search row groups must be arrays' USING ERRCODE='22023';
        END IF;
        target:=CASE group_name WHEN 'chunks' THEN 'doc.chunk'::regclass
            WHEN 'chunk_passages' THEN 'doc.chunk_passage'::regclass ELSE 'doc.chunk_embedding'::regclass END;
        FOR item IN SELECT * FROM jsonb_array_elements(coalesce(rows->group_name,'[]')) LOOP
            body:=item;
            IF group_name='chunks' THEN
                IF item ? 'reading_id' THEN RAISE EXCEPTION 'Reading id is host-owned' USING ERRCODE='22023'; END IF;
                body:=body||jsonb_build_object('reading_id',rd.id);
            ELSIF NOT EXISTS(SELECT FROM doc.chunk c WHERE c.id=(item->>'chunk_id')::uuid AND c.reading_id=rd.id) THEN
                RAISE EXCEPTION 'Chunk must belong to this reading' USING ERRCODE='23514';
            END IF;
            PERFORM core._insert_row(target,body);
            written:=written+1;
        END LOOP;
    END LOOP;
    RETURN written;
END $$;

COMMENT ON FUNCTION core.publish_reading(uuid,jsonb) IS
    'Atomic canonical publication; role-specific EXECUTE grants belong to S. Private underscore helpers must never be granted to workers.';
RESET ROLE;
