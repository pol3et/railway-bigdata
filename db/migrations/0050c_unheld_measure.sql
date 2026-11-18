-- Whole-measure gaps use M41 consent; no fabricated binding, dates or document search.
SET LOCAL ROLE data_owner;
ALTER TABLE conv.web_offer DROP CONSTRAINT web_offer_statistics_gap_check;
ALTER TABLE conv.web_offer ADD CONSTRAINT web_offer_statistics_gap_check
 CHECK(statistics_gap IS NULL OR (jsonb_typeof(statistics_gap)='object'
 AND statistics_gap->>'version' IN ('statistics-gap-admission/1','statistics-gap-admission/2')));

ALTER FUNCTION conv._statistics_gap_uncovered(jsonb,jsonb) RENAME TO _statistics_cells_uncovered;
CREATE FUNCTION conv._statistics_gap_uncovered(c jsonb,g jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cat jsonb; versions jsonb; question text;
BEGIN
 IF g->>'version'='statistics-gap-admission/1' THEN RETURN conv._statistics_cells_uncovered(c,g); END IF;
 IF g->>'version' IS DISTINCT FROM 'statistics-gap-admission/2' OR g->>'kind' IS DISTINCT FROM 'unheld_measure'
  OR jsonb_typeof(g->'metric_versions') IS DISTINCT FROM 'array'
  OR coalesce(length(g->>'measure'),0) NOT BETWEEN 1 AND 240
  OR coalesce(length(g->>'heard'),0) NOT BETWEEN 1 AND 240
  OR coalesce(length(g->>'geo_heard'),0) NOT BETWEEN 1 AND 240
  OR g->>'geo' IS NULL OR jsonb_typeof(g->'wants_explanation') IS DISTINCT FROM 'boolean'
 THEN RETURN false; END IF;
 SELECT request->'message'->>'text' INTO question FROM conv.run_control
  WHERE workspace_id=(c->>'workspace_id')::uuid AND run_id=(c->>'agent_run_id')::uuid;
 IF question IS NULL OR position(g->>'heard' IN question)=0 OR position(g->>'geo_heard' IN question)=0 THEN RETURN false; END IF;
 cat:=serve._ask_catalogue_one(c,NULL);
 SELECT coalesce(jsonb_agg(m->'id' ORDER BY m->>'id'),'[]') INTO versions
  FROM jsonb_array_elements(cat->'metrics') m WHERE m->>'status'='accepted';
 IF versions IS DISTINCT FROM g->'metric_versions' THEN RETURN false; END IF;
 -- Exact catalogue identities cannot be declared absent. Semantic nonmatches
 -- remain model judgments; the complete reviewed definition set is immutable.
 IF EXISTS(SELECT FROM jsonb_array_elements(cat->'metrics') m WHERE m->>'status'='accepted'
   AND (lower(m->>'metric_key') IN (lower(g->>'heard'),lower(g->>'measure'))
     OR lower(m->>'label') IN (lower(g->>'heard'),lower(g->>'measure'))))
 OR EXISTS(SELECT FROM jsonb_array_elements(cat->'terms') t WHERE t->>'status'='accepted' AND t->>'target_kind'='metric'
   AND lower(t->>'term') IN (lower(g->>'heard'),lower(g->>'measure'))) THEN RETURN false; END IF;
 IF NOT EXISTS(SELECT FROM jsonb_array_elements(cat->'terms') t WHERE t->>'status'='accepted'
   AND t->>'target_kind'='code' AND t->>'target_key'=g->>'geo'
   AND lower(t->>'term')=lower(g->>'geo_heard')) THEN RETURN false; END IF;
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION conv._statistics_gap_uncovered(jsonb,jsonb) FROM PUBLIC;
CREATE OR REPLACE FUNCTION conv.web_offer_put(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.web_offer; report uuid; policy jsonb;
BEGIN
 IF p->'numbers_checked' IS DISTINCT FROM 'true'::jsonb THEN RETURN NULL; END IF;
 IF p->>'admission_kind'='statistics_gap' THEN
  IF p->'statistics_gap'->>'version'='statistics-gap-admission/2' THEN
   IF p ? 'retrieval_ok' OR p ? 'passage_count'
    OR NOT conv._statistics_gap_uncovered(c,p->'statistics_gap')
    OR p->'answer'->'unheld_measure' IS DISTINCT FROM p->'statistics_gap'
    OR NOT EXISTS(SELECT FROM jsonb_array_elements(p->'answer'->'coverage') x
      WHERE x->>'state'='not_covered' AND x->>'scope'=p->'statistics_gap'->>'measure') THEN RETURN NULL; END IF;
  ELSE
  IF p ? 'retrieval_ok' OR p ? 'passage_count' OR NOT conv._statistics_gap_uncovered(c,p->'statistics_gap')
   OR NOT EXISTS(SELECT FROM jsonb_array_elements(p->'answer'->'coverage') x WHERE
    x->'gap'->>'metric_id'=p->'statistics_gap'->>'metric_id' AND x->'gap'->>'geo'=p->'statistics_gap'->>'geo'
    AND x->'gap'->>'binding_id'=p->'statistics_gap'->>'binding_id' AND x->'gap'->>'frequency'=p->'statistics_gap'->>'frequency'
    AND NOT EXISTS(SELECT FROM jsonb_array_elements_text(p->'statistics_gap'->'periods') period WHERE NOT EXISTS(
     SELECT FROM jsonb_array_elements(x->'gap'->'cells') cell WHERE cell->>'period'=period))) THEN RETURN NULL; END IF;
  END IF;
 ELSE
  IF p->'retrieval_ok' IS DISTINCT FROM 'true'::jsonb OR p->'passage_count' IS DISTINCT FROM '0'::jsonb
   OR p->>'coverage_state' NOT IN ('not_covered','not_observed') THEN RETURN NULL; END IF;
 END IF;
 PERFORM serve._context(c);
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF p->>'source_run_id' IS DISTINCT FROM c->>'agent_run_id' THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
 SELECT report_id INTO report FROM conv.conversation WHERE id=(c->>'conversation_id')::uuid;
 policy:=ops._web_policy();
 IF policy IS NULL THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(p->>'source_run_id',0));
 SELECT * INTO r FROM conv.web_offer WHERE workspace_id=(c->>'workspace_id')::uuid AND source_run_id=(p->>'source_run_id')::uuid;
 IF FOUND THEN
  IF r.answer_hash<>serve._digest((p->'answer')-'next_actions') OR r.query<>p->'query' OR r.statistics_gap IS DISTINCT FROM p->'statistics_gap' THEN RAISE EXCEPTION 'offer differs' USING ERRCODE='40001'; END IF;
 ELSE
  INSERT INTO conv.web_offer(workspace_id,conversation_id,report_id,source_run_id,answer_hash,query,policy_sha256,offer_id,statistics_gap)
  VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,report,(p->>'source_run_id')::uuid,
   serve._digest((p->'answer')-'next_actions'),p->'query',serve._digest(policy),coalesce((p->>'offer_id')::uuid,gen_random_uuid()),p->'statistics_gap') RETURNING * INTO r;
 END IF;
 RETURN to_jsonb(r)-ARRAY['workspace_id','conversation_id','report_id','created_at'];
END $$;


RESET ROLE;
