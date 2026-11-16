-- Resolve a retained statistics target only through this user's saved run results.
SET LOCAL ROLE data_owner;
CREATE FUNCTION conv.stream_source_target(c jsonb,rid uuid,eid uuid,edition uuid,reading uuid,p_fetch uuid)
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
 -- These immutable rows supply missing policy in older saved captures. Never use
 -- current-publication views or a latest fetch/reading to repair a saved target.
 SELECT jsonb_build_object('capture',cap,'display',ev.display,'retention',ev.retention,'artifact',to_jsonb(a))
 INTO resolved FROM raw.evidence ev JOIN raw.artifact a ON a.sha256=ev.artifact_sha
 WHERE ev.id=eid AND ev.artifact_sha=cap->>'artifact_sha'
   AND ev.selector=cap->'selector' AND ev.selector_type=cap->>'selector_type';
 IF resolved IS NULL THEN RAISE EXCEPTION 'source unavailable' USING ERRCODE='42501'; END IF;
 RETURN resolved;
END $$;
REVOKE ALL ON FUNCTION conv.stream_source_target(jsonb,uuid,uuid,uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.stream_source_target(jsonb,uuid,uuid,uuid,uuid,uuid) TO app_rw;
RESET ROLE;
