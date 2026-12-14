-- Input-only execution revisions retain sealed labels and every prior exposure.
SET ROLE data_owner;
CREATE FUNCTION eval.register_execution_inputs(c jsonb,base_version integer,t jsonb,original jsonb,corpus jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE base jsonb; prior jsonb; receipt jsonb; ident text:=t->>'case_id'; version integer:=(t->>'case_version')::integer;
BEGIN
 PERFORM serve._context(c,false);
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=(c->>'user_id')::uuid AND platform_role='admin' AND status='active') THEN
  RAISE EXCEPTION 'active admin actor required'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('eval.execution_inputs:'||ident,0));
 SELECT payload INTO base FROM eval.case_pool WHERE case_id=ident AND case_version=base_version;
 IF base IS NULL OR base->>'human_confirmed' IS DISTINCT FROM 'true'
  OR version<=base_version OR t-ARRAY['case_version','corpus_sha256'] IS DISTINCT FROM base-ARRAY['case_version','corpus_sha256'] THEN
  RAISE EXCEPTION 'changed sealed labels'; END IF;
 IF review.digest(original) IS DISTINCT FROM base->>'corpus_sha256'
  OR review.digest(corpus) IS DISTINCT FROM t->>'corpus_sha256'
  OR corpus->>'schema_version' IS DISTINCT FROM 'railway-eval-corpus-v1'
  OR (corpus->>'source_asof')::timestamptz<(original->>'source_asof')::timestamptz
  OR (corpus->>'system_asof')::timestamptz<(original->>'system_asof')::timestamptz
  OR NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=review.digest(corpus)) THEN
  RAISE EXCEPTION 'unregistered or changed execution input pins'; END IF;
 -- Values, flags, source bytes and locators are immutable. Only reading membership
 -- and its publication timestamp may advance when the normal loader republishes.
 IF EXISTS(
  WITH old AS (SELECT e,coalesce(e->>'record_id',e->>'passage_id') id FROM jsonb_array_elements(original->'entries') e),
       new AS (SELECT e,coalesce(e->>'record_id',e->>'passage_id') id FROM jsonb_array_elements(corpus->'entries') e)
  SELECT FROM old LEFT JOIN new USING(id) WHERE new.e IS NULL
   OR old.e-ARRAY['content','reading_id'] IS DISTINCT FROM new.e-ARRAY['content','reading_id']
   OR (old.e->>'content')::jsonb-ARRAY['reading_id','recorded_at'] IS DISTINCT FROM (new.e->>'content')::jsonb-ARRAY['reading_id','recorded_at']
 ) OR (SELECT count(DISTINCT coalesce(e->>'record_id',e->>'passage_id')) FROM jsonb_array_elements(corpus->'entries') e)
      <>jsonb_array_length(corpus->'entries') THEN RAISE EXCEPTION 'changed captured sources'; END IF;
 SELECT payload INTO prior FROM eval.case_pool WHERE case_id=ident AND case_version=version;
 receipt:=jsonb_build_object('case_id',ident,'base_version',base_version,'execution_version',version,
  'base_case_sha256',review.digest(base),'case_sha256',review.digest(t),
  'original_corpus_sha256',review.digest(original),'execution_corpus_sha256',review.digest(corpus));
 IF prior IS NOT NULL THEN
  IF prior IS DISTINCT FROM t OR NOT EXISTS(SELECT FROM ops.admin_action WHERE action='eval.execution_inputs'
   AND target_id=ident AND params=receipt) THEN RAISE EXCEPTION 'divergent execution inputs'; END IF;
  RETURN receipt;
 END IF;
 IF version<>(SELECT max(case_version)+1 FROM eval.case_pool WHERE case_id=ident) THEN RAISE EXCEPTION 'execution version must append'; END IF;
 INSERT INTO eval.case_pool(case_id,case_version,pool,frozen_version,intent,answer_type,payload,payload_sha256,set_role)
 VALUES(ident,version,t->>'pool',t->>'frozen_version',t->>'intent',t->>'answer_type',t,review.digest(t),t->>'set_role');
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'eval.execution_inputs','golden-case',ident,uuidv7(),receipt,receipt);
 RETURN receipt;
END $$;
REVOKE ALL ON FUNCTION eval.register_execution_inputs(jsonb,integer,jsonb,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.register_execution_inputs(jsonb,integer,jsonb,jsonb,jsonb) TO admin_ops;
RESET ROLE;
