-- PR3: a source window uses the exact saved reading's immutable input recipe.
-- The existing saved-run authorization remains the only entry point.
SET LOCAL ROLE data_owner;
CREATE OR REPLACE FUNCTION conv.stream_source_target(c jsonb,rid uuid,eid uuid,edition uuid,reading uuid,p_fetch uuid)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE inspected jsonb; matches jsonb; cap jsonb; resolved jsonb;
BEGIN
 inspected := conv.stream_inspect(c,rid,eid);
 SELECT jsonb_agg(x) INTO matches FROM (
  SELECT DISTINCT x FROM jsonb_array_elements(inspected->'captures') x
  WHERE x->>'evidence_id'=eid::text AND x->>'edition_id'=edition::text
    AND x->>'reading_id'=reading::text AND x->>'fetch_id'=p_fetch::text
 ) pinned;
 IF coalesce(jsonb_array_length(matches),0)<>1 THEN
  RAISE EXCEPTION 'source unavailable' USING ERRCODE='42501';
 END IF;
 cap := matches->0;
 SELECT jsonb_build_object('capture',cap,'display',ev.display,'retention',ev.retention,'artifact',to_jsonb(a),
  'statistics_binding',CASE WHEN rd.processor_key='acq.stats_parse@1' THEN jsonb_build_object(
   'source_id',ds.source_id,'dataset',ds.publisher_code,'processor_version',rd.processor_version,
   'config_digest',rd.config_digest,'input_manifest_sha',rd.input_manifest_sha,'manifest',m.body) ELSE NULL END)
 INTO resolved FROM raw.evidence ev JOIN raw.artifact a ON a.sha256=ev.artifact_sha
 JOIN core.reading rd ON rd.id=reading AND rd.edition_id=edition AND rd.status='published'
 JOIN core.edition ed ON ed.id=rd.edition_id JOIN core.dataset ds ON ds.id=ed.dataset_id
 LEFT JOIN raw.manifest m ON m.sha256=rd.input_manifest_sha AND m.kind='input_manifest'
 WHERE ev.id=eid AND ev.artifact_sha=cap->>'artifact_sha'
   AND ev.selector=cap->'selector' AND ev.selector_type=cap->>'selector_type';
 IF resolved IS NULL THEN RAISE EXCEPTION 'source unavailable' USING ERRCODE='42501'; END IF;
 RETURN resolved;
END $$;
REVOKE ALL ON FUNCTION conv.stream_source_target(jsonb,uuid,uuid,uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.stream_source_target(jsonb,uuid,uuid,uuid,uuid,uuid) TO app_rw;
RESET ROLE;
