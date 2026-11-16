-- Issued higher versions supersede old drafts before a truth exists.
-- Preserve all prior issuances and the original intake implementation.
SET ROLE data_owner;
ALTER FUNCTION eval.import_truth(jsonb,uuid,uuid) RENAME TO _import_truth_issued;
REVOKE ALL ON FUNCTION eval._import_truth_issued(jsonb,uuid,uuid) FROM PUBLIC, review_writer;

CREATE FUNCTION eval.import_truth(document jsonb,actor uuid,workspace uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE bundle jsonb; stale text;
BEGIN
 PERFORM review.actor(actor);
 -- Same lock as registration and original intake: no issuance/intake race.
 PERFORM pg_advisory_xact_lock(727025001);
 SELECT result INTO bundle FROM ops.admin_action
  WHERE action='eval.bundle' AND target_id=document->>'bundle_sha256' AND workspace_id=workspace;
 IF bundle IS NULL OR bundle#>>'{review_bundle,assignee}'<>actor::text THEN
  RAISE EXCEPTION 'unknown bundle or assignment mismatch';
 END IF;
 SELECT d#>>'{payload,data,case_id}' INTO stale
 FROM jsonb_array_elements(bundle#>'{review_bundle,items}') d
 WHERE EXISTS (
  SELECT 1 FROM jsonb_array_elements(document#>'{labels,sessions}') s
   CROSS JOIN LATERAL jsonb_array_elements(s->'labels') l WHERE l->>'item_id'=d->>'item_id'
 ) AND EXISTS (
  SELECT 1 FROM ops.admin_action a
   CROSS JOIN LATERAL jsonb_array_elements(a.result#>'{review_bundle,items}') newer
  WHERE a.action='eval.bundle' AND a.workspace_id=workspace
   AND newer#>>'{payload,data,case_id}'=d#>>'{payload,data,case_id}'
   AND (newer#>>'{payload,data,case_version}')::integer>(d#>>'{payload,data,case_version}')::integer
 ) LIMIT 1;
 IF stale IS NOT NULL THEN
  RAISE EXCEPTION 'superseded case version: %; use the latest issued page',stale;
 END IF;
 RETURN eval._import_truth_issued(document,actor,workspace);
END $$;
REVOKE ALL ON FUNCTION eval.import_truth(jsonb,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.import_truth(jsonb,uuid,uuid) TO review_writer;
RESET ROLE;
