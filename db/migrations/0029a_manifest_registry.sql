-- EI / K14: exact registered bytes and immutable, bounded derivation metadata.
SET ROLE data_owner;
ALTER TABLE raw.artifact DROP CONSTRAINT artifact_artifact_class_check;
ALTER TABLE raw.artifact ADD CONSTRAINT artifact_artifact_class_check CHECK (artifact_class IN
 ('publisher_response','document_original','package','notice','warc','robots_txt','terms_page','page_image',
 'figure_crop','parse_output','ocr_words','model_response','trace_log','legacy_export','geometry','upload',
 'input_manifest','document_generation','document_manifest'));
CREATE TABLE raw.manifest (
 sha256 text PRIMARY KEY REFERENCES raw.artifact(sha256) ON DELETE RESTRICT,
 kind text NOT NULL CHECK (kind IN ('input_manifest','document_generation','document_manifest')),
 body jsonb NOT NULL CHECK (jsonb_typeof(body)='object')
);
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON raw.manifest
 FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
GRANT SELECT ON raw.manifest TO view_owner,admin_ro,acq_writer,doc_writer;

CREATE FUNCTION raw.manifest_write_lock() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM core._require_writer(ARRAY['acq_writer','doc_writer','admin_ops']);
 -- The graph lock precedes source, dataset, document and individual hash locks.
 LOCK TABLE raw.artifact,raw.evidence,doc.document,doc.page,doc.parse_run,core.reading,raw.manifest IN ROW EXCLUSIVE MODE;
END $$;
CREATE OR REPLACE FUNCTION raw.storage_write_lock(p_sha text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 -- Preserve R's broader storage actor set (including agent model responses).
 -- Registration enforces artifact-class authority; taking this graph lock grants no writes.
 LOCK TABLE raw.artifact,raw.evidence,doc.document,doc.page,doc.parse_run,core.reading,raw.manifest IN ROW EXCLUSIVE MODE;
 PERFORM raw.storage_lock(p_sha);
END $$;
CREATE FUNCTION raw.manifest_dependencies(kind text,body jsonb) RETURNS SETOF text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT DISTINCT sha FROM (
  SELECT x->>'sha256' sha FROM jsonb_array_elements(CASE WHEN kind='input_manifest' THEN body->'inputs' ELSE '[]' END) x
  UNION ALL SELECT jsonb_array_elements_text(CASE WHEN kind='input_manifest' THEN body->'parent_manifests' ELSE '[]' END)
  UNION ALL SELECT body->>'input_manifest_sha' WHERE kind='document_generation'
  UNION ALL SELECT v#>>'{}' FROM jsonb_each(CASE WHEN kind='document_generation' THEN body->'depends_on'
    WHEN kind='document_manifest' THEN body->'families' ELSE '{}' END) e(k,v)
 ) q WHERE sha IS NOT NULL
$$;
CREATE FUNCTION raw._manifest_keys(body jsonb,keys text[]) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF jsonb_typeof(body) IS DISTINCT FROM 'object' OR
 (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(body) k) IS DISTINCT FROM
 (SELECT array_agg(k ORDER BY k) FROM unnest(keys) k) THEN
 RAISE EXCEPTION 'Invalid manifest keys' USING ERRCODE='22023'; END IF;
END $$;
CREATE FUNCTION raw.register_manifest(kind text,bytes bytea) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE v_body jsonb; sha text; dep text; a raw.artifact; item jsonb; previous integer:=0; n integer;
BEGIN
 PERFORM core._require_writer();
 PERFORM raw.manifest_write_lock();
 IF octet_length(bytes)>8388608 OR NOT convert_from(bytes,'UTF8') IS JSON OBJECT WITH UNIQUE KEYS THEN
  RAISE EXCEPTION 'Invalid manifest encoding or byte bound' USING ERRCODE='22023'; END IF;
 v_body:=convert_from(bytes,'UTF8')::jsonb;
 IF v_body->'version' IS DISTINCT FROM '1'::jsonb OR serve._manifest_entries(v_body)>100000 THEN
  RAISE EXCEPTION 'Invalid manifest version or entry bound' USING ERRCODE='22023'; END IF;
 sha:=encode(sha256(bytes),'hex');
 SELECT * INTO a FROM raw.artifact WHERE sha256=sha;
 IF a.sha256 IS NULL OR a.byte_count<>octet_length(bytes) OR a.artifact_class<>kind
 OR a.retention_class<>'unique_derived' THEN
  RAISE EXCEPTION 'Manifest bytes are not registered' USING ERRCODE='23514'; END IF;
 IF kind='input_manifest' THEN
  PERFORM raw._manifest_keys(v_body,ARRAY['version','inputs','parent_manifests','recipe']);
  PERFORM raw._manifest_keys(v_body->'recipe',ARRAY['processor_key','processor_version','code_sha256','models','pages','settings']);
  IF jsonb_typeof(v_body->'inputs')<>'array' OR jsonb_array_length(v_body->'inputs')=0
   OR jsonb_typeof(v_body->'parent_manifests')<>'array' OR jsonb_typeof(v_body#>'{recipe,settings}')<>'object'
   OR jsonb_typeof(v_body#>'{recipe,code_sha256}') IS DISTINCT FROM 'string'
   OR coalesce(v_body#>>'{recipe,code_sha256}','') !~ '^[0-9a-f]{64}$'
   OR coalesce(v_body#>>'{recipe,processor_key}','')='' OR coalesce(v_body#>>'{recipe,processor_version}','')=''
   OR jsonb_typeof(v_body#>'{recipe,processor_key}') IS DISTINCT FROM 'string'
   OR jsonb_typeof(v_body#>'{recipe,processor_version}') IS DISTINCT FROM 'string'
   OR jsonb_typeof(v_body#>'{recipe,pages}') IS DISTINCT FROM 'array'
   OR jsonb_typeof(v_body#>'{recipe,models}') IS DISTINCT FROM 'array' THEN
   RAISE EXCEPTION 'Incomplete input manifest' USING ERRCODE='23514'; END IF;
  FOR item IN SELECT * FROM jsonb_array_elements(v_body->'inputs') LOOP
   PERFORM raw._manifest_keys(item,ARRAY['sha256','role','version','member_path']);
   IF jsonb_typeof(item->'sha256') IS DISTINCT FROM 'string' OR coalesce(item->>'sha256','') !~ '^[0-9a-f]{64}$' OR coalesce(item->>'role','') NOT IN ('data','structure','codes','attachment','page_image')
    OR coalesce(item->>'version','')='' OR jsonb_typeof(item->'version')<>'string'
    OR jsonb_typeof(item->'member_path') NOT IN ('null','string')
    OR (item->>'member_path' IS NOT NULL AND (item->>'member_path'='' OR item->>'member_path' ~ '(^/|(^|/)\.\.(/|$)|\\|//)')) THEN
    RAISE EXCEPTION 'Invalid input identity' USING ERRCODE='23514'; END IF;
  END LOOP;
  IF EXISTS(SELECT FROM jsonb_array_elements(v_body->'inputs') x GROUP BY x->>'sha256',x->>'role',x->>'member_path' HAVING count(*)>1)
   OR EXISTS(SELECT FROM jsonb_array_elements(v_body->'inputs') x GROUP BY x->>'sha256',x->>'member_path' HAVING count(DISTINCT x->>'version')>1) THEN
   RAISE EXCEPTION 'Duplicate or conflicting inputs' USING ERRCODE='23514'; END IF;
  FOR item IN SELECT * FROM jsonb_array_elements(v_body#>'{recipe,pages}') LOOP
   n:=(item#>>'{}')::integer;
   IF jsonb_typeof(item)<>'number' OR n<=previous THEN RAISE EXCEPTION 'Invalid input pages'; END IF;
   previous:=n;
  END LOOP;
  FOR item IN SELECT * FROM jsonb_array_elements(v_body#>'{recipe,models}') LOOP
   PERFORM raw._manifest_keys(item,ARRAY['name','revision']);
   IF coalesce(item->>'name','')='' OR coalesce(item->>'revision','')='' OR jsonb_typeof(item->'name') IS DISTINCT FROM 'string' OR jsonb_typeof(item->'revision') IS DISTINCT FROM 'string' THEN RAISE EXCEPTION 'Unversioned model'; END IF;
  END LOOP;
  FOR dep IN SELECT jsonb_array_elements_text(v_body->'parent_manifests') LOOP
   IF NOT EXISTS(SELECT FROM raw.manifest WHERE sha256=dep AND raw.manifest.kind='input_manifest') THEN RAISE EXCEPTION 'Missing parent input manifest'; END IF;
  END LOOP;
 ELSIF kind='document_generation' THEN
  PERFORM raw._manifest_keys(v_body,ARRAY['version','document_id','family','input_manifest_sha','pages','members','embedding_keys','depends_on']);
  PERFORM raw._manifest_keys(v_body->'depends_on',ARRAY['passages','tables']);
  IF coalesce(v_body->>'family','') NOT IN ('passages','tables','chunks_embeddings','claims')
   OR NOT EXISTS(SELECT FROM raw.manifest WHERE sha256=v_body->>'input_manifest_sha' AND raw.manifest.kind='input_manifest') THEN
   RAISE EXCEPTION 'Invalid generation inputs'; END IF;
  IF jsonb_typeof(v_body->'document_id') IS DISTINCT FROM 'string' OR v_body->>'document_id' IS NULL OR jsonb_typeof(v_body->'pages') IS DISTINCT FROM 'array'
   OR jsonb_typeof(v_body->'members') IS DISTINCT FROM 'array' OR jsonb_typeof(v_body->'embedding_keys') IS DISTINCT FROM 'array' THEN
   RAISE EXCEPTION 'Invalid generation shape'; END IF;
  PERFORM (v_body->>'document_id')::uuid;
  FOR item IN SELECT * FROM jsonb_array_elements(v_body->'pages') LOOP
   PERFORM raw._manifest_keys(item,ARRAY['page_no','reading_id']);
   n:=(item->>'page_no')::integer;
   IF n IS NULL OR n<=previous OR jsonb_typeof(item->'page_no')<>'number' OR item->>'reading_id' IS NULL THEN
    RAISE EXCEPTION 'Invalid generation pages'; END IF;
   PERFORM (item->>'reading_id')::uuid; previous:=n;
  END LOOP;
  FOR item IN SELECT * FROM jsonb_array_elements(v_body->'members') LOOP
   PERFORM raw._manifest_keys(item,ARRAY['kind','id']);
   IF coalesce(item->>'kind','') NOT IN ('passage','table','chunk','claim') OR item->>'id' IS NULL THEN RAISE EXCEPTION 'Invalid member'; END IF;
   PERFORM (item->>'id')::uuid;
  END LOOP;
  FOR item IN SELECT * FROM jsonb_array_elements(v_body->'embedding_keys') LOOP
   PERFORM raw._manifest_keys(item,ARRAY['chunk_id','model','model_revision']);
   IF item->>'chunk_id' IS NULL OR jsonb_typeof(item->'model') IS DISTINCT FROM 'string' OR jsonb_typeof(item->'model_revision') IS DISTINCT FROM 'string' OR coalesce(item->>'model','')='' OR coalesce(item->>'model_revision','')='' THEN RAISE EXCEPTION 'Invalid embedding key'; END IF;
   PERFORM (item->>'chunk_id')::uuid;
  END LOOP;
 ELSIF kind='document_manifest' THEN
  PERFORM raw._manifest_keys(v_body,ARRAY['version','document_id','families']);
  PERFORM raw._manifest_keys(v_body->'families',ARRAY['passages','tables','chunks_embeddings','claims']);
  IF jsonb_typeof(v_body->'document_id') IS DISTINCT FROM 'string' OR v_body->>'document_id' IS NULL THEN RAISE EXCEPTION 'Missing document identity'; END IF;
  PERFORM (v_body->>'document_id')::uuid;
 ELSE RAISE EXCEPTION 'Unknown manifest kind'; END IF;
 FOR dep IN SELECT raw.manifest_dependencies(kind,v_body) LOOP
  PERFORM raw.storage_lock(dep);
  IF NOT EXISTS(SELECT FROM admin.v_storage WHERE sha256=dep AND state='present') THEN
   RAISE EXCEPTION 'Manifest dependency unavailable' USING ERRCODE='23514'; END IF;
 END LOOP;
 INSERT INTO raw.manifest VALUES(sha,kind,v_body) ON CONFLICT DO NOTHING;
 RETURN sha;
END $$;
REVOKE ALL ON FUNCTION raw.manifest_write_lock(),raw.register_manifest(text,bytea),raw._manifest_keys(jsonb,text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION raw.manifest_write_lock(),raw.register_manifest(text,bytea) TO acq_writer,doc_writer;
RESET ROLE;
