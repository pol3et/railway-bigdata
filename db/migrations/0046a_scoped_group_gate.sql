-- SS / BG: apply the sealed-group gate before scoped latest-state selection.
-- Preserve the series/grain bounds and the legacy (ungrouped) reading rule.
SET ROLE data_owner;

CREATE OR REPLACE FUNCTION serve._statistics_memberships(series_ids uuid[], source_asof timestamptz, system_asof timestamptz)
RETURNS TABLE(reading_id uuid,series_id uuid,period_key text,observation_id uuid,state text,evidence_id uuid,fetch_id uuid)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH scoped_series AS (
 SELECT s.id,s.dataset_id FROM unnest(series_ids) x(id) JOIN stats.series s ON s.id=x.id
 ), eligible AS (
 SELECT rd.id,rd.published_at,e.dataset_id,e.scope,e.completeness,oc.*
 FROM core.edition e JOIN core.dataset ds ON ds.id=e.dataset_id
 JOIN core.reading rd ON rd.edition_id=e.id
 AND rd.role='primary' AND rd.status='published' AND rd.published_at<=system_asof
 CROSS JOIN LATERAL (
 SELECT f.id fetch_id,core.source_time(CASE WHEN f.id=e.first_fetch_id AND e.captured_basis<>'captured'
  THEN e.captured_at ELSE f.captured_at END,e.publisher_released_at,'captured') source_time,f.captured_at
 FROM core.edition_capture ec JOIN raw.fetch f ON f.id=ec.fetch_id
 WHERE ec.edition_id=e.id AND f.captured_at<=system_asof
 UNION ALL SELECT NULL,e.captured_at,e.captured_at WHERE e.first_fetch_id IS NULL
 ) oc
 LEFT JOIN raw.fetch f ON f.id=oc.fetch_id
 LEFT JOIN ops.run run ON run.id=f.run_id
 LEFT JOIN acq.stats_input_group g ON g.workspace_id=run.workspace_id
  AND g.source_id=f.source_id AND g.window=run.payload->>'window' AND g.dataset=ds.publisher_code
 WHERE e.dataset_id IN (SELECT dataset_id FROM scoped_series) AND oc.source_time<=source_asof
 AND (g.id IS NULL OR (g.sealed_at<=system_asof AND g.data_fetch_id=oc.fetch_id
  AND rd.input_manifest_sha=g.input_manifest_sha))
 -- A different group's newer recipe must not hide this occurrence's reading.
 AND NOT EXISTS(SELECT FROM core.reading newer WHERE newer.edition_id=rd.edition_id
  AND newer.processor_key=rd.processor_key AND newer.role='primary' AND newer.status='published'
  AND newer.published_at<=system_asof AND (newer.published_at,newer.id)>(rd.published_at,rd.id)
  AND (g.id IS NULL OR newer.input_manifest_sha=g.input_manifest_sha))
 ), candidates AS (
 SELECT e.id,e.published_at,e.source_time,e.captured_at,e.fetch_id,m.series_id,m.period_key,m.observation_id,m.state,m.evidence_id
 FROM scoped_series s JOIN stats.edition_observation m ON m.series_id=s.id JOIN eligible e ON e.id=m.reading_id
 UNION ALL
 SELECT e.id,e.published_at,e.source_time,e.captured_at,e.fetch_id,s.id,p,NULL,'absent',NULL
 FROM scoped_series s JOIN eligible e ON e.dataset_id=s.dataset_id AND e.scope->'series_ids' @> jsonb_build_array(s.id)
 CROSS JOIN LATERAL jsonb_array_elements_text(e.scope->'period_keys') p
 WHERE e.completeness='complete_scoped' AND NOT EXISTS(SELECT FROM stats.edition_observation m
  WHERE m.reading_id=e.id AND m.series_id=s.id AND m.period_key=p)
 ) SELECT DISTINCT ON(c.series_id,c.period_key) c.id,c.series_id,c.period_key,c.observation_id,c.state,c.evidence_id,c.fetch_id
 FROM candidates c ORDER BY c.series_id,c.period_key,c.source_time DESC,c.captured_at DESC,c.fetch_id DESC NULLS LAST,c.published_at DESC,c.id DESC
$$;

-- Registration has its own bounded grain/lineage selection. Gate its statistics
-- occurrences as above; non-statistics lineages keep their original semantics.
CREATE OR REPLACE FUNCTION serve._manifest_captures(record_ids uuid[],source_at timestamptz,system_at timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH seeds AS MATERIALIZED (
 SELECT r.id,r.kind,r.lineage_key,coalesce(s.dataset_id,e.dataset_id) dataset_id,o.series_id,o.period_key
 FROM unnest(record_ids) ids JOIN core.record r ON r.id=ids
 LEFT JOIN stats.observation o ON o.id=r.id LEFT JOIN stats.series s ON s.id=o.series_id
 LEFT JOIN core.reading rd ON rd.id=r.reading_id LEFT JOIN core.edition e ON e.id=rd.edition_id
 ), eligible AS MATERIALIZED (
 SELECT rd.id,rd.published_at,rd.input_manifest_sha,e.dataset_id,e.scope,e.completeness,ds.is_statistics,oc.*
 FROM (SELECT DISTINCT dataset_id,kind='observation' is_statistics FROM seeds) ds
 JOIN core.edition e ON e.dataset_id=ds.dataset_id JOIN core.dataset d ON d.id=e.dataset_id
 JOIN core.reading rd ON rd.edition_id=e.id
 CROSS JOIN LATERAL serve._manifest_occurrences(e.id,source_at,system_at) oc
 LEFT JOIN raw.fetch f ON f.id=oc.fetch_id
 LEFT JOIN ops.run run ON run.id=f.run_id
 LEFT JOIN acq.stats_input_group g ON ds.is_statistics AND g.workspace_id=run.workspace_id
  AND g.source_id=f.source_id AND g.window=run.payload->>'window' AND g.dataset=d.publisher_code
 WHERE rd.role='primary' AND rd.status='published' AND rd.published_at<=system_at
 AND (g.id IS NULL OR (g.sealed_at<=system_at AND g.data_fetch_id=oc.fetch_id
  AND rd.input_manifest_sha=g.input_manifest_sha))
 AND NOT EXISTS(SELECT FROM core.reading n WHERE n.edition_id=rd.edition_id AND n.processor_key=rd.processor_key
  AND n.role='primary' AND n.status='published' AND n.published_at<=system_at AND (n.published_at,n.id)>(rd.published_at,rd.id)
  AND (g.id IS NULL OR n.input_manifest_sha=g.input_manifest_sha))
 ), candidates AS (
 SELECT s.id requested_id,s.kind,e.*,m.observation_id record_id,m.state
 FROM seeds s JOIN stats.edition_observation m ON m.series_id=s.series_id AND m.period_key=s.period_key
 JOIN eligible e ON e.id=m.reading_id AND e.is_statistics WHERE s.kind='observation'
 UNION ALL
 SELECT s.id,s.kind,e.*,r.id,r.state FROM seeds s JOIN core.record r ON r.kind=s.kind AND r.lineage_key=s.lineage_key
 JOIN eligible e ON e.id=r.reading_id AND NOT e.is_statistics WHERE s.kind<>'observation'
 UNION ALL
 SELECT s.id,s.kind,e.*,NULL,'absent' FROM seeds s JOIN eligible e ON e.dataset_id=s.dataset_id
  AND e.is_statistics=(s.kind='observation')
 WHERE e.completeness='complete_scoped' AND (
 (s.kind='observation' AND e.scope->'series_ids' @> jsonb_build_array(s.series_id)
  AND e.scope->'period_keys' @> jsonb_build_array(s.period_key) AND NOT EXISTS(
   SELECT FROM stats.edition_observation m WHERE m.reading_id=e.id AND m.series_id=s.series_id AND m.period_key=s.period_key))
 OR (s.kind<>'observation' AND e.scope->'lineage_keys' @> jsonb_build_array(substr(s.lineage_key,38)) AND NOT EXISTS(
   SELECT FROM core.record r WHERE r.reading_id=e.id AND r.kind=s.kind AND r.lineage_key=s.lineage_key)))
 ), chosen AS (
 SELECT DISTINCT ON(requested_id) * FROM candidates
 ORDER BY requested_id,source_time DESC,captured_at DESC,fetch_id DESC NULLS LAST,published_at DESC,id DESC
 ) SELECT coalesce(jsonb_agg(jsonb_build_object('record_id',record_id,'reading_id',id,'fetch_id',fetch_id)),'[]')
 FROM chosen c WHERE c.record_id=c.requested_id AND c.state='present' AND c.input_manifest_sha IS NOT NULL
 AND (c.kind<>'claim' OR EXISTS(SELECT FROM fact.claim cl JOIN doc.passage p ON p.id=cl.passage_id
  WHERE cl.id=c.record_id AND serve._manifest_member(p.document_id,'claims',cl.id,source_at,system_at)))
 AND (c.kind<>'statement' OR NOT EXISTS(SELECT FROM fact.claim cl WHERE cl.statement_id=c.record_id)
 OR EXISTS(SELECT FROM fact.claim cl JOIN doc.passage p ON p.id=cl.passage_id WHERE cl.statement_id=c.record_id
  AND serve._manifest_member(p.document_id,'claims',cl.id,source_at,system_at)))
$$;

RESET ROLE;
