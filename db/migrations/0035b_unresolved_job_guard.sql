-- Only a terminal G ledger record resolves an admitted model attempt.
SET ROLE data_owner;
CREATE FUNCTION ops.has_unresolved_model_attempt(p_run uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 WITH RECURSIVE ancestry AS (
  SELECT id,retry_of_run_id,workspace_id FROM ops.run WHERE id=p_run
  UNION
  SELECT r.id,r.retry_of_run_id,r.workspace_id FROM ops.run r JOIN ancestry a ON r.id=a.retry_of_run_id
 )
 SELECT EXISTS(
  SELECT FROM ops.admin_action a JOIN ancestry r
    ON a.workspace_id=r.workspace_id AND a.params#>>'{run_ref,run_id}'=r.id::text
  WHERE a.action='model_attempt_started' AND a.result->>'admitted'='true'
    AND NOT EXISTS(SELECT FROM ops.model_call c WHERE c.id=a.request_id AND c.workspace_id=a.workspace_id)
 )
$$;
REVOKE ALL ON FUNCTION ops.has_unresolved_model_attempt(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.has_unresolved_model_attempt(uuid) TO job_runner;
RESET ROLE;
