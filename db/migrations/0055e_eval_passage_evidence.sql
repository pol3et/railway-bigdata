-- Passage evidence is bounded by the immutable corpus hash of an admitted trial.
SET ROLE view_owner;
CREATE FUNCTION agent_v.passage_evidence(c jsonb,corpus_json text,ids uuid[])
RETURNS TABLE(id uuid,selector jsonb,retention text,display text,strength text)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE corpus jsonb; corpus_sha text;
BEGIN
 PERFORM serve._capability('rail_document_reader');
 PERFORM serve._context(c);
 -- Unlike saved-result reads, evaluation reads never accept control/undo scope.
 IF c->>'origin' IS DISTINCT FROM 'chat' OR c->>'agent_run_id' IS NULL
 OR c->>'task_id' IS NULL OR c->>'turn_id' IS NULL OR corpus_json IS NULL
 OR NOT EXISTS(SELECT FROM conv.conversation cv WHERE cv.workspace_id=(c->>'workspace_id')::uuid
  AND cv.id=(c->>'conversation_id')::uuid AND cv.created_by=(c->>'user_id')::uuid) THEN
  RAISE EXCEPTION 'evaluation scope refused' USING ERRCODE='42501';
 END IF;
 -- The host supplies canonical frozen bytes, not a second unvalidated allowlist.
 -- Authenticate them against the already-admitted receipt before parsing members.
 corpus_sha:=encode(sha256(convert_to(corpus_json,'UTF8')),'hex');
 IF NOT EXISTS(SELECT FROM ops.admin_action a
  WHERE a.workspace_id=(c->>'workspace_id')::uuid AND a.actor_user_id=(c->>'user_id')::uuid
   AND a.request_id=(c->>'agent_run_id')::uuid
   AND a.action IN ('eval.trial','eval.development_trial')
   AND a.params->>'run_id'=c->>'agent_run_id' AND a.result->>'admitted'='true'
   AND a.params->>'corpus_sha256'=corpus_sha) THEN
  RAISE EXCEPTION 'evaluation corpus refused' USING ERRCODE='42501';
 END IF;
 corpus:=corpus_json::jsonb;
 RETURN QUERY SELECT e.id,e.selector,e.retention,e.display,
  CASE WHEN e.selector_type='table_cell' AND e.strength IN ('native_verified','text_layer_verified')
   AND NOT EXISTS(SELECT FROM agent_v.table_cells tc WHERE tc.evidence_id=e.id
      AND tc.strength IN ('native_verified','text_layer_verified'))
   THEN 'text_layer_unchecked' ELSE e.strength END
 FROM raw.evidence e JOIN (
  SELECT DISTINCT p.evidence_id FROM agent_v.passages p
  JOIN jsonb_to_recordset(corpus->'entries') member(passage_id uuid,evidence_id uuid,reading_id uuid)
   ON (p.id,p.evidence_id,p.reading_id)=(member.passage_id,member.evidence_id,member.reading_id)
  WHERE p.id=ANY(ids)
 ) visible ON visible.evidence_id=e.id;
END $$;
REVOKE ALL ON FUNCTION agent_v.passage_evidence(jsonb,text,uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.passage_evidence(jsonb,text,uuid[]) TO rail_document_reader;
RESET ROLE;
