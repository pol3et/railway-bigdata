-- TC / K8: one immutable, bounded identity fence per task.
SET ROLE view_owner;
GRANT USAGE,CREATE ON SCHEMA agent_v TO data_owner;
GRANT SELECT ON admin.v_storage TO data_owner;
GRANT EXECUTE ON FUNCTION agent_v.catalog_entries_at(timestamptz),agent_v.bindings_at(timestamptz),
 agent_v.observation_occurrences(timestamptz,timestamptz) TO data_owner;
SET ROLE data_owner;
CREATE TABLE serve.evidence_manifest (
 workspace_id uuid NOT NULL,
 conversation_id uuid NOT NULL,
 task_id uuid NOT NULL,
 agent_run_id uuid NOT NULL,
 sha text NOT NULL CHECK(sha ~ '^[0-9a-f]{64}$'),
 body jsonb NOT NULL CHECK(jsonb_typeof(body)='object'),
 PRIMARY KEY(workspace_id,conversation_id,task_id),
 UNIQUE(workspace_id,conversation_id,task_id,sha),
 UNIQUE(workspace_id,conversation_id,agent_run_id,sha),
 FOREIGN KEY(workspace_id,conversation_id,agent_run_id) REFERENCES conv.agent_run(workspace_id,conversation_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(workspace_id,agent_run_id,task_id) REFERENCES conv.agent_run(workspace_id,id,task_id) ON DELETE RESTRICT
);
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON serve.evidence_manifest
 FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
CREATE CONSTRAINT TRIGGER live_manifest_commit AFTER INSERT ON serve.evidence_manifest
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION conv._live_commit_guard();
ALTER TABLE serve.derived_result ADD COLUMN evidence_manifest_sha text;
ALTER TABLE serve.derived_result ADD CONSTRAINT result_evidence_manifest_fk
 FOREIGN KEY(workspace_id,conversation_id,agent_run_id,evidence_manifest_sha)
 REFERENCES serve.evidence_manifest(workspace_id,conversation_id,agent_run_id,sha) ON DELETE RESTRICT;
GRANT SELECT ON serve.evidence_manifest TO view_owner,admin_ro;

CREATE FUNCTION serve._capability(capability text) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE actor text:=core._actor();
BEGIN
 IF actor NOT IN ('data_owner','migrator') AND NOT EXISTS(SELECT FROM pg_roles WHERE rolname=actor AND rolsuper)
 AND NOT pg_has_role(actor,capability,'USAGE') THEN
  RAISE EXCEPTION 'reader/writer capability refused' USING ERRCODE='42501';
 END IF;
END $$;

CREATE FUNCTION serve._canonical_manifest(val jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 IF jsonb_typeof(val)='array' THEN
  SELECT coalesce(jsonb_agg(v ORDER BY v::text),'[]') INTO result FROM
   (SELECT serve._canonical_manifest(x) v FROM jsonb_array_elements(val) x) q;
 ELSIF jsonb_typeof(val)='object' THEN
  SELECT coalesce(jsonb_object_agg(k,serve._canonical_manifest(v)),'{}') INTO result FROM jsonb_each(val) e(k,v);
 ELSE result:=val; END IF;
 RETURN result;
END $$;
CREATE FUNCTION serve._manifest_entries(val jsonb) RETURNS bigint
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE result bigint;
BEGIN
 IF jsonb_typeof(val)='array' THEN
  SELECT jsonb_array_length(val)+coalesce(sum(serve._manifest_entries(x)),0) INTO result FROM jsonb_array_elements(val) x;
 ELSIF jsonb_typeof(val)='object' THEN
  SELECT coalesce(sum(serve._manifest_entries(v)),0) INTO result FROM jsonb_each(val) e(k,v);
 ELSE result:=0; END IF;
 RETURN result;
END $$;

-- These private collectors run under the caller's short snapshot. Public
-- dispatch below enforces the corresponding family capability first.
CREATE FUNCTION serve._manifest_candidates(family text,source_asof timestamptz,system_asof timestamptz) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; rds uuid[]; recs uuid[]; caps jsonb; reps jsonb; cat jsonb;
BEGIN
 IF family='catalogue' THEN
  SELECT jsonb_build_object(
   'metrics',(SELECT coalesce(jsonb_agg(id),'[]') FROM agent_v.catalog_entries_at(system_asof)),
   'bindings',(SELECT coalesce(jsonb_agg(id),'[]') FROM agent_v.bindings_at(system_asof)),
   'semantics',(SELECT coalesce(jsonb_agg(DISTINCT semantics_id),'[]') FROM agent_v.bindings_at(system_asof)),
   'policies',(SELECT coalesce(jsonb_agg(id),'[]') FROM catalog.preference_policy WHERE recorded_at<=system_asof),
   'rules',(SELECT coalesce(jsonb_agg(jsonb_build_object('policy_id',r.policy_id,'ordinal',r.ordinal)),'[]')
      FROM catalog.preference_rule r JOIN catalog.preference_policy p ON p.id=r.policy_id WHERE p.recorded_at<=system_asof),
   'terms',(SELECT coalesce(jsonb_agg(id),'[]') FROM catalog.term WHERE status='accepted' AND recorded_at<=system_asof),
   'series',(SELECT coalesce(jsonb_agg(id),'[]') FROM stats.series WHERE created_at<=system_asof)
  ) INTO cat;
  result:=jsonb_build_object('catalogue',cat);
 ELSIF family IN ('statistics','records') THEN
  IF family='statistics' THEN
   SELECT coalesce(jsonb_agg(to_jsonb(o)),'[]'),coalesce(array_agg(o.record_id),'{}'),coalesce(array_agg(DISTINCT o.reading_id),'{}')
   INTO caps,recs,rds FROM agent_v.observation_occurrences(source_asof,system_asof) o;
  ELSE
   SELECT coalesce(jsonb_agg(jsonb_build_object('record_id',r.id,'reading_id',r.reading_id,'fetch_id',oc.fetch_id)),'[]'),
    coalesce(array_agg(r.id),'{}'),coalesce(array_agg(DISTINCT r.reading_id),'{}') INTO caps,recs,rds
   FROM core.records_at(source_asof,system_asof) r JOIN core.reading rd ON rd.id=r.reading_id
   JOIN LATERAL(SELECT o.fetch_id FROM core._occurrences(source_asof,system_asof) o WHERE o.edition_id=rd.edition_id
    ORDER BY o.source_time DESC,o.captured_at DESC,o.fetch_id DESC LIMIT 1) oc ON true;
  END IF;
  SELECT jsonb_build_object('records',to_jsonb(recs),'evidence',coalesce(jsonb_agg(DISTINCT ev),'[]')) INTO reps FROM (
   SELECT r.evidence_id ev FROM core.record r WHERE r.id=ANY(recs) AND family='records'
   UNION SELECT m.evidence_id FROM stats.edition_observation m
    JOIN jsonb_to_recordset(caps) c(record_id uuid,reading_id uuid) ON c.reading_id=m.reading_id AND c.record_id=m.observation_id
    WHERE family='statistics') q;
  result:=jsonb_build_object('readings',to_jsonb(rds),'captures',caps,'representations',reps);
 ELSIF family='documents' THEN
  SELECT coalesce(array_agg(DISTINCT rd.id),'{}') INTO rds FROM core.readings_at(system_asof) rd
   JOIN doc.parse_run p ON p.reading_id=rd.id JOIN core._occurrences(source_asof,system_asof) o ON o.edition_id=rd.edition_id;
  SELECT jsonb_build_object(
   'documents',(SELECT coalesce(jsonb_agg(DISTINCT d.id),'[]') FROM doc.document d JOIN core.reading r ON r.edition_id=d.edition_id WHERE r.id=ANY(rds)),
   'passages',(SELECT coalesce(jsonb_agg(id),'[]') FROM doc.passage WHERE reading_id=ANY(rds)),
   'pages',(SELECT coalesce(jsonb_agg(jsonb_build_object('reading_id',reading_id,'page_no',page_no)),'[]') FROM doc.page WHERE reading_id=ANY(rds)),
   'tables',(SELECT coalesce(jsonb_agg(id),'[]') FROM doc.doc_table WHERE reading_id=ANY(rds)),
   'cells',(SELECT coalesce(jsonb_agg(jsonb_build_object('table_id',c.table_id,'r',c.r,'c',c.c)),'[]') FROM doc.table_cell c JOIN doc.doc_table t ON t.id=c.table_id WHERE t.reading_id=ANY(rds)),
   'chunks',(SELECT coalesce(jsonb_agg(id),'[]') FROM doc.chunk WHERE reading_id=ANY(rds)),
   'chunk_passages',(SELECT coalesce(jsonb_agg(jsonb_build_object('chunk_id',cp.chunk_id,'passage_id',cp.passage_id)),'[]') FROM doc.chunk_passage cp JOIN doc.chunk c ON c.id=cp.chunk_id WHERE c.reading_id=ANY(rds)),
   'embeddings',(SELECT coalesce(jsonb_agg(jsonb_build_object('chunk_id',e.chunk_id,'model',e.model,'model_revision',e.model_revision)),'[]') FROM doc.chunk_embedding e JOIN doc.chunk c ON c.id=e.chunk_id WHERE c.reading_id=ANY(rds) AND e.state='ready'),
   'evidence',(SELECT coalesce(jsonb_agg(DISTINCT id),'[]') FROM (
     SELECT evidence_id id FROM doc.passage WHERE reading_id=ANY(rds)
     UNION SELECT c.evidence_id FROM doc.table_cell c JOIN doc.doc_table t ON t.id=c.table_id WHERE t.reading_id=ANY(rds) AND c.evidence_id IS NOT NULL) ev)
  ) INTO reps;
  result:=jsonb_build_object('readings',to_jsonb(rds),'representations',reps);
 ELSIF family='decisions' THEN
  SELECT jsonb_build_object('decisions',coalesce(jsonb_agg(s.decision_id),'[]')) INTO result
  FROM fact.link_status_at(system_asof) s JOIN core.records_at(source_asof,system_asof,'assertion') r ON r.id=s.assertion_id
  WHERE s.decision_id IS NOT NULL;
 ELSE RAISE EXCEPTION 'unknown manifest family' USING ERRCODE='22023'; END IF;
 IF octet_length(result::text)>8388608 OR serve._manifest_entries(result)>100000 THEN
  RAISE EXCEPTION 'manifest candidate bound exceeded' USING ERRCODE='54000';
 END IF;
 RETURN serve._canonical_manifest(result);
END $$;
CREATE FUNCTION agent_v.manifest_candidates(family text,source_asof timestamptz,system_asof timestamptz) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM serve._capability(CASE family WHEN 'catalogue' THEN 'rail_catalog_reader' WHEN 'statistics' THEN 'rail_stats_reader'
 WHEN 'records' THEN 'rail_record_reader' WHEN 'decisions' THEN 'rail_record_reader' WHEN 'documents' THEN 'rail_document_reader'
 ELSE 'rail_document_reader' END);
 RETURN serve._manifest_candidates(family,source_asof,system_asof);
END $$;

CREATE FUNCTION serve._manifest(c jsonb,sha text) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE m serve.evidence_manifest;
BEGIN
 PERFORM serve._context(c);
 SELECT * INTO m FROM serve.evidence_manifest em WHERE em.workspace_id=(c->>'workspace_id')::uuid
 AND em.conversation_id=(c->>'conversation_id')::uuid AND em.sha=_manifest.sha
 AND ((em.task_id=(c->>'task_id')::uuid AND em.agent_run_id=(c->>'agent_run_id')::uuid)
 OR (c->>'origin' IN ('control','undo') AND c->>'task_id' IS NULL AND c->>'agent_run_id' IS NULL
 AND c->>'tool_call_id' IS NULL AND c->>'turn_id' IS NULL));
 IF m.sha IS NULL OR NOT EXISTS(SELECT FROM conv.conversation WHERE id=m.conversation_id
  AND workspace_id=m.workspace_id AND created_by=(c->>'user_id')::uuid) THEN
  RAISE EXCEPTION 'task manifest refused' USING ERRCODE='42501';
 END IF;
 RETURN m.body;
END $$;

CREATE FUNCTION serve._manifest_subset(selected jsonb,allowed jsonb) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE k text; v jsonb;
BEGIN
 IF jsonb_typeof(selected) IS DISTINCT FROM jsonb_typeof(allowed) THEN
  RAISE EXCEPTION 'invalid manifest shape' USING ERRCODE='22023';
 END IF;
 IF jsonb_typeof(selected)='object' THEN
  IF (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(selected) key) IS DISTINCT FROM
     (SELECT array_agg(key ORDER BY key) FROM jsonb_object_keys(allowed) key) THEN
   RAISE EXCEPTION 'invalid manifest keys' USING ERRCODE='22023';
  END IF;
  FOR k,v IN SELECT * FROM jsonb_each(selected) LOOP PERFORM serve._manifest_subset(v,allowed->k); END LOOP;
 ELSIF jsonb_typeof(selected)='array' THEN
  IF EXISTS(SELECT FROM jsonb_array_elements(selected) x GROUP BY x HAVING count(*)>1)
  OR EXISTS(SELECT FROM jsonb_array_elements(selected) x WHERE NOT EXISTS(SELECT FROM jsonb_array_elements(allowed) a WHERE a=x)) THEN
   RAISE EXCEPTION 'uncommitted or duplicate manifest identity' USING ERRCODE='42501';
  END IF;
 ELSE RAISE EXCEPTION 'invalid manifest section' USING ERRCODE='22023'; END IF;
END $$;

CREATE FUNCTION serve._merge_manifest(left_body jsonb,right_body jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE k text; v jsonb;
BEGIN
 IF jsonb_typeof(right_body)='array' THEN
  SELECT coalesce(jsonb_agg(x ORDER BY x::text),'[]') INTO left_body FROM
   (SELECT DISTINCT value x FROM jsonb_array_elements(coalesce(left_body,'[]')||right_body)) q;
 ELSE
  left_body:=coalesce(left_body,'{}');
  FOR k,v IN SELECT * FROM jsonb_each(right_body) LOOP
   left_body:=jsonb_set(left_body,ARRAY[k],serve._merge_manifest(left_body->k,v));
  END LOOP;
 END IF;
 RETURN left_body;
END $$;

CREATE FUNCTION serve._manifest_closure(body jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE reps jsonb:=body->'representations';
BEGIN
 IF EXISTS(SELECT FROM jsonb_array_elements(body->'captures') x WHERE NOT body->'readings' @> jsonb_build_array(x->'reading_id')
  OR NOT reps->'records' @> jsonb_build_array(x->'record_id'))
 OR EXISTS(SELECT FROM jsonb_array_elements(reps->'records') x WHERE NOT EXISTS(
  SELECT FROM jsonb_array_elements(body->'captures') cap WHERE cap->'record_id'=x))
 OR EXISTS(SELECT FROM doc.passage p WHERE reps->'passages' @> jsonb_build_array(p.id)
  AND (NOT body->'readings' @> jsonb_build_array(p.reading_id) OR NOT reps->'documents' @> jsonb_build_array(p.document_id)
   OR NOT reps->'evidence' @> jsonb_build_array(p.evidence_id)
   OR (p.page_no IS NOT NULL AND NOT reps->'pages' @> jsonb_build_array(jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no)))))
 OR EXISTS(SELECT FROM doc.document d WHERE reps->'documents' @> jsonb_build_array(d.id)
  AND NOT EXISTS(SELECT FROM core.reading rd WHERE rd.edition_id=d.edition_id AND body->'readings' @> jsonb_build_array(rd.id)))
 OR EXISTS(SELECT FROM doc.chunk ch WHERE reps->'chunks' @> jsonb_build_array(ch.id)
  AND (NOT body->'readings' @> jsonb_build_array(ch.reading_id) OR NOT reps->'documents' @> jsonb_build_array(ch.document_id)))
 OR EXISTS(SELECT FROM doc.doc_table t WHERE reps->'tables' @> jsonb_build_array(t.id)
  AND (NOT body->'readings' @> jsonb_build_array(t.reading_id) OR NOT reps->'documents' @> jsonb_build_array(t.document_id)
  OR NOT reps->'passages' @> jsonb_build_array(t.passage_id)))
 OR EXISTS(SELECT FROM jsonb_array_elements(reps->'cells') x WHERE NOT reps->'tables' @> jsonb_build_array(x->'table_id'))
 OR EXISTS(SELECT FROM jsonb_array_elements(reps->'embeddings') x WHERE NOT reps->'chunks' @> jsonb_build_array(x->'chunk_id'))
 OR EXISTS(SELECT FROM jsonb_array_elements(reps->'chunk_passages') x WHERE NOT reps->'chunks' @> jsonb_build_array(x->'chunk_id')
   OR NOT reps->'passages' @> jsonb_build_array(x->'passage_id')) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
END $$;

CREATE FUNCTION serve.register_manifest(c jsonb,body jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE candidate jsonb; allowed jsonb:='{}'; family text; k text; v jsonb; prior serve.evidence_manifest;
 digest text; selection jsonb; result serve.derived_result; previous jsonb; widget serve.widget_version;
BEGIN
 PERFORM serve._capability('rail_result_writer');
 PERFORM serve._context(c);
 PERFORM conv.guard_run(c,NULL);
 PERFORM serve._keys(body,ARRAY['version','source_asof','system_asof','catalogue','readings','captures','decisions','representations','selected_results'],
 ARRAY['version','source_asof','system_asof','catalogue','readings','captures','decisions','representations','selected_results']);
 IF body->'version'<>'2'::jsonb OR c->>'task_id' IS NULL OR c->>'agent_run_id' IS NULL
 OR (body->>'source_asof')::timestamptz IS DISTINCT FROM (c->>'source_asof')::timestamptz
 OR (body->>'system_asof')::timestamptz IS DISTINCT FROM (c->>'system_asof')::timestamptz
 OR jsonb_typeof(body->'selected_results')<>'array' THEN
  RAISE EXCEPTION 'invalid manifest scope/version/times' USING ERRCODE='22023';
 END IF;
 IF octet_length(body::text)>8388608 OR serve._manifest_entries(body)>100000 THEN
  RAISE EXCEPTION 'manifest bound exceeded' USING ERRCODE='54000';
 END IF;
 body:=serve._canonical_manifest(body);
 digest:=serve._digest(body);
 PERFORM pg_advisory_xact_lock(hashtextextended('manifest:'||(c->>'workspace_id')||(c->>'conversation_id')||(c->>'task_id'),0));
 SELECT * INTO prior FROM serve.evidence_manifest WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND task_id=(c->>'task_id')::uuid;
 IF prior.sha IS NOT NULL THEN
  IF prior.sha<>digest OR prior.agent_run_id<>(c->>'agent_run_id')::uuid THEN
   RAISE EXCEPTION 'task manifest is already frozen' USING ERRCODE='42501';
  END IF;
  RETURN digest;
 END IF;
 FOREACH family IN ARRAY ARRAY['catalogue','statistics','records','documents','decisions'] LOOP
  candidate:=serve._manifest_candidates(family,(body->>'source_asof')::timestamptz,(body->>'system_asof')::timestamptz);
  allowed:=serve._merge_manifest(allowed,candidate);
 END LOOP;
 -- An explicitly selected saved result pins its own identity and entire earlier
 -- manifest. Merely being in the same conversation grants no closure.
 FOR selection IN SELECT * FROM jsonb_array_elements(body->'selected_results') LOOP
  PERFORM serve._keys(selection,ARRAY['result_id','manifest_sha','widget_ref'],ARRAY['result_id','manifest_sha']);
  IF NOT selection ? 'widget_ref' THEN RAISE EXCEPTION 'widget_ref required (nullable)' USING ERRCODE='22023'; END IF;
  SELECT * INTO result FROM serve.derived_result WHERE id=(selection->>'result_id')::uuid
   AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid AND revoked_at IS NULL;
  IF result.id IS NULL OR result.evidence_manifest_sha IS DISTINCT FROM selection->>'manifest_sha' THEN
   RAISE EXCEPTION 'selected result manifest refused' USING ERRCODE='42501';
  END IF;
  IF selection->'widget_ref' IS NOT NULL AND selection->'widget_ref'<>'null'::jsonb THEN
   PERFORM serve._keys(selection->'widget_ref',ARRAY['widget_id','version','render_hash'],ARRAY['widget_id','version','render_hash']);
   SELECT * INTO widget FROM serve.widget_version WHERE workspace_id=result.workspace_id
    AND widget_id=(selection#>>'{widget_ref,widget_id}')::uuid AND version=(selection#>>'{widget_ref,version}')::integer
    AND result_id=result.id;
   -- The host verifies render_hash using the compiler for this pinned version.
   -- It is not the widget spec_hash; SQL validates and pins the version/result.
   IF widget.widget_id IS NULL OR coalesce(selection#>>'{widget_ref,render_hash}','') !~ '^[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'selected widget identity refused' USING ERRCODE='42501';
   END IF;
  END IF;
  SELECT DISTINCT m.body INTO STRICT previous FROM serve.evidence_manifest m WHERE m.workspace_id=result.workspace_id
   AND m.conversation_id=result.conversation_id AND m.sha=result.evidence_manifest_sha;
  PERFORM serve._manifest_subset(previous-'version'-'source_asof'-'system_asof'-'selected_results',
   body-'version'-'source_asof'-'system_asof'-'selected_results');
  allowed:=serve._merge_manifest(allowed,previous-'version'-'source_asof'-'system_asof'-'selected_results');
 END LOOP;
 PERFORM serve._manifest_subset(body-'version'-'source_asof'-'system_asof'-'selected_results',allowed);
 PERFORM serve._manifest_closure(body);
 INSERT INTO serve.evidence_manifest VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,
  (c->>'task_id')::uuid,(c->>'agent_run_id')::uuid,digest,body);
 RETURN digest;
END $$;
REVOKE ALL ON FUNCTION agent_v.manifest_candidates(text,timestamptz,timestamptz),serve.register_manifest(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.manifest_candidates(text,timestamptz,timestamptz)
 TO rail_catalog_reader,rail_stats_reader,rail_record_reader,rail_document_reader;
GRANT EXECUTE ON FUNCTION serve.register_manifest(jsonb,jsonb) TO rail_result_writer;
RESET ROLE;
