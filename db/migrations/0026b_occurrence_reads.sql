-- TC / K7: choose the occurrence before filtering absence; preserve clocks.
SET ROLE data_owner;
CREATE FUNCTION core._occurrences(source_asof timestamptz,system_asof timestamptz,basis text DEFAULT 'captured')
RETURNS TABLE(edition_id uuid,fetch_id uuid,source_time timestamptz,captured_at timestamptz)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT e.id,f.id,core.source_time(CASE WHEN f.id=e.first_fetch_id AND e.captured_basis<>'captured' THEN e.captured_at ELSE f.captured_at END,
 e.publisher_released_at,basis),f.captured_at
 FROM core.edition e JOIN core.edition_capture ec ON ec.edition_id=e.id JOIN raw.fetch f ON f.id=ec.fetch_id
 WHERE f.captured_at<=system_asof AND core.source_time(
 CASE WHEN f.id=e.first_fetch_id AND e.captured_basis<>'captured' THEN e.captured_at ELSE f.captured_at END,e.publisher_released_at,basis)<=source_asof
 UNION ALL
 SELECT e.id,NULL,core.source_time(e.captured_at,e.publisher_released_at,basis),e.captured_at
 FROM core.edition e WHERE e.first_fetch_id IS NULL
 AND core.source_time(e.captured_at,e.publisher_released_at,basis)<=source_asof
$$;
REVOKE ALL ON FUNCTION core._occurrences(timestamptz,timestamptz,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core._occurrences(timestamptz,timestamptz,text) TO view_owner;

CREATE FUNCTION stats._memberships_with_occurrences(series_ids uuid[],source_asof timestamptz,system_asof timestamptz,basis text DEFAULT 'captured')
RETURNS TABLE(reading_id uuid,series_id uuid,period_key text,observation_id uuid,state text,evidence_id uuid,fetch_id uuid)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH eligible AS (
 SELECT rd.id,rd.published_at,e.scope,e.completeness,oc.* FROM core.readings_at(system_asof) rd
 JOIN core.edition e ON e.id=rd.edition_id JOIN core._occurrences(source_asof,system_asof,basis) oc ON oc.edition_id=e.id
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
REVOKE ALL ON FUNCTION stats._memberships_with_occurrences(uuid[],timestamptz,timestamptz,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION stats._memberships_with_occurrences(uuid[],timestamptz,timestamptz,text) TO view_owner;
CREATE OR REPLACE FUNCTION stats.memberships_at(series_ids uuid[],source_asof timestamptz DEFAULT statement_timestamp(),
 system_asof timestamptz DEFAULT statement_timestamp(),source_time_basis text DEFAULT 'captured')
RETURNS SETOF stats.edition_observation LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT reading_id,series_id,period_key,observation_id,state,evidence_id
 FROM stats._memberships_with_occurrences(series_ids,source_asof,system_asof,source_time_basis)
$$;

CREATE OR REPLACE FUNCTION core.records_at(source_asof timestamptz DEFAULT statement_timestamp(),system_asof timestamptz DEFAULT statement_timestamp(),
 record_kind text DEFAULT NULL,source_time_basis text DEFAULT 'captured') RETURNS SETOF core.record
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH eligible AS (
 SELECT rd.id,rd.published_at,e.dataset_id,e.scope,e.completeness,oc.* FROM core.readings_at(system_asof) rd
 JOIN core.edition e ON e.id=rd.edition_id JOIN core._occurrences(source_asof,system_asof,source_time_basis) oc ON oc.edition_id=e.id
 ), candidates AS (
 SELECT rec,rec.kind,rec.lineage_key,e.* FROM eligible e JOIN core.record rec ON rec.reading_id=e.id WHERE rec.kind<>'observation'
 UNION ALL
 SELECT NULL::core.record,k.kind,k.lineage_key,e.* FROM eligible e JOIN (
 SELECT DISTINCT r.kind,r.lineage_key,ed.dataset_id FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id
 JOIN core.edition ed ON ed.id=rd.edition_id WHERE r.kind<>'observation'
 ) k ON k.dataset_id=e.dataset_id
 WHERE e.completeness='complete_scoped' AND e.scope->'lineage_keys' @> jsonb_build_array(substr(k.lineage_key,38))
 AND NOT EXISTS(SELECT FROM core.record r WHERE r.reading_id=e.id AND r.kind=k.kind AND r.lineage_key=k.lineage_key)
 ), chosen AS (
 SELECT DISTINCT ON(kind,lineage_key) rec FROM candidates WHERE record_kind IS NULL OR kind=record_kind
 ORDER BY kind,lineage_key,source_time DESC,captured_at DESC,fetch_id DESC NULLS LAST,published_at DESC,id DESC
 ) SELECT (rec).* FROM chosen WHERE (rec).state='present'
$$;
RESET ROLE;
SET ROLE view_owner;
CREATE FUNCTION agent_v.observation_occurrences(source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(record_id uuid,reading_id uuid,fetch_id uuid) LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT observation_id,reading_id,fetch_id FROM stats._memberships_with_occurrences(NULL,source_asof,system_asof)
 WHERE state='present'
$$;
CREATE FUNCTION agent_v.record_captures(selection jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 IF jsonb_typeof(selection) IS DISTINCT FROM 'array' OR jsonb_array_length(selection)>50000 THEN
  RAISE EXCEPTION 'invalid capture selection' USING ERRCODE='22023';
 END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object(
  'record_id',r.id,'reading_id',rd.id,'edition_id',ed.id,'evidence_id',ev.id,
  'fetch_id',f.id,'artifact_sha',ev.artifact_sha,'requested_uri',f.requested_uri,
  'captured_at',f.captured_at,'selector_type',ev.selector_type,'selector',ev.selector,
  'publisher',src.publisher_label,'title',ds.title,'known_from',r.known_from,
  'strength',ev.strength,'record',to_jsonb(r),'retention',ev.retention,'display',ev.display,
  'observation',(to_jsonb(o)-'kind')||jsonb_build_object('value_num',o.value_num::text,
   'valid_period',jsonb_build_object('start',lower(o.valid_period),'end',upper(o.valid_period)))) ORDER BY r.id),'[]') INTO result
 FROM jsonb_to_recordset(selection) x(record_id uuid,reading_id uuid,fetch_id uuid)
 JOIN stats.edition_observation m ON m.reading_id=x.reading_id AND m.observation_id=x.record_id AND m.state='present'
 JOIN core.record r ON r.id=m.observation_id JOIN stats.observation o ON o.id=r.id
 JOIN core.reading rd ON rd.id=m.reading_id AND rd.status='published' AND rd.role='primary'
 JOIN core.edition ed ON ed.id=rd.edition_id JOIN core.edition_capture ec ON ec.edition_id=ed.id AND ec.fetch_id=x.fetch_id
 JOIN raw.fetch f ON f.id=ec.fetch_id JOIN core.dataset ds ON ds.id=ed.dataset_id
 JOIN raw.source src ON src.id=ds.source_id JOIN raw.evidence ev ON ev.id=m.evidence_id;
 IF jsonb_array_length(result)<>jsonb_array_length(selection) THEN
  RAISE EXCEPTION 'capture selection is not a published membership' USING ERRCODE='42501';
 END IF;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION agent_v.record_captures(jsonb),agent_v.observation_occurrences(timestamptz,timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.record_captures(jsonb) TO rail_record_reader;
GRANT EXECUTE ON FUNCTION agent_v.observation_occurrences(timestamptz,timestamptz) TO rail_stats_reader;
RESET ROLE;
