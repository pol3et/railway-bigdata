-- I: import receipts reuse the append-only administration log; no new business table.
SET ROLE data_owner;
CREATE UNIQUE INDEX seed_import_once ON ops.admin_action(target_id)
    WHERE action='seed.import' AND target_kind='seed_manifest';
CREATE FUNCTION ops.seed_import_receipt(manifest_sha text) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE receipt jsonb;
BEGIN
    PERFORM core._require_writer(ARRAY[]::text[]);
    IF manifest_sha IS NULL OR manifest_sha !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid manifest hash' USING ERRCODE='22023';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('seed.import:'||manifest_sha,0));
    SELECT result INTO receipt FROM ops.admin_action
      WHERE action='seed.import' AND target_kind='seed_manifest' AND target_id=manifest_sha;
    RETURN receipt;
END $$;
CREATE FUNCTION ops.seed_import_finish(manifest_sha text, receipt jsonb) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE prior jsonb;
BEGIN
    prior:=ops.seed_import_receipt(manifest_sha);
    IF prior IS NOT NULL THEN
        IF prior IS DISTINCT FROM receipt THEN RAISE EXCEPTION 'Import receipt conflict'; END IF;
        RETURN prior;
    END IF;
    IF receipt->>'manifest_sha' IS DISTINCT FROM manifest_sha
       OR jsonb_typeof(receipt->'accounting') IS DISTINCT FROM 'array'
       OR jsonb_array_length(receipt->'accounting')=0
       OR (SELECT count(*) FROM jsonb_array_elements(receipt->'accounting')) <>
          (SELECT count(DISTINCT e->>'legacy_id') FROM jsonb_array_elements(receipt->'accounting') e)
    THEN RAISE EXCEPTION 'Invalid import accounting'; END IF;
    INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,reason,result)
    VALUES ((receipt->>'workspace_id')::uuid,'seed.import','seed_manifest',manifest_sha,uuidv7(),
      jsonb_build_object('importer_version',receipt->>'importer_version'),
      'Verified frozen development import; no human labels',receipt);
    RETURN receipt;
END $$;
REVOKE ALL ON FUNCTION ops.seed_import_receipt(text),ops.seed_import_finish(text,jsonb) FROM PUBLIC;
RESET ROLE;
