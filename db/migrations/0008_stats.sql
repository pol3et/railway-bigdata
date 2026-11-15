-- DB: publisher series and cells (M 3.5, 3.18). Applied once by the manifest runner.
SET ROLE data_owner;

CREATE TABLE stats.series (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    dataset_id uuid NOT NULL REFERENCES core.dataset(id) ON DELETE RESTRICT,
    series_key text NOT NULL,
    dimensions jsonb NOT NULL CHECK (jsonb_typeof(dimensions) = 'object'),
    frequency text GENERATED ALWAYS AS (dimensions ->> 'freq') STORED NOT NULL
        CHECK (frequency IN ('A', 'Q', 'M')),
    unit_code text NOT NULL,
    unit_multiplier numeric NOT NULL DEFAULT 1 CHECK (unit_multiplier > 0 AND unit_multiplier < 'Infinity'::numeric),
    geography_classification text,
    derived_from_series_id uuid REFERENCES stats.series(id) ON DELETE RESTRICT,
    derivation_method text CHECK (derivation_method IN ('sum_complete', 'last', 'declared')),
    population_note text,
    structure_id uuid, -- Future stats.structure; no FK to a missing tier-3 table.
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (dataset_id, series_key),
    CHECK ((derived_from_series_id IS NULL) = (derivation_method IS NULL)),
    CHECK (derived_from_series_id IS DISTINCT FROM id)
);

CREATE TABLE stats.observation (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'observation' CHECK (kind = 'observation'),
    series_id uuid NOT NULL REFERENCES stats.series(id) ON DELETE RESTRICT,
    period_key text NOT NULL CHECK (period_key ~ '^[0-9]{4}(-Q[1-4]|-(0[1-9]|1[0-2]))?$'),
    valid_period daterange NOT NULL CHECK (NOT isempty(valid_period) AND NOT lower_inf(valid_period) AND NOT upper_inf(valid_period)),
    value_num numeric CHECK (value_num > '-Infinity'::numeric AND value_num < 'Infinity'::numeric),
    value_raw text,
    value_status text CHECK (value_status IN ('observed', 'provisional', 'estimated_publisher')),
    cell_flags text[] NOT NULL DEFAULT '{}' CHECK (cell_flags <@ ARRAY['break','derived']::text[] AND array_position(cell_flags,NULL) IS NULL),
    missing_reason text CHECK (missing_reason IN ('not_observed', 'suppressed', 'not_applicable')),
    missing_detail text,
    flags text[] NOT NULL DEFAULT '{}', -- Unmodified publisher letters, not a closed enum.
    attributes jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(attributes) = 'object'),
    content_digest text NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
    FOREIGN KEY (id, kind) REFERENCES core.record(id, kind) ON DELETE RESTRICT,
    UNIQUE (id, series_id, period_key),
    CONSTRAINT observation_value_xor_reason CHECK (
        (value_num IS NOT NULL AND value_status IS NOT NULL AND missing_reason IS NULL)
        OR (value_num IS NULL AND value_status IS NULL AND missing_reason IS NOT NULL))
);
CREATE INDEX observation_series_period ON stats.observation(series_id, period_key);
CREATE INDEX observation_flags ON stats.observation USING gin(cell_flags);

CREATE TABLE stats.edition_observation (
    reading_id uuid NOT NULL REFERENCES core.reading(id) ON DELETE RESTRICT,
    series_id uuid NOT NULL REFERENCES stats.series(id) ON DELETE RESTRICT,
    period_key text NOT NULL CHECK (period_key ~ '^[0-9]{4}(-Q[1-4]|-(0[1-9]|1[0-2]))?$'),
    observation_id uuid,
    state text NOT NULL CHECK (state IN ('present', 'absent')),
    evidence_id uuid NOT NULL REFERENCES raw.evidence(id) ON DELETE RESTRICT,
    PRIMARY KEY (reading_id, series_id, period_key),
    -- X5 uses a composite FK rather than a procedural match trigger.
    FOREIGN KEY (observation_id, series_id, period_key)
        REFERENCES stats.observation(id, series_id, period_key) ON DELETE RESTRICT,
    CHECK ((state = 'present' AND observation_id IS NOT NULL)
        OR (state = 'absent' AND observation_id IS NULL))
);

DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY['series','observation','edition_observation'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON stats.%I FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()', t);
    END LOOP;
END $$;
RESET ROLE;
