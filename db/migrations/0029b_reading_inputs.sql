-- EI: mandatory lineage on the sole terminal publication transition.
SET ROLE data_owner;
ALTER TABLE core.reading ADD COLUMN input_manifest_sha text REFERENCES raw.manifest(sha256) ON DELETE RESTRICT;
CREATE OR REPLACE FUNCTION core.guard_reading_update() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE pin text;
BEGIN
 IF current_user<>'data_owner' THEN RAISE EXCEPTION 'Reading updates require the lifecycle writer' USING ERRCODE='42501'; END IF;
 IF TG_LEVEL='STATEMENT' THEN RETURN NULL; END IF;
 IF OLD.status='published' AND OLD.input_manifest_sha IS NULL AND NEW.input_manifest_sha IS NOT NULL
 AND current_setting('railway.attaching_inputs',true)=OLD.id::text
 AND (to_jsonb(OLD)-'input_manifest_sha')=(to_jsonb(NEW)-'input_manifest_sha')
 AND (core._actor() IN ('admin_ops','migrator','data_owner') OR EXISTS(SELECT FROM pg_roles WHERE rolname=core._actor() AND rolsuper)) THEN
  RETURN NEW;
 END IF;
 IF OLD.status<>'running' OR NEW.status NOT IN ('published','failed','abandoned')
 OR (to_jsonb(OLD)-ARRAY['status','finished_at','published_at','supersedes_reading_id','counters','input_manifest_sha'])
 IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['status','finished_at','published_at','supersedes_reading_id','counters','input_manifest_sha'])
 OR NEW.finished_at IS NULL THEN RAISE EXCEPTION 'Invalid reading lifecycle transition' USING ERRCODE='55000'; END IF;
 IF NEW.status='published' THEN
  pin:=current_setting('railway.input_manifest_sha',true);
  IF NOT EXISTS(SELECT FROM raw.manifest m JOIN raw.artifact a ON a.sha256=m.sha256
   LEFT JOIN core.edition e ON e.id=NEW.edition_id LEFT JOIN core.dataset d ON d.id=e.dataset_id
   WHERE m.sha256=pin AND m.kind='input_manifest' AND (a.source_id=d.source_id OR NEW.edition_id IS NULL)
   AND m.body#>>'{recipe,processor_key}'=NEW.processor_key AND m.body#>>'{recipe,processor_version}'=NEW.processor_version) THEN
   RAISE EXCEPTION 'INPUT_MANIFEST_REQUIRED: source and recipe must match reading' USING ERRCODE='23514'; END IF;
  IF NEW.edition_id IS NOT NULL AND NOT EXISTS(SELECT FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id
   JOIN raw.manifest m ON m.sha256=pin CROSS JOIN LATERAL jsonb_array_elements(m.body->'inputs') i
   WHERE e.id=NEW.edition_id AND i->>'sha256'=f.artifact_sha AND i->>'role'='data') THEN
   RAISE EXCEPTION 'INPUT_MANIFEST must include the edition capture as data' USING ERRCODE='23514'; END IF;
  NEW.input_manifest_sha:=pin;
 ELSIF NEW.input_manifest_sha IS DISTINCT FROM OLD.input_manifest_sha THEN
  RAISE EXCEPTION 'Invalid input manifest transition' USING ERRCODE='55000';
 END IF;
 RETURN NEW;
END $$;
ALTER FUNCTION core.publish_reading_json(uuid,json) RENAME TO _publish_before_inputs;
REVOKE ALL ON FUNCTION core._publish_before_inputs(uuid,json) FROM PUBLIC,acq_writer,doc_writer;
CREATE FUNCTION core.publish_reading_json(reading_id uuid,rows json) RETURNS core.reading
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE clean json; pin text; previous text; result core.reading;
BEGIN
 PERFORM core._require_writer();
 PERFORM raw.manifest_write_lock();
 IF rows IS NULL OR json_typeof(rows)<>'object' OR NOT rows::text IS JSON OBJECT WITH UNIQUE KEYS THEN
  RAISE EXCEPTION 'Invalid publication envelope' USING ERRCODE='22023'; END IF;
 pin:=rows->>'input_manifest_sha';
 IF pin IS NULL OR NOT EXISTS(SELECT FROM raw.manifest WHERE sha256=pin AND kind='input_manifest') THEN
  RAISE EXCEPTION 'INPUT_MANIFEST_REQUIRED' USING ERRCODE='23514'; END IF;
 IF EXISTS(WITH RECURSIVE closure(sha) AS (
  SELECT pin UNION SELECT dep FROM closure c JOIN raw.manifest m ON m.sha256=c.sha
   CROSS JOIN LATERAL raw.manifest_dependencies(m.kind,m.body) dep)
  SELECT FROM closure c LEFT JOIN admin.v_storage s ON s.sha256=c.sha WHERE s.sha256 IS NULL OR s.state<>'present') THEN
  RAISE EXCEPTION 'INPUT_MANIFEST dependency unavailable' USING ERRCODE='23514'; END IF;
 -- Preserve JSON transport: never turn the potentially >256 MiB envelope into JSONB.
 SELECT coalesce(json_object_agg(key,value),'{}'::json) INTO clean FROM json_each(rows) WHERE key<>'input_manifest_sha';
 previous:=current_setting('railway.input_manifest_sha',true);
 PERFORM set_config('railway.input_manifest_sha',pin,true);
 result:=core._publish_before_inputs(reading_id,clean);
 PERFORM set_config('railway.input_manifest_sha',coalesce(previous,''),true);
 RETURN result;
END $$;
CREATE OR REPLACE FUNCTION core.publish_reading(reading_id uuid,rows jsonb DEFAULT '{}') RETURNS core.reading
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ SELECT core.publish_reading_json(reading_id,rows::json) $$;
REVOKE ALL ON FUNCTION core.publish_reading_json(uuid,json) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core.publish_reading_json(uuid,json) TO acq_writer,doc_writer;
RESET ROLE;

SET ROLE data_owner;
CREATE FUNCTION core.attach_legacy_inputs(c jsonb,reading_id uuid,sha text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rd core.reading; m raw.manifest; previous text;
BEGIN
 IF core._actor() NOT IN ('admin_ops','migrator','data_owner') AND NOT EXISTS(SELECT FROM pg_roles WHERE rolname=core._actor() AND rolsuper) THEN
  RAISE EXCEPTION 'Administrative input attachment required' USING ERRCODE='42501'; END IF;
 IF coalesce(btrim(c->>'reason'),'')='' THEN RAISE EXCEPTION 'Attachment requires an audit reason'; END IF;
 LOCK TABLE raw.artifact,raw.evidence,doc.document,doc.page,doc.parse_run,core.reading,raw.manifest IN ROW EXCLUSIVE MODE;
 SELECT * INTO STRICT rd FROM core.reading WHERE id=reading_id FOR UPDATE;
 SELECT * INTO m FROM raw.manifest WHERE sha256=sha AND kind='input_manifest';
 IF rd.status<>'published' OR rd.input_manifest_sha IS NOT NULL OR m.sha256 IS NULL
 OR m.body#>>'{recipe,processor_key}'<>rd.processor_key OR m.body#>>'{recipe,processor_version}'<>rd.processor_version THEN
  RAISE EXCEPTION 'Only a proven null-to-input attachment is permitted' USING ERRCODE='23514'; END IF;
 IF rd.edition_id IS NOT NULL AND NOT EXISTS(SELECT FROM core.edition e JOIN core.dataset ds ON ds.id=e.dataset_id
  JOIN raw.artifact a ON a.source_id=ds.source_id WHERE e.id=rd.edition_id AND a.sha256=sha) THEN RAISE EXCEPTION 'Input source mismatch'; END IF;
 IF rd.edition_id IS NOT NULL AND NOT EXISTS(SELECT FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id
  CROSS JOIN LATERAL jsonb_array_elements(m.body->'inputs') i WHERE e.id=rd.edition_id AND i->>'sha256'=f.artifact_sha AND i->>'role'='data') THEN
  RAISE EXCEPTION 'INPUT_MANIFEST must include the edition capture as data' USING ERRCODE='23514'; END IF;
 previous:=current_setting('railway.attaching_inputs',true);
 PERFORM set_config('railway.attaching_inputs',rd.id::text,true);
 UPDATE core.reading SET input_manifest_sha=sha WHERE id=rd.id;
 PERFORM set_config('railway.attaching_inputs',coalesce(previous,''),true);
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,reason,result)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'reading.attach_inputs','reading',rd.id::text,uuidv7(),
 jsonb_build_object('input_manifest_sha',sha),c->>'reason','{"attached":true}');
END $$;
REVOKE ALL ON FUNCTION core.attach_legacy_inputs(jsonb,uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core.attach_legacy_inputs(jsonb,uuid,text) TO admin_ops;
RESET ROLE;
