-- T correction: M 3.6 funding record_kind is business data; money_flow record_kind is an envelope discriminator.
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION core._record(reading_id uuid, value jsonb) RETURNS uuid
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
        OR (kind<>'money_flow' AND body ? 'kind') OR (kind<>'funding_record' AND body ? 'record_kind') THEN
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
RESET ROLE;
