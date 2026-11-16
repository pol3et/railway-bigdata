-- BG: capture receipts are mutable only through leased acquisition functions.
SET ROLE data_owner;
CREATE TABLE acq.stats_input_group (
 id uuid PRIMARY KEY DEFAULT uuidv7(),
 workspace_id uuid NOT NULL REFERENCES app.workspace(id),
 source_id uuid NOT NULL REFERENCES raw.source(id),
 root_run_id uuid NOT NULL,
 "window" text NOT NULL CHECK (length("window") BETWEEN 1 AND 120),
 dataset text NOT NULL CHECK (dataset IN ('rail_pa_total','rail_pa_quartal','rail_go_total','sza0016')),
 spec_digest text NOT NULL CHECK (spec_digest ~ '^[0-9a-f]{64}$'),
 data_fetch_id uuid REFERENCES raw.fetch(id),
 toc_fetch_id uuid REFERENCES raw.fetch(id),
 structure_fetch_id uuid REFERENCES raw.fetch(id),
 input_manifest_sha text REFERENCES raw.manifest(sha256),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 sealed_at timestamptz,
 FOREIGN KEY (workspace_id,root_run_id) REFERENCES ops.run(workspace_id,id),
 UNIQUE(workspace_id,source_id,"window",dataset),
 CHECK ((input_manifest_sha IS NULL)=(sealed_at IS NULL)),
 CHECK (sealed_at IS NULL OR (data_fetch_id IS NOT NULL AND
   (dataset='sza0016' OR (toc_fetch_id IS NOT NULL AND structure_fetch_id IS NOT NULL))))
);

CREATE FUNCTION acq._stats_group_run(p_run uuid,p_worker text) RETURNS ops.run
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE r ops.run;
BEGIN
 SELECT * INTO r FROM ops.run WHERE id=p_run FOR UPDATE;
 IF r.id IS NULL OR r.status<>'running' OR r.lease_owner IS DISTINCT FROM p_worker
 OR r.lease_expires_at IS NULL OR r.lease_expires_at<=clock_timestamp() OR r.cancel_requested
 OR EXISTS(SELECT FROM ops.run WHERE id=r.root_run_id AND cancel_requested) THEN
  RAISE EXCEPTION 'GROUP_LEASE_LOST' USING ERRCODE='23514';
 END IF;
 IF r.processor_key NOT IN ('acq.discover@1','acq.fetch@1') OR r.queue_key='flow'
 OR coalesce(r.payload->>'window','')='' OR length(r.payload->>'window')>120 THEN
  RAISE EXCEPTION 'GROUP_IDENTITY_MISMATCH' USING ERRCODE='23514';
 END IF;
 RETURN r;
END $$;

CREATE FUNCTION acq._stats_group_root(p_current uuid,p_original uuid,p_workspace uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH RECURSIVE ancestry AS (
 SELECT id,retry_of_run_id,workspace_id,ARRAY[id] AS seen FROM ops.run
 WHERE id=p_current AND workspace_id=p_workspace
 UNION ALL
 SELECT r.id,r.retry_of_run_id,r.workspace_id,a.seen||r.id FROM ancestry a
 JOIN ops.run r ON r.id=a.retry_of_run_id AND r.workspace_id=a.workspace_id
 WHERE NOT r.id=ANY(a.seen) AND EXISTS(SELECT FROM ops.admin_action audit
 WHERE audit.workspace_id=a.workspace_id AND audit.action='retry_run'
 AND audit.target_id=r.id::text AND audit.result->>'run_id'=a.id::text)
 ) SELECT EXISTS(SELECT FROM ancestry WHERE id=p_original)
$$;

CREATE FUNCTION acq.open_stats_group(run_id uuid,worker text,dataset text,spec_digest text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r ops.run; g acq.stats_input_group; source_key text;
BEGIN
 r:=acq._stats_group_run(run_id,worker);
 SELECT s.source_key INTO source_key FROM raw.source s WHERE s.id=(r.payload->>'source_id')::uuid;
 IF r.processor_key<>'acq.discover@1' OR spec_digest IS NULL OR spec_digest !~ '^[0-9a-f]{64}$'
 OR dataset IS NULL OR NOT ((source_key='eurostat-statistics' AND dataset IN ('rail_pa_total','rail_pa_quartal','rail_go_total'))
 OR (source_key='ksh-statistics' AND dataset='sza0016')) OR source_key IS NULL THEN
  RAISE EXCEPTION 'GROUP_SPEC_INVALID' USING ERRCODE='23514';
 END IF;
 INSERT INTO acq.stats_input_group(workspace_id,source_id,root_run_id,"window",dataset,spec_digest)
 VALUES(r.workspace_id,(r.payload->>'source_id')::uuid,r.root_run_id,r.payload->>'window',dataset,spec_digest)
 ON CONFLICT DO NOTHING;
 -- A separate statement sees the winner of a concurrent insert at Read Committed.
 SELECT * INTO STRICT g FROM acq.stats_input_group x WHERE x.workspace_id=r.workspace_id
 AND x.source_id=(r.payload->>'source_id')::uuid AND x.window=r.payload->>'window'
 AND x.dataset=open_stats_group.dataset FOR UPDATE;
 IF g.spec_digest<>spec_digest THEN RAISE EXCEPTION 'GROUP_SPEC_CHANGED' USING ERRCODE='23514'; END IF;
 IF NOT acq._stats_group_root(r.root_run_id,g.root_run_id,r.workspace_id) THEN
  RAISE EXCEPTION 'GROUP_IDENTITY_MISMATCH' USING ERRCODE='23514'; END IF;
 RETURN g.id;
END $$;

CREATE FUNCTION acq.add_stats_group_capture(group_id uuid,run_id uuid,worker text,fetch_id uuid)
RETURNS acq.stats_input_group LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r ops.run; g acq.stats_input_group; f raw.fetch; slot text; prior uuid;
BEGIN
 r:=acq._stats_group_run(run_id,worker);
 SELECT * INTO g FROM acq.stats_input_group WHERE id=group_id FOR UPDATE;
 SELECT * INTO f FROM raw.fetch WHERE id=fetch_id;
 IF g.id IS NULL OR f.id IS NULL OR r.processor_key<>'acq.fetch@1'
 OR g.workspace_id<>r.workspace_id OR g.source_id IS DISTINCT FROM (r.payload->>'source_id')::uuid
 OR g.window IS DISTINCT FROM r.payload->>'window'
 OR NOT acq._stats_group_root(r.root_run_id,g.root_run_id,r.workspace_id)
 OR f.run_id IS DISTINCT FROM r.id OR f.source_id<>g.source_id OR f.artifact_sha IS NULL OR f.outcome='failed'
 OR f.request_key IS DISTINCT FROM r.payload#>>'{item,item_key}'
 OR split_part(f.requested_uri,'?',1) IS DISTINCT FROM split_part(r.payload#>>'{item,url}','?',1)
 OR f.request IS DISTINCT FROM jsonb_build_object('method',r.payload#>>'{item,method}','params',r.payload#>'{item,params}') THEN
  RAISE EXCEPTION 'GROUP_IDENTITY_MISMATCH' USING ERRCODE='23514'; END IF;
 slot:=CASE WHEN f.request_key=g.dataset||':data' THEN 'data'
 WHEN g.dataset<>'sza0016' AND f.request_key='eurostat:toc' THEN 'toc'
 WHEN g.dataset<>'sza0016' AND f.request_key=g.dataset||':structure' THEN 'structure' END;
 IF slot IS NULL THEN RAISE EXCEPTION 'GROUP_IDENTITY_MISMATCH' USING ERRCODE='23514'; END IF;
 prior:=CASE slot WHEN 'data' THEN g.data_fetch_id WHEN 'toc' THEN g.toc_fetch_id ELSE g.structure_fetch_id END;
 IF prior=fetch_id THEN RETURN g; END IF;
 IF prior IS NOT NULL OR g.sealed_at IS NOT NULL THEN
  RAISE EXCEPTION 'GROUP_CAPTURE_CONFLICT' USING ERRCODE='23514'; END IF;
 UPDATE acq.stats_input_group SET
 data_fetch_id=CASE WHEN slot='data' THEN fetch_id ELSE data_fetch_id END,
 toc_fetch_id=CASE WHEN slot='toc' THEN fetch_id ELSE toc_fetch_id END,
 structure_fetch_id=CASE WHEN slot='structure' THEN fetch_id ELSE structure_fetch_id END
 WHERE id=group_id RETURNING * INTO g;
 RETURN g;
END $$;

CREATE FUNCTION acq.seal_stats_group(group_id uuid,run_id uuid,worker text,input_sha text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r ops.run; g acq.stats_input_group; body jsonb; expected jsonb; actual jsonb;
BEGIN
 r:=acq._stats_group_run(run_id,worker);
 SELECT * INTO g FROM acq.stats_input_group WHERE id=group_id FOR UPDATE;
 IF g.id IS NULL OR r.processor_key<>'acq.fetch@1' OR g.workspace_id<>r.workspace_id
 OR g.source_id IS DISTINCT FROM (r.payload->>'source_id')::uuid OR g.window IS DISTINCT FROM r.payload->>'window'
 OR NOT acq._stats_group_root(r.root_run_id,g.root_run_id,r.workspace_id)
 OR NOT EXISTS(SELECT FROM raw.fetch captured WHERE captured.run_id=r.id AND captured.id IN (g.data_fetch_id,g.toc_fetch_id,g.structure_fetch_id)) THEN
  RAISE EXCEPTION 'GROUP_IDENTITY_MISMATCH' USING ERRCODE='23514'; END IF;
 IF g.sealed_at IS NOT NULL THEN
  IF g.input_manifest_sha=input_sha THEN RETURN; END IF;
  RAISE EXCEPTION 'GROUP_CAPTURE_CONFLICT' USING ERRCODE='23514'; END IF;
 IF g.data_fetch_id IS NULL OR (g.dataset<>'sza0016' AND (g.toc_fetch_id IS NULL OR g.structure_fetch_id IS NULL)) THEN
  RAISE EXCEPTION 'GROUP_INPUT_MISSING' USING ERRCODE='23514'; END IF;
 SELECT m.body INTO body FROM raw.manifest m WHERE sha256=input_sha AND kind='input_manifest';
 SELECT jsonb_agg(v ORDER BY v::text) INTO expected FROM (
 SELECT DISTINCT jsonb_build_object('sha256',f.artifact_sha,'role',s.role,'version','sha256:'||f.artifact_sha,'member_path',NULL) v
 FROM (VALUES (g.data_fetch_id,'data'),(g.toc_fetch_id,'structure'),(g.structure_fetch_id,'structure'),(g.structure_fetch_id,'codes')) s(id,role)
 JOIN raw.fetch f ON f.id=s.id) q;
 SELECT jsonb_agg(v ORDER BY v::text) INTO actual FROM jsonb_array_elements(body->'inputs') v;
 IF body IS NULL OR actual IS DISTINCT FROM expected OR body->'parent_manifests'<>'[]'::jsonb
 OR body#>>'{recipe,processor_key}' IS DISTINCT FROM 'acq.stats_parse@1'
 OR body#>>'{recipe,processor_version}' IS DISTINCT FROM '1'
 OR body#>>'{recipe,settings,dataset}' IS DISTINCT FROM g.dataset
 OR body#>>'{recipe,settings,source_id}' IS DISTINCT FROM g.source_id::text
 OR body#>>'{recipe,settings,spec_digest}' IS DISTINCT FROM g.spec_digest
 OR body#>>'{recipe,settings,grouping_policy}' IS DISTINCT FROM 'statistics-group/1'
 OR coalesce(body#>>'{recipe,settings,base_config_digest}','') !~ '^[0-9a-f]{64}$'
 OR body#>'{recipe,pages}'<>'[]'::jsonb OR body#>'{recipe,models}'<>'[]'::jsonb THEN
  RAISE EXCEPTION 'GROUP_MANIFEST_MISMATCH' USING ERRCODE='23514'; END IF;
 UPDATE acq.stats_input_group SET input_manifest_sha=input_sha,sealed_at=clock_timestamp() WHERE id=group_id;
END $$;

REVOKE ALL ON FUNCTION acq._stats_group_run(uuid,text),acq._stats_group_root(uuid,uuid,uuid),
 acq.open_stats_group(uuid,text,text,text),acq.add_stats_group_capture(uuid,uuid,text,uuid),
 acq.seal_stats_group(uuid,uuid,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION acq.open_stats_group(uuid,text,text,text),
 acq.add_stats_group_capture(uuid,uuid,text,uuid),acq.seal_stats_group(uuid,uuid,text,text) TO acq_writer;
GRANT SELECT(payload) ON ops.run TO acq_writer;
GRANT SELECT ON acq.stats_input_group TO acq_writer,view_owner,admin_ro;
RESET ROLE;
SET ROLE view_owner;
CREATE VIEW admin.v_stats_input_groups WITH(security_barrier=true) AS
 SELECT g.*,array_remove(ARRAY[CASE WHEN data_fetch_id IS NULL THEN 'data' END,
 CASE WHEN dataset<>'sza0016' AND toc_fetch_id IS NULL THEN 'toc' END,
 CASE WHEN dataset<>'sza0016' AND structure_fetch_id IS NULL THEN 'structure/codes' END],NULL) AS missing_roles,
 CASE WHEN sealed_at IS NULL THEN 'pending' WHEN EXISTS(SELECT FROM core.reading rd
 WHERE rd.input_manifest_sha=g.input_manifest_sha AND rd.status='published' AND rd.role='primary')
 THEN 'published' ELSE 'awaiting_parse' END AS publication_state FROM acq.stats_input_group g;
GRANT SELECT ON admin.v_stats_input_groups TO admin_ro;
RESET ROLE;
