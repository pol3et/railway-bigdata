-- H: controlled review writers. No new business tables and no assertion mutation.
SET ROLE data_owner;

CREATE FUNCTION review.canonical_json(j jsonb) RETURNS text
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE result text;
BEGIN
 CASE jsonb_typeof(j)
 WHEN 'object' THEN SELECT '{'||coalesce(string_agg(to_jsonb(key)::text||':'||review.canonical_json(value),',' ORDER BY key COLLATE "C"),'')||'}' INTO result FROM jsonb_each(j);
 WHEN 'number' THEN result:=CASE WHEN j::text::numeric=0 THEN '0' WHEN position('.' in j::text)>0 THEN rtrim(rtrim(j::text,'0'),'.') ELSE j::text END;
 WHEN 'array' THEN SELECT '['||coalesce(string_agg(review.canonical_json(value),',' ORDER BY n),'')||']' INTO result FROM jsonb_array_elements(j) WITH ORDINALITY a(value,n);
 ELSE result:=j::text;
 END CASE;
 RETURN result;
END $$;
CREATE FUNCTION review.digest(j jsonb) RETURNS text LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT encode(sha256(convert_to(review.canonical_json(j),'UTF8')),'hex')
$$;
CREATE FUNCTION review.actor(actor uuid, required_role text DEFAULT NULL) RETURNS app.user_account
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE u app.user_account;
BEGIN
 SELECT * INTO u FROM app.user_account WHERE id=actor AND status='active';
 IF u.id IS NULL OR (required_role='admin' AND u.platform_role<>'admin') OR (required_role='editor' AND u.platform_role NOT IN ('admin','editor')) THEN
  RAISE EXCEPTION 'active authorized human required' USING ERRCODE='42501';
 END IF;
 RETURN u;
END $$;
CREATE FUNCTION review.get_item(item_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT to_jsonb(i)||jsonb_build_object('label_space',k.label_space) FROM review.item i JOIN review.item_kind k ON k.key=i.kind WHERE i.id=item_id
$$;
CREATE FUNCTION review.put_item(p jsonb, actor uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result uuid; k review.item_kind; a fact.assertion; data jsonb; digest text;
BEGIN
 PERFORM review.actor(actor,'editor');
 SELECT * INTO STRICT k FROM review.item_kind WHERE key=p->>'kind';
 IF k.key NOT IN ('match.contract_implements_project','match.funding_funds_project','judge.claim_support','judge.refusal','judge.verdict','parse.page_gold','label.case') THEN RAISE EXCEPTION 'deferred item kind'; END IF;
 data:=p->'payload'; digest:=review.digest(data);
 IF data->>'kind' IS DISTINCT FROM (CASE WHEN k.key LIKE 'match.%' THEN 'pairs' WHEN k.key LIKE 'judge.%' THEN 'answers' WHEN k.key='label.case' THEN 'cases' WHEN k.key='parse.page_gold' THEN 'pages' END) THEN RAISE EXCEPTION 'review.item_invalid: payload kind mismatch'; END IF;
 IF data IS NULL OR jsonb_typeof(data)<>'object' OR NOT data ?& ARRAY['kind','data'] OR p->>'payload_sha256' IS DISTINCT FROM digest THEN
  RAISE EXCEPTION 'review.item_invalid: payload/hash' USING ERRCODE='23514';
 END IF;
 IF k.apply_action='write_assertion' THEN
  SELECT * INTO a FROM fact.assertion WHERE id=(p->>'subject_record_id')::uuid;
  IF a.id IS NULL OR data->>'kind'<>'pairs' OR a.subject_id::text IS DISTINCT FROM data#>>'{data,subject_id}' OR a.object_id::text IS DISTINCT FROM data#>>'{data,object_id}' OR a.predicate IS DISTINCT FROM data#>>'{data,predicate}'
    OR (k.key='match.contract_implements_project' AND a.predicate<>'has_contract') OR (k.key='match.funding_funds_project' AND a.predicate<>'funds') THEN
   RAISE EXCEPTION 'review.item_invalid: assertion mismatch' USING ERRCODE='23514';
  END IF;
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(coalesce(p->>'subject_record_id','')||digest||coalesce(p->>'origin','owner')||coalesce(p->>'workspace_id',''),0));
 SELECT id INTO result FROM review.item WHERE kind=k.key AND payload_sha256=digest AND subject_record_id IS NOT DISTINCT FROM (p->>'subject_record_id')::uuid AND workspace_id IS NOT DISTINCT FROM (p->>'workspace_id')::uuid AND origin=coalesce(p->>'origin','owner') AND supersedes_item_id IS NULL;
 IF result IS NOT NULL THEN RETURN result; END IF;
 INSERT INTO review.item(kind,subject_record_id,subject_refs,workspace_id,payload,payload_sha256,origin,priority,group_key)
 VALUES(k.key,(p->>'subject_record_id')::uuid,coalesce(p->'subject_refs','{}'),(p->>'workspace_id')::uuid,data,digest,coalesce(p->>'origin','owner'),coalesce((p->>'priority')::integer,0),p->>'group_key') RETURNING id INTO result;
 RETURN result;
END $$;

CREATE FUNCTION review.request_review(assertion_id uuid, actor uuid, workspace uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a fact.assertion; kind text; evidence jsonb;
BEGIN
 PERFORM review.actor(actor);
 SELECT * INTO STRICT a FROM fact.assertion WHERE id=assertion_id;
 kind:=CASE a.predicate WHEN 'funds' THEN 'match.funding_funds_project' WHEN 'has_contract' THEN 'match.contract_implements_project' END;
 IF kind IS NULL THEN RAISE EXCEPTION 'unsupported demand link'; END IF;
 -- Demand is allowed for the trusted agent role and never changes link status.
 SELECT coalesce(jsonb_agg(evidence_id::text),'[]') INTO evidence FROM fact.assertion_evidence WHERE fact.assertion_evidence.assertion_id=a.id;
 PERFORM pg_advisory_xact_lock(hashtextextended(assertion_id::text||workspace::text,1));
 IF EXISTS(SELECT 1 FROM review.item WHERE subject_record_id=a.id AND origin='demand' AND workspace_id=workspace) THEN
  RETURN (SELECT id FROM review.item WHERE subject_record_id=a.id AND origin='demand' AND workspace_id=workspace ORDER BY created_at LIMIT 1);
 END IF;
 DECLARE payload jsonb; result uuid; BEGIN
 payload:=jsonb_build_object('kind','pairs','data',jsonb_build_object('subject_id',a.subject_id,'object_id',a.object_id,'predicate',a.predicate,'subject_label',a.subject_id::text,'object_label',a.object_id::text,'evidence_ids',evidence));
 INSERT INTO review.item(kind,subject_record_id,workspace_id,payload,payload_sha256,origin,priority,subject_refs)
 VALUES(kind,a.id,workspace,payload,review.digest(payload),'demand',100,'{"signal":"data.link_unreviewed","priority":"verdict_blocking"}') RETURNING id INTO result;
 RETURN result; END;
END $$;

CREATE FUNCTION review.propose_identifier(item_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE i review.item; a fact.assertion; proposer uuid; result review.proposal; matches jsonb; label text;
BEGIN
 SELECT * INTO STRICT i FROM review.item WHERE id=item_id FOR UPDATE;
 IF i.kind NOT IN ('match.contract_implements_project','match.funding_funds_project') THEN RAISE EXCEPTION 'identifier proposer supports pair links only'; END IF;
 SELECT * INTO STRICT a FROM fact.assertion WHERE id=i.subject_record_id;
 SELECT id INTO STRICT proposer FROM review.proposer_version WHERE proposer_key='rule.identifier' AND version=1;
 SELECT * INTO result FROM review.proposal p WHERE p.item_id=i.id AND p.proposer_version_id=proposer AND p.input_sha256=i.payload_sha256;
 IF result.id IS NOT NULL THEN RETURN to_jsonb(result); END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('scheme',l.scheme,'namespace',l.namespace,'value',l.value)),'[]') INTO matches
 FROM entity.entity_identifier l JOIN core.records_at() lr ON lr.id=l.id
 JOIN entity.entity_identifier r ON (r.scheme,r.namespace,r.value)=(l.scheme,l.namespace,l.value)
 JOIN core.records_at() rr ON rr.id=r.id
 WHERE l.entity_id=a.subject_id AND r.entity_id=a.object_id AND l.assignment_status IN ('verified','reported') AND r.assignment_status IN ('verified','reported')
  AND btrim(l.scheme)<>'' AND btrim(l.namespace)<>'' AND btrim(l.value)<>''
  AND (l.valid_period IS NULL OR l.valid_period @> CURRENT_DATE) AND (r.valid_period IS NULL OR r.valid_period @> CURRENT_DATE);
 label:=CASE WHEN jsonb_array_length(matches)>0 THEN 'yes' ELSE 'abstain' END;
 INSERT INTO review.proposal(item_id,proposer_version_id,label,raw_score,probability,features,reason_code,output_valid,input_sha256)
 VALUES(i.id,proposer,label,CASE WHEN label='yes' THEN 1 ELSE NULL END,NULL,jsonb_build_object('compatible_identifiers',matches),'compatible_exact_identifier',true,i.payload_sha256) RETURNING * INTO result;
 RETURN to_jsonb(result);
END $$;

CREATE FUNCTION review.issue_bundle(b jsonb, actor uuid, workspace uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE entry jsonb; i review.item; assignee app.user_account; ids uuid[]:='{}';
BEGIN
 PERFORM review.actor(actor,'editor'); assignee:=review.actor((b->>'assignee')::uuid);
 IF b->>'assignee_role' IS DISTINCT FROM assignee.platform_role OR b->>'bundle_sha256' IS DISTINCT FROM review.digest(b-'bundle_sha256') OR b->>'mode' NOT IN ('blind','assisted') THEN RAISE EXCEPTION 'invalid bundle hash or assignment'; END IF;
 FOR entry IN SELECT value FROM jsonb_array_elements(b->'items') LOOP
  SELECT * INTO STRICT i FROM review.item WHERE id=(entry->>'item_id')::uuid;
  IF i.workspace_id IS NOT NULL AND i.workspace_id<>workspace THEN RAISE EXCEPTION 'item outside workspace'; END IF;
  IF entry->>'payload_sha256' IS DISTINCT FROM i.payload_sha256 OR entry->'payload' IS DISTINCT FROM i.payload OR entry->>'item_kind' IS DISTINCT FROM i.kind OR (entry->>'revision')::integer<>1 THEN RAISE EXCEPTION 'bundle item mismatch'; END IF;
  IF entry->'label_space' IS DISTINCT FROM (SELECT to_jsonb(label_space) FROM review.item_kind WHERE key=i.kind) THEN RAISE EXCEPTION 'bundle label space mismatch'; END IF;
  IF b->>'mode'='blind' AND entry ? 'prelabel' THEN RAISE EXCEPTION 'blind bundle contains prelabel'; END IF;
  IF b->>'mode'='assisted' THEN
   IF NOT entry ? 'prelabel' OR entry#>>'{prelabel,item_id}' IS DISTINCT FROM i.id::text OR entry#>>'{prelabel,input_sha256}' IS DISTINCT FROM i.payload_sha256
    OR i.subject_refs->>'evaluated_model_family' IS NULL OR lower(entry#>>'{prelabel,model_family}')=lower(i.subject_refs->>'evaluated_model_family') THEN RAISE EXCEPTION 'independent prelabel family required'; END IF;
   IF NOT EXISTS(SELECT 1 FROM review.proposal p JOIN review.proposer_version v ON v.id=p.proposer_version_id
    WHERE p.item_id=i.id AND p.input_sha256=i.payload_sha256 AND p.output_valid AND v.proposer_key||'@'||v.version=entry#>>'{prelabel,proposer_version}'
      AND v.prompt_sha256=entry#>>'{prelabel,prompt_sha256}' AND p.features->'prelabel'=entry->'prelabel') THEN RAISE EXCEPTION 'prelabel must match registered proposal'; END IF;
  END IF;
  IF i.id=ANY(ids) THEN RAISE EXCEPTION 'duplicate bundle item'; END IF;
  ids:=array_append(ids,i.id);
 END LOOP;
 IF cardinality(ids)=0 THEN RAISE EXCEPTION 'empty bundle'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(b->>'bundle_sha256',2));
 IF EXISTS(SELECT 1 FROM review.bundle WHERE sha256=b->>'bundle_sha256') THEN RETURN review.bundle_document(b->>'bundle_sha256'); END IF;
 INSERT INTO review.bundle(id,sha256,assignee_role,item_ids,created_at,exported_at) VALUES((b->>'bundle_id')::uuid,b->>'bundle_sha256',b->>'assignee_role',ids,(b->>'created_at')::timestamptz,(b->>'created_at')::timestamptz);
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES(workspace,actor,'review.bundle_issued','review.bundle',b->>'bundle_id',(b->>'bundle_id')::uuid,'{}',b);
 RETURN b;
END $$;
CREATE FUNCTION review.bundle_document(bundle_hash text) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT a.result FROM review.bundle b JOIN ops.admin_action a ON a.target_id=b.id::text AND a.action='review.bundle_issued' WHERE b.sha256=bundle_hash
$$;

CREATE UNIQUE INDEX review_decision_verdict_once ON review.decision(verdict_id) WHERE verdict_id IS NOT NULL;
CREATE FUNCTION review.apply_decision(item_id uuid, verdict_id uuid, actor uuid, adjudicated boolean DEFAULT false) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE i review.item; v review.verdict; prev review.decision; result uuid; decision_basis text;
BEGIN
 PERFORM review.actor(actor,CASE WHEN adjudicated THEN 'admin' ELSE NULL END);
 SELECT * INTO STRICT i FROM review.item WHERE id=item_id FOR UPDATE;
 SELECT * INTO STRICT v FROM review.verdict WHERE id=verdict_id AND review.verdict.item_id=i.id;
 IF v.reviewer_user_id<>actor OR v.sub_labels->>'human_confirmed' IS DISTINCT FROM 'true' OR v.sub_labels->>'payload_sha256' IS DISTINCT FROM i.payload_sha256 THEN RAISE EXCEPTION 'human confirmation on exact payload required'; END IF;
 SELECT id INTO result FROM review.decision d WHERE d.verdict_id=v.id;
 IF result IS NOT NULL THEN RETURN result; END IF;
 IF EXISTS(SELECT 1 FROM review.verdict newer WHERE newer.item_id=i.id AND newer.reviewer_user_id=actor AND newer.revision>v.revision) THEN RAISE EXCEPTION 'stale verdict revision'; END IF;
 IF NOT adjudicated AND EXISTS(SELECT 1 FROM review.verdict other WHERE other.item_id=i.id AND other.reviewer_user_id<>actor AND other.label<>v.label
  AND other.revision=(SELECT max(latest.revision) FROM review.verdict latest WHERE latest.item_id=i.id AND latest.reviewer_user_id=other.reviewer_user_id)) THEN RAISE EXCEPTION 'review conflict requires adjudication'; END IF;
 SELECT * INTO prev FROM review.decision d WHERE d.item_id=i.id ORDER BY decided_at DESC,id DESC LIMIT 1;
 decision_basis:=CASE WHEN prev.id IS NOT NULL AND prev.label<>v.label THEN 'reversal' WHEN adjudicated THEN 'adjudicated' ELSE 'human' END;
 INSERT INTO review.decision(item_id,basis,label,decided_by_user_id,verdict_id,effect_record_id,reverses_decision_id,decided_at)
 VALUES(i.id,decision_basis,v.label,actor,v.id,CASE WHEN i.kind LIKE 'match.%' THEN i.subject_record_id END,CASE WHEN decision_basis='reversal' THEN prev.id END,clock_timestamp()) RETURNING id INTO result;
 RETURN result;
END $$;
-- Handle actual kind labels. A partial/unsure relation is never number-eligible.
CREATE OR REPLACE FUNCTION fact.link_status_at(r timestamptz)
RETURNS TABLE(assertion_id uuid,status text,basis text,decision_id uuid,policy_version_id uuid)
LANGUAGE sql STABLE AS $$
 SELECT a.id,CASE WHEN d.id IS NULL THEN 'undecided' WHEN d.label IN ('no','reject','different','not_about') THEN 'rejected'
 WHEN d.label='unsure' THEN 'unsure' WHEN d.label='partial' THEN 'partial'
 WHEN d.label IN ('yes','accept','same','about') AND d.basis='auto_accept' THEN 'policy_accepted'
 WHEN d.label IN ('yes','accept','same','about') THEN 'human_accepted' ELSE 'undecided' END,d.basis,d.id,d.policy_version_id
 FROM fact.assertion a LEFT JOIN LATERAL (
  SELECT dd.* FROM review.item i JOIN review.decision dd ON dd.item_id=i.id WHERE i.subject_record_id=a.id AND dd.decided_at<=r ORDER BY dd.decided_at DESC,dd.id DESC LIMIT 1
 ) d ON true
$$;

CREATE FUNCTION review.intake(r jsonb, actor uuid, workspace uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; session jsonb; row jsonb; entry jsonb; i review.item; v review.verdict; old review.verdict; v_id uuid; conflict boolean; digest text; report jsonb; detail text; accepted integer:=0; rejected integer:=0; conflicting integer:=0; noop integer:=0; rejected_rows jsonb:='[]'; conflicts jsonb:='[]'; counts jsonb:='{}'; adjudication uuid; audit_ids jsonb:='[]';
BEGIN
 PERFORM review.actor(actor);
 b:=review.bundle_document(r->>'bundle_sha256');
 IF b IS NULL THEN RAISE EXCEPTION 'unknown issued bundle'; END IF;
 IF b->>'assignee' IS DISTINCT FROM actor::text OR r->>'labeller' IS DISTINCT FROM actor::text OR b->>'assignee_role' IS DISTINCT FROM (review.actor(actor)).platform_role
 OR NOT EXISTS(SELECT 1 FROM ops.admin_action WHERE action='review.bundle_issued' AND target_id=b->>'bundle_id' AND workspace_id=workspace) THEN RAISE EXCEPTION 'bundle assignment mismatch'; END IF;
 digest:=review.digest(r);
 PERFORM pg_advisory_xact_lock(hashtextextended(digest,3));
 SELECT result INTO report FROM ops.admin_action WHERE action='review.intake' AND target_id=digest;
 IF report IS NOT NULL THEN RETURN report||'{"duplicate":true}'::jsonb; END IF;
 -- Stable lock order also serializes different reviewers and different returns.
 PERFORM id FROM review.item WHERE id IN (SELECT (value->>'item_id')::uuid FROM jsonb_array_elements(b->'items')) ORDER BY id FOR UPDATE;
 FOR session IN SELECT value FROM jsonb_array_elements(r->'sessions') LOOP
 FOR row IN SELECT value FROM jsonb_array_elements(session->'labels') LOOP
 BEGIN
  entry:=NULL; SELECT value INTO entry FROM jsonb_array_elements(b->'items') WHERE value->>'item_id'=row->>'item_id';
  IF entry IS NULL THEN RAISE EXCEPTION 'item not in issued bundle'; END IF;
  SELECT * INTO STRICT i FROM review.item WHERE id=(row->>'item_id')::uuid;
  IF session->>'input_sha256' IS DISTINCT FROM b->>'bundle_sha256' OR session->>'kind' IS DISTINCT FROM entry#>>'{payload,kind}' THEN RAISE EXCEPTION 'session hash/kind mismatch'; END IF;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(r->'sessions') ss CROSS JOIN LATERAL jsonb_array_elements(ss->'labels') rr
    WHERE rr->>'item_id'=i.id::text AND rr<>row) THEN
   conflicting:=conflicting+1; conflicts:=conflicts||jsonb_build_array(jsonb_build_object('item_id',i.id,'reason','conflicting rows in return')); CONTINUE;
  END IF;
  IF row->>'human_confirmed' IS DISTINCT FROM 'true' THEN RAISE EXCEPTION 'explicit human confirmation required'; END IF;
  IF (row->>'blind')::boolean IS DISTINCT FROM (b->>'mode'='blind') THEN RAISE EXCEPTION 'blind mode mismatch'; END IF;
  IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements_text(entry->'label_space') label WHERE label=row->>'label') THEN RAISE EXCEPTION 'label outside item label space'; END IF;
  IF row->>'confirmation' NOT IN ('correct','needs_change','unsure') OR (row->>'confirmation'='unsure' AND row->>'label'<>'unsure') THEN RAISE EXCEPTION 'invalid confirmation'; END IF;
  SELECT * INTO old FROM review.verdict vv WHERE vv.item_id=i.id AND reviewer_user_id=actor ORDER BY revision DESC LIMIT 1;
  IF old.id IS NOT NULL AND (row->>'revision')::integer<=old.revision THEN
   IF old.revision=(row->>'revision')::integer AND old.sub_labels->'return_row'=row AND old.bundle_id=(b->>'bundle_id')::uuid THEN noop:=noop+1; CONTINUE; END IF;
   conflicting:=conflicting+1; conflicts:=conflicts||jsonb_build_array(jsonb_build_object('item_id',i.id,'reason','revision conflict')); CONTINUE;
  END IF;
  INSERT INTO review.verdict(item_id,bundle_id,reviewer_user_id,reviewer_role,label,sub_labels,note,time_spent_ms,blind,rubric_version,revision,created_at)
  VALUES(i.id,(b->>'bundle_id')::uuid,actor,b->>'assignee_role',row->>'label',jsonb_build_object('return_row',row,'payload_sha256',i.payload_sha256,'return_sha256',digest,'human_confirmed',true),row->>'note',(row->>'time_spent_ms')::integer,(row->>'blind')::boolean,'review/1',(row->>'revision')::integer,clock_timestamp()) RETURNING id INTO v_id;
  conflict:=EXISTS(SELECT 1 FROM jsonb_array_elements(r->'conflicts') c WHERE c->>'item_id'=i.id::text)
    OR EXISTS(SELECT 1 FROM review.verdict vv WHERE vv.item_id=i.id AND vv.reviewer_user_id<>actor AND vv.label<>row->>'label'
      AND vv.revision=(SELECT max(latest.revision) FROM review.verdict latest WHERE latest.item_id=i.id AND latest.reviewer_user_id=vv.reviewer_user_id));
  IF conflict THEN
   conflicting:=conflicting+1;
   INSERT INTO review.item(kind,subject_record_id,subject_refs,workspace_id,payload,payload_sha256,origin,priority,supersedes_item_id)
   SELECT i.kind,i.subject_record_id,jsonb_build_object('adjudication_of',i.id),i.workspace_id,i.payload,i.payload_sha256,'owner',100,i.id
   WHERE NOT EXISTS(SELECT 1 FROM review.item x WHERE x.subject_refs->>'adjudication_of'=i.id::text) RETURNING id INTO adjudication;
   conflicts:=conflicts||jsonb_build_array(jsonb_build_object('item_id',i.id,'reason','human disagreement; owner adjudication required'));
  ELSE
   PERFORM review.apply_decision(i.id,v_id,actor,false);
   accepted:=accepted+1;
   IF b->>'mode'='assisted' AND row->>'confirmation'='correct' THEN audit_ids:=audit_ids||to_jsonb(i.id::text); END IF;
   counts:=jsonb_set(counts,ARRAY[i.kind],to_jsonb(coalesce((counts->>i.kind)::integer,0)+1));
  END IF;
 EXCEPTION WHEN check_violation OR foreign_key_violation OR invalid_text_representation OR raise_exception THEN
  GET STACKED DIAGNOSTICS detail=MESSAGE_TEXT;
  rejected:=rejected+1; rejected_rows:=rejected_rows||jsonb_build_array(jsonb_build_object('item_id',row->>'item_id','reason',detail));
 END;
 END LOOP;
 END LOOP;
 SELECT coalesce(jsonb_agg(value),'[]') INTO audit_ids FROM (SELECT value FROM jsonb_array_elements(audit_ids) ORDER BY review.digest(value) LIMIT greatest(1,ceil(jsonb_array_length(audit_ids)*0.05)::integer)) sampled;
 report:=jsonb_build_object('audit_required_item_ids',audit_ids,'accepted',accepted,'rejected',rejected,'conflicting',conflicting,'noop',noop,'duplicate',false,'counts_by_kind',counts,'rejected_rows',rejected_rows,'conflicts',conflicts);
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES(workspace,actor,'review.intake','label_return',digest,uuidv7(),jsonb_build_object('bundle_id',b->>'bundle_id'),report);
 RETURN report;
END $$;

-- The case fence is enforced for direct writes too, across all versions of an ID.
CREATE FUNCTION eval.guard_case() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW.case_id,4));
 IF NEW.pool<>'dev' AND EXISTS(SELECT 1 FROM eval.case_exposure x WHERE x.case_id=NEW.case_id) THEN RAISE EXCEPTION 'exposed development case cannot become held-out'; END IF;
 IF NEW.pool IN ('golden_core','golden_ext') AND (NEW.payload->>'human_confirmed' IS DISTINCT FROM 'true' OR NEW.payload->>'confirmed_by' IS NULL OR NEW.payload->>'confirmed_at' IS NULL OR NEW.frozen_version IS NULL) THEN RAISE EXCEPTION 'human confirmation required for gold'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER case_fence BEFORE INSERT ON eval.case_pool FOR EACH ROW EXECUTE FUNCTION eval.guard_case();
CREATE FUNCTION eval.guard_exposure() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE pool text;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW.case_id,4));
 SELECT c.pool INTO STRICT pool FROM eval.case_pool c WHERE c.case_id=NEW.case_id AND c.case_version=NEW.case_version;
 IF NEW.exposed_to_kind<>'evaluation_run' AND (pool<>'dev' OR EXISTS(SELECT 1 FROM eval.case_pool c WHERE c.case_id=NEW.case_id AND c.pool<>'dev')) THEN RAISE EXCEPTION 'held-out case cannot be exposed for tuning'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER exposure_fence BEFORE INSERT ON eval.case_exposure FOR EACH ROW EXECUTE FUNCTION eval.guard_exposure();
CREATE FUNCTION review.register_case(p jsonb, actor uuid, verdict uuid DEFAULT NULL) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE v review.verdict; i review.item;
BEGIN
 PERFORM review.actor(actor,'editor');
 PERFORM pg_advisory_xact_lock(hashtextextended(p->>'case_id',4));
 IF p->>'pool'<>'dev' AND EXISTS(SELECT 1 FROM eval.case_exposure x WHERE x.case_id=p->>'case_id') THEN RAISE EXCEPTION 'exposed development case cannot become held-out'; END IF;
 IF p->>'pool' IN ('golden_core','golden_ext') THEN
  SELECT * INTO v FROM review.verdict WHERE id=register_case.verdict;
  SELECT * INTO i FROM review.item WHERE id=v.item_id;
  p:=p||jsonb_build_object('human_confirmed',true,'confirmed_by',v.reviewer_user_id,'confirmed_at',to_char(v.created_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'));
  p:=jsonb_set(p,'{payload_sha256}',to_jsonb(review.digest(p-'payload_sha256')));
  IF v.id IS NULL OR v.sub_labels->>'human_confirmed' IS DISTINCT FROM 'true' OR v.label NOT IN ('confirmed','correct') OR v.reviewer_user_id::text IS DISTINCT FROM p->>'confirmed_by'
   OR i.payload#>>'{data,case_id}' IS DISTINCT FROM p->>'case_id'
   OR ((i.payload->'data')-ARRAY['human_confirmed','confirmed_by','confirmed_at','payload_sha256']) IS DISTINCT FROM (p-ARRAY['human_confirmed','confirmed_by','confirmed_at','payload_sha256'])
   OR NOT EXISTS(SELECT 1 FROM review.decision d WHERE d.verdict_id=v.id AND d.label=v.label) THEN RAISE EXCEPTION 'persisted human verdict required for gold confirmation'; END IF;
  IF NOT EXISTS(SELECT 1 FROM review.decision d WHERE d.id=(SELECT id FROM review.decision WHERE item_id=i.id ORDER BY decided_at DESC,id DESC LIMIT 1) AND d.verdict_id=v.id)
    OR EXISTS(SELECT 1 FROM review.verdict other WHERE other.item_id=i.id AND other.label<>v.label AND other.created_at>(SELECT max(decided_at) FROM review.decision WHERE item_id=i.id)) THEN RAISE EXCEPTION 'current nonconflicting verdict required'; END IF;
 END IF;
 INSERT INTO eval.case_pool(case_id,case_version,pool,frozen_version,intent,answer_type,payload,payload_sha256)
 VALUES(p->>'case_id',(p->>'case_version')::integer,p->>'pool',p->>'frozen_version',p->>'intent',p->>'answer_type',p,review.digest(p));
 RETURN p->>'case_id';
END $$;
CREATE FUNCTION review.expose_case(case_id text, version integer, kind text, ref text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result uuid;
BEGIN
 INSERT INTO eval.case_exposure(case_id,case_version,exposed_to_kind,exposed_to_ref) VALUES(case_id,version,kind,ref) RETURNING id INTO result;
 RETURN result;
END $$;

-- Service roles cannot bypass validated application functions.
GRANT USAGE ON SCHEMA review TO review_writer,rail_eval_runner;
GRANT EXECUTE ON FUNCTION review.get_item(uuid),review.put_item(jsonb,uuid),review.request_review(uuid,uuid,uuid),review.propose_identifier(uuid),review.issue_bundle(jsonb,uuid,uuid),review.bundle_document(text),review.intake(jsonb,uuid,uuid),review.apply_decision(uuid,uuid,uuid,boolean),review.register_case(jsonb,uuid,uuid),review.expose_case(text,integer,text,text) TO review_writer;
GRANT SELECT ON review.item_kind,review.proposer_version,review.proposal,review.verdict,review.decision TO review_writer;
GRANT SELECT ON review.verdict,review.decision TO rail_eval_runner;
GRANT USAGE ON SCHEMA review TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION review.request_review(uuid,uuid,uuid) TO rail_agent_writer;
RESET ROLE;
SET ROLE data_owner;
CREATE FUNCTION review.assignee_role(actor uuid) RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT (review.actor(actor)).platform_role
$$;
GRANT EXECUTE ON FUNCTION review.assignee_role(uuid) TO review_writer;
RESET ROLE;
SET ROLE data_owner;
CREATE FUNCTION review.identifier_items(subject uuid, object uuid, digest text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(jsonb_agg(i.id),'[]') FROM review.item i JOIN fact.assertion a ON a.id=i.subject_record_id
 WHERE a.subject_id=subject AND a.object_id=object AND i.payload_sha256=digest
$$;
GRANT EXECUTE ON FUNCTION review.identifier_items(uuid,uuid,text) TO review_writer;
RESET ROLE;

-- Promotion must also hide older development versions of the same case.
SET ROLE data_owner;
GRANT CREATE ON SCHEMA eval TO view_owner;
RESET ROLE;
SET ROLE view_owner;
CREATE OR REPLACE VIEW eval.dev_cases WITH(security_barrier=true) AS
 SELECT c.* FROM eval.case_pool c WHERE c.pool='dev'
 AND NOT EXISTS(SELECT 1 FROM eval.case_pool frozen WHERE frozen.case_id=c.case_id AND frozen.pool<>'dev');
RESET ROLE;
SET ROLE data_owner;
REVOKE CREATE ON SCHEMA eval FROM view_owner;
RESET ROLE;
SET ROLE data_owner;
CREATE FUNCTION review.reversed_links(p_workspace uuid, p_result_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object('link_id',pins.input_record_id,'pinned_decision_id',pins.decision_id,'current_decision_id',latest.decision_id,'status',latest.status)),'[]')
 FROM serve.result_input pins JOIN review.decision original ON original.id=pins.decision_id
 JOIN fact.link_status_at(statement_timestamp()) latest ON latest.assertion_id=pins.input_record_id
 WHERE pins.workspace_id=p_workspace AND pins.result_id=p_result_id AND pins.role='link'
 AND EXISTS(SELECT 1 FROM review.decision later JOIN review.item i ON i.id=later.item_id
   WHERE i.subject_record_id=pins.input_record_id AND later.basis='reversal' AND later.decided_at>original.decided_at)
$$;
GRANT EXECUTE ON FUNCTION review.reversed_links(uuid,uuid) TO review_writer;
RESET ROLE;
