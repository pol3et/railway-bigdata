-- The 0025a rename did not rewrite PL/pgSQL argument qualification.
-- CREATE OR REPLACE preserves the existing owner and ACL (private to wrapper).
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION review.register_legacy_case(p jsonb, actor uuid, verdict uuid DEFAULT NULL) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE v review.verdict; i review.item;
BEGIN
 PERFORM review.actor(actor,'editor');
 PERFORM pg_advisory_xact_lock(hashtextextended(p->>'case_id',4));
 IF p->>'pool'<>'dev' AND EXISTS(SELECT 1 FROM eval.case_exposure x WHERE x.case_id=p->>'case_id') THEN RAISE EXCEPTION 'exposed development case cannot become held-out'; END IF;
 IF p->>'pool' IN ('golden_core','golden_ext') THEN
  SELECT * INTO v FROM review.verdict WHERE id=register_legacy_case.verdict;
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
RESET ROLE;
