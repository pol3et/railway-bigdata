-- T: canonical source/system time; no serving-policy or review decisions here.
SET ROLE data_owner;

CREATE FUNCTION core.readings_at(system_asof timestamptz DEFAULT statement_timestamp())
RETURNS SETOF core.reading LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT r.* FROM core.reading r
    WHERE r.role = 'primary' AND r.status = 'published' AND r.published_at <= system_asof
      AND NOT EXISTS (SELECT 1 FROM core.reading n
        WHERE n.edition_id = r.edition_id AND n.processor_key = r.processor_key
          AND n.role = 'primary' AND n.status = 'published'
          AND (n.published_at,n.id) > (r.published_at,r.id) AND n.published_at <= system_asof)
$$;

CREATE FUNCTION core.source_time(captured_at timestamptz, publisher_at timestamptz, basis text)
RETURNS timestamptz LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
BEGIN
    IF basis = 'captured' THEN RETURN captured_at;
    ELSIF basis = 'publisher_dated' THEN RETURN coalesce(publisher_at,captured_at);
    ELSE RAISE EXCEPTION 'Unsupported source time basis: %',basis USING ERRCODE='22023'; END IF;
END $$;

CREATE FUNCTION core.records_at(source_asof timestamptz DEFAULT statement_timestamp(), system_asof timestamptz DEFAULT statement_timestamp(),
                                record_kind text DEFAULT NULL, source_time_basis text DEFAULT 'captured')
RETURNS SETOF core.record LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT (v.rec).* FROM (
        SELECT DISTINCT ON (rec.kind,rec.lineage_key) rec
        FROM core.record rec JOIN core.readings_at(system_asof) rd ON rd.id=rec.reading_id
        JOIN core.edition e ON e.id=rd.edition_id
        WHERE (record_kind IS NULL OR rec.kind=record_kind) AND rec.kind<>'observation'
          AND core.source_time(e.captured_at,e.publisher_released_at,source_time_basis)<=source_asof
        ORDER BY rec.kind,rec.lineage_key,
          core.source_time(e.captured_at,e.publisher_released_at,source_time_basis) DESC,
          rec.recorded_at DESC,rec.id DESC
    ) v WHERE (v.rec).state='present'
$$;

CREATE FUNCTION stats.period_range(period_key text)
RETURNS daterange LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = pg_catalog AS $$
DECLARE first_day date; months integer;
BEGIN
    IF period_key ~ '^[0-9]{4}$' THEN
        first_day := make_date(substring(period_key,1,4)::integer,1,1); months:=12;
    ELSIF period_key ~ '^[0-9]{4}-Q[1-4]$' THEN
        first_day := make_date(substring(period_key,1,4)::integer,(right(period_key,1)::integer-1)*3+1,1); months:=3;
    ELSIF period_key ~ '^[0-9]{4}-(0[1-9]|1[0-2])$' THEN
        first_day := make_date(substring(period_key,1,4)::integer,right(period_key,2)::integer,1); months:=1;
    ELSE RAISE EXCEPTION 'Invalid period key: %',period_key USING ERRCODE='22023'; END IF;
    RETURN daterange(first_day,(first_day+make_interval(months=>months))::date,'[)');
END $$;

-- Select membership first, then remove absences. Filtering absent rows earlier
-- would incorrectly resurrect the last present observation.
CREATE FUNCTION stats.memberships_at(series_ids uuid[], source_asof timestamptz DEFAULT statement_timestamp(),
                                     system_asof timestamptz DEFAULT statement_timestamp(), source_time_basis text DEFAULT 'captured')
RETURNS SETOF stats.edition_observation LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT DISTINCT ON (m.series_id,m.period_key) m.*
    FROM stats.edition_observation m JOIN core.readings_at(system_asof) rd ON rd.id=m.reading_id
    JOIN core.edition e ON e.id=rd.edition_id
    WHERE (series_ids IS NULL OR m.series_id=ANY(series_ids))
      AND core.source_time(e.captured_at,e.publisher_released_at,source_time_basis)<=source_asof
    ORDER BY m.series_id,m.period_key,
      core.source_time(e.captured_at,e.publisher_released_at,source_time_basis) DESC,
      rd.published_at DESC,rd.id DESC
$$;

CREATE FUNCTION stats.observations_at(series_ids uuid[], source_asof timestamptz DEFAULT statement_timestamp(),
                                     system_asof timestamptz DEFAULT statement_timestamp(), source_time_basis text DEFAULT 'captured')
RETURNS TABLE(record_id uuid,series_id uuid,period_key text,valid_period daterange,value_num numeric,
              value_raw text,value_status text,cell_flags text[],missing_reason text,missing_detail text,
              flags text[],attributes jsonb,reading_id uuid,evidence_id uuid,known_from timestamptz,
              known_from_basis text,recorded_at timestamptz,resolved_source_time_basis text)
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT o.id,m.series_id,m.period_key,o.valid_period,o.value_num,o.value_raw,o.value_status,
           o.cell_flags,o.missing_reason,o.missing_detail,o.flags,o.attributes,m.reading_id,m.evidence_id,
           e.captured_at,e.captured_basis,rd.published_at,
           CASE WHEN source_time_basis='publisher_dated' AND e.publisher_released_at IS NULL THEN 'captured_fallback'
                ELSE source_time_basis END
    FROM stats.memberships_at(series_ids,source_asof,system_asof,source_time_basis) m
    JOIN stats.observation o ON o.id=m.observation_id
    JOIN core.reading rd ON rd.id=m.reading_id JOIN core.edition e ON e.id=rd.edition_id
    WHERE m.state='present'
$$;

-- Only a running reading can make a single terminal transition. The no-login
-- owner performs it inside the publication function; workers get no UPDATE grant.
DROP TRIGGER reject_change ON core.reading;
CREATE TRIGGER reject_change BEFORE DELETE OR TRUNCATE ON core.reading
FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
CREATE FUNCTION core.guard_reading_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF current_user <> 'data_owner' THEN
        RAISE EXCEPTION 'Reading updates require the lifecycle writer' USING ERRCODE='42501';
    END IF;
    IF TG_LEVEL='STATEMENT' THEN RETURN NULL; END IF;
    IF OLD.status<>'running' OR NEW.status NOT IN ('published','failed','abandoned')
       OR (to_jsonb(OLD)-ARRAY['status','finished_at','published_at','supersedes_reading_id','counters'])
          IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['status','finished_at','published_at','supersedes_reading_id','counters'])
       OR NEW.finished_at IS NULL THEN
        RAISE EXCEPTION 'Invalid reading lifecycle transition' USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER reading_update_statement BEFORE UPDATE ON core.reading
FOR EACH STATEMENT EXECUTE FUNCTION core.guard_reading_update();
CREATE TRIGGER reading_update_row BEFORE UPDATE ON core.reading
FOR EACH ROW EXECUTE FUNCTION core.guard_reading_update();

CREATE FUNCTION core.record_clocks() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE rd core.reading; ed core.edition;
BEGIN
    SELECT * INTO rd FROM core.reading WHERE id=NEW.reading_id;
    IF rd.id IS NULL OR rd.status<>'published'
       OR current_user<>'data_owner'
       OR current_setting('railway.publishing_reading',true) IS DISTINCT FROM NEW.reading_id::text THEN
        RAISE EXCEPTION 'Records must be inserted in the reading publication transaction' USING ERRCODE='55000';
    END IF;
    NEW.recorded_at:=rd.published_at;
    IF rd.edition_id IS NOT NULL THEN
        SELECT * INTO STRICT ed FROM core.edition WHERE id=rd.edition_id;
        NEW.known_from:=ed.captured_at; NEW.known_from_basis:=ed.captured_basis;
    ELSE
        IF NEW.kind<>'assertion' THEN
            RAISE EXCEPTION 'Editionless inference may only propose assertions' USING ERRCODE='23514';
        END IF;
        NEW.known_from:=rd.published_at; NEW.known_from_basis:='derived';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER record_clocks BEFORE INSERT ON core.record FOR EACH ROW EXECUTE FUNCTION core.record_clocks();
CREATE UNIQUE INDEX record_reading_lineage ON core.record(reading_id,kind,lineage_key);
RESET ROLE;
