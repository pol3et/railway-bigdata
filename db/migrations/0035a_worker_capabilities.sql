-- Composition capabilities. Only the deployment host provisions login membership.
DO $$ DECLARE name text; BEGIN
 FOREACH name IN ARRAY ARRAY['rail_worker_acq','rail_worker_doc','rail_worker_review','rail_fetch_host'] LOOP
  IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname=name) THEN
   EXECUTE format('CREATE ROLE %I NOLOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',name);
  END IF;
 END LOOP;
END $$;
GRANT job_runner,acq_writer TO rail_worker_acq WITH INHERIT TRUE;
GRANT job_runner,doc_writer TO rail_worker_doc WITH INHERIT TRUE;
GRANT job_runner,review_writer TO rail_worker_review WITH INHERIT TRUE;
GRANT job_runner TO rail_fetch_host WITH INHERIT TRUE;
GRANT USAGE ON SCHEMA raw TO rail_worker_review;
GRANT SELECT ON raw.artifact TO rail_worker_review;
GRANT EXECUTE ON FUNCTION raw.storage_lock(text),raw.storage_audit(text,text,jsonb,jsonb,jsonb,text) TO rail_worker_review;
GRANT SELECT(reuse_class) ON raw.source TO acq_writer;
GRANT SELECT(first_fetch_id,captured_at,scope) ON core.edition TO acq_writer;
GRANT USAGE ON SCHEMA raw,acq,app,doc,core TO rail_fetch_host;
GRANT SELECT ON acq.link_ref,acq.fetch_request TO rail_fetch_host;
GRANT INSERT(request_id,link_id,reason,workspace_id,conversation_id,requested_by_kind,requested_by_user_id,root_run_id,refusal_code) ON acq.fetch_request TO rail_fetch_host;
GRANT SELECT(id,platform_role,status) ON app.user_account TO rail_fetch_host;
GRANT SELECT(source_id,sha256) ON raw.artifact TO rail_fetch_host;
GRANT SELECT(id,source_key,reuse_class) ON raw.source TO rail_fetch_host;
GRANT INSERT(source_key,publisher_label,kind,home_url,reuse_class) ON raw.source TO rail_fetch_host;
GRANT SELECT(id,edition_id,artifact_sha,retention,display,rights_case) ON doc.document TO rail_fetch_host;
GRANT SELECT(id,edition_id,role,status,published_at) ON core.reading TO rail_fetch_host;
GRANT SELECT(reading_id,status,instruction_like_text) ON doc.parse_run TO rail_fetch_host;

-- Metadata-only readiness: the fetch host never receives passage text access.
CREATE FUNCTION doc.has_readable_passages(reading_id uuid, document_id uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS (
  SELECT FROM doc.passage p JOIN core.reading r ON r.id=p.reading_id
  WHERE p.reading_id=$1 AND p.document_id=$2
    AND r.role='primary' AND r.status='published' AND p.text ~ '[^[:space:]]'
 )
$$;
REVOKE ALL ON FUNCTION doc.has_readable_passages(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION doc.has_readable_passages(uuid,uuid) TO rail_fetch_host;
