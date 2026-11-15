-- TC / K7: byte identity and successful fetch occurrences have separate lives.
SET ROLE data_owner;
CREATE TABLE core.edition_capture (
 edition_id uuid NOT NULL REFERENCES core.edition(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
 fetch_id uuid NOT NULL REFERENCES raw.fetch(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
 registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (edition_id,fetch_id)
);
CREATE INDEX edition_capture_fetch ON core.edition_capture(fetch_id);
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON core.edition_capture
 FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();

-- Always source -> dataset, including the publisher wrapper below. Association
-- never uses semantic hashes, request timestamps or file modification times.
CREATE FUNCTION core.bind_capture(edition_id uuid,fetch_id uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ed core.edition; original raw.fetch; incoming raw.fetch; src uuid;
BEGIN
 SELECT d.source_id INTO STRICT src FROM core.dataset d JOIN core.edition e ON e.dataset_id=d.id WHERE e.id=edition_id;
 PERFORM pg_advisory_xact_lock(hashtextextended('capture:'||src::text,0));
 SELECT * INTO STRICT ed FROM core.edition WHERE id=edition_id;
 PERFORM 1 FROM core.dataset WHERE id=ed.dataset_id FOR UPDATE;
 SELECT * INTO STRICT original FROM raw.fetch WHERE id=ed.first_fetch_id;
 SELECT * INTO STRICT incoming FROM raw.fetch WHERE id=fetch_id;
 IF incoming.outcome='failed' OR incoming.source_id<>src OR original.source_id<>src
 OR incoming.artifact_sha IS DISTINCT FROM original.artifact_sha
 OR incoming.request_key<>original.request_key THEN
  RAISE EXCEPTION 'capture does not match edition bytes/source/request' USING ERRCODE='23514';
 END IF;
 INSERT INTO core.edition_capture VALUES(ed.id,incoming.id,clock_timestamp()) ON CONFLICT DO NOTHING;
END $$;
REVOKE ALL ON FUNCTION core.bind_capture(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION core._capture_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ed record;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('capture:'||NEW.source_id::text,0));
 IF NEW.outcome='failed' THEN RETURN NEW; END IF;
 -- Only unambiguous same-request interpretations are proven automatically.
 FOR ed IN SELECT e.id FROM core.edition e JOIN core.dataset d ON d.id=e.dataset_id
 JOIN raw.fetch f ON f.id=e.first_fetch_id
 WHERE d.source_id=NEW.source_id AND f.artifact_sha=NEW.artifact_sha AND f.request_key=NEW.request_key
 AND NOT EXISTS(SELECT FROM core.edition e2 JOIN raw.fetch f2 ON f2.id=e2.first_fetch_id
  WHERE e2.dataset_id=e.dataset_id AND f2.artifact_sha=NEW.artifact_sha AND f2.request_key=NEW.request_key
  AND (e2.scope,e2.completeness) IS DISTINCT FROM (e.scope,e.completeness))
 ORDER BY e.dataset_id,e.id LOOP
  PERFORM core.bind_capture(ed.id,NEW.id);
 END LOOP;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION core._capture_insert() FROM PUBLIC;
CREATE TRIGGER capture_occurrence AFTER INSERT ON raw.fetch FOR EACH ROW EXECUTE FUNCTION core._capture_insert();

CREATE OR REPLACE FUNCTION core.register_edition(value jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ds core.dataset; capture_row raw.fetch; existing core.edition; basis text; result uuid; candidate record;
BEGIN
 PERFORM core._require_writer(ARRAY['acq_writer']);
 PERFORM core._keys(value,ARRAY['id','dataset_id','edition_key','first_fetch_id','captured_basis','published_period',
  'scope','completeness','captured_at','publisher_released_at','publisher_released_precision']);
 SELECT * INTO STRICT ds FROM core.dataset WHERE id=(value->>'dataset_id')::uuid;
 PERFORM pg_advisory_xact_lock(hashtextextended('capture:'||ds.source_id::text,0));
 PERFORM 1 FROM core.dataset WHERE id=ds.id FOR UPDATE;
 SELECT * INTO STRICT capture_row FROM raw.fetch WHERE id=(value->>'first_fetch_id')::uuid;
 IF capture_row.source_id<>ds.source_id OR capture_row.outcome='failed' THEN
  RAISE EXCEPTION 'Edition requires a successful fetch from its dataset source' USING ERRCODE='23514';
 END IF;
 basis:=value->>'captured_basis';
 IF basis='captured' THEN
  IF value ? 'captured_at' AND (value->>'captured_at')::timestamptz IS DISTINCT FROM capture_row.captured_at THEN
   RAISE EXCEPTION 'Capture time is derived from the fetch' USING ERRCODE='23514';
  END IF;
  value:=value||jsonb_build_object('captured_at',capture_row.captured_at);
 ELSIF basis IN ('inherited','inherited_unverified','import_time','derived') THEN
  IF NOT value ? 'captured_at' OR value->'captured_at'='null'::jsonb THEN
   RAISE EXCEPTION 'Inherited/import/derived time must be explicit' USING ERRCODE='23514';
  END IF;
 ELSE RAISE EXCEPTION 'Invalid capture basis' USING ERRCODE='22023'; END IF;
 SELECT e.* INTO existing FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id
 WHERE e.dataset_id=ds.id AND f.artifact_sha=capture_row.artifact_sha AND f.request_key=capture_row.request_key
 AND e.scope=value->'scope' AND e.completeness=value->>'completeness' ORDER BY e.captured_at,e.id LIMIT 1;
 IF existing.id IS NOT NULL THEN result:=existing.id;
 ELSE
  IF capture_row.outcome IN ('unchanged','not_modified') THEN
   RAISE EXCEPTION 'Unchanged fetch has no original edition for this scope' USING ERRCODE='23514';
  END IF;
  result:=(core._insert_row('core.edition',value)->>'id')::uuid;
 END IF;
 PERFORM core.bind_capture(result,capture_row.id);
 -- Captures can beat the parser: registration catches committed earlier fetches.
 IF NOT EXISTS(SELECT FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id
  WHERE e.dataset_id=ds.id AND f.artifact_sha=capture_row.artifact_sha AND f.request_key=capture_row.request_key
  AND (e.scope,e.completeness) IS DISTINCT FROM (value->'scope',value->>'completeness')) THEN
  FOR candidate IN SELECT id FROM raw.fetch WHERE source_id=ds.source_id AND outcome<>'failed'
   AND artifact_sha=capture_row.artifact_sha AND request_key=capture_row.request_key ORDER BY captured_at,id LOOP
   PERFORM core.bind_capture(result,candidate.id);
  END LOOP;
 END IF;
 RETURN result;
END $$;

ALTER FUNCTION core.publish_reading_json(uuid,json) RENAME TO _publish_before_occurrences;
REVOKE ALL ON FUNCTION core._publish_before_occurrences(uuid,json) FROM PUBLIC,acq_writer,doc_writer;
CREATE FUNCTION core.publish_reading_json(reading_id uuid,rows json) RETURNS core.reading
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE src uuid;
BEGIN
 PERFORM core._require_writer();
 SELECT d.source_id INTO src FROM core.reading r JOIN core.edition e ON e.id=r.edition_id
 JOIN core.dataset d ON d.id=e.dataset_id WHERE r.id=reading_id;
 IF src IS NOT NULL THEN PERFORM pg_advisory_xact_lock(hashtextextended('capture:'||src::text,0)); END IF;
 RETURN core._publish_before_occurrences(reading_id,rows);
END $$;
REVOKE ALL ON FUNCTION core.publish_reading_json(uuid,json) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core.publish_reading_json(uuid,json) TO acq_writer,doc_writer;

-- Backfill only exact same-source/request bytes with unambiguous scope. Keep
-- inherited clocks on the edition; registration time is never a source clock.
DO $$ DECLARE pair record; BEGIN
 FOR pair IN SELECT e.id AS edition_id,f.id AS fetch_id FROM core.edition e
 JOIN core.dataset d ON d.id=e.dataset_id JOIN raw.fetch first ON first.id=e.first_fetch_id
 JOIN raw.fetch f ON f.source_id=d.source_id AND f.artifact_sha=first.artifact_sha AND f.request_key=first.request_key
 WHERE f.outcome<>'failed' AND first.source_id=d.source_id AND (f.id=first.id OR NOT EXISTS(
  SELECT FROM core.edition e2 JOIN raw.fetch f2 ON f2.id=e2.first_fetch_id WHERE e2.dataset_id=d.id
  AND f2.artifact_sha=first.artifact_sha AND f2.request_key=first.request_key
  AND (e2.scope,e2.completeness) IS DISTINCT FROM (e.scope,e.completeness)))
 ORDER BY d.source_id,d.id,e.id,f.id LOOP
  PERFORM core.bind_capture(pair.edition_id,pair.fetch_id);
 END LOOP;
END $$;
GRANT SELECT ON core.edition_capture TO view_owner,admin_ro;
RESET ROLE;
