-- BG / K7-K8: gate managed occurrences before latest-state selection; legacy stays readable.
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION stats._memberships_with_occurrences(series_ids uuid[],source_asof timestamptz,system_asof timestamptz,basis text DEFAULT 'captured')
RETURNS TABLE(reading_id uuid,series_id uuid,period_key text,observation_id uuid,state text,evidence_id uuid,fetch_id uuid)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH eligible AS (
 SELECT rd.id,rd.published_at,e.scope,e.completeness,oc.* FROM core.reading rd
 JOIN core.edition e ON e.id=rd.edition_id
 JOIN core.dataset ds ON ds.id=e.dataset_id
 JOIN core._occurrences(source_asof,system_asof,basis) oc ON oc.edition_id=e.id
 LEFT JOIN raw.fetch f ON f.id=oc.fetch_id
 LEFT JOIN ops.run run ON run.id=f.run_id
 LEFT JOIN acq.stats_input_group g ON g.workspace_id=run.workspace_id
  AND g.source_id=f.source_id AND g.window=run.payload->>'window' AND g.dataset=ds.publisher_code
 WHERE rd.status='published' AND rd.role='primary' AND rd.published_at<=system_asof
 AND (g.id IS NULL OR (g.sealed_at<=system_asof AND g.data_fetch_id=oc.fetch_id
  AND rd.input_manifest_sha=g.input_manifest_sha))
 -- Choose the latest matching recipe within this occurrence, not the edition's
 -- latest recipe globally. A pending returning capture leaves prior B eligible.
 AND NOT EXISTS(SELECT FROM core.reading newer WHERE newer.edition_id=rd.edition_id
  AND newer.processor_key=rd.processor_key AND newer.status='published' AND newer.role='primary'
  AND newer.published_at<=system_asof AND (newer.published_at,newer.id)>(rd.published_at,rd.id)
  AND (g.id IS NULL OR newer.input_manifest_sha=g.input_manifest_sha))
 ), candidates AS (
 SELECT e.id,e.published_at,e.source_time,e.captured_at,e.fetch_id,m.series_id,m.period_key,m.observation_id,m.state,m.evidence_id
 FROM eligible e JOIN stats.edition_observation m ON m.reading_id=e.id
 UNION ALL
 SELECT e.id,e.published_at,e.source_time,e.captured_at,e.fetch_id,s::uuid,p,NULL,'absent',NULL
 FROM eligible e CROSS JOIN LATERAL jsonb_array_elements_text(e.scope->'series_ids') s
 CROSS JOIN LATERAL jsonb_array_elements_text(e.scope->'period_keys') p
 WHERE e.completeness='complete_scoped' AND NOT EXISTS(SELECT FROM stats.edition_observation m
 WHERE m.reading_id=e.id AND m.series_id=s::uuid AND m.period_key=p)
 ) SELECT DISTINCT ON(c.series_id,c.period_key) c.id,c.series_id,c.period_key,c.observation_id,c.state,c.evidence_id,c.fetch_id
 FROM candidates c WHERE series_ids IS NULL OR c.series_id=ANY(series_ids)
 ORDER BY c.series_id,c.period_key,c.source_time DESC,c.captured_at DESC,c.fetch_id DESC NULLS LAST,c.published_at DESC,c.id DESC
$$;
RESET ROLE;
