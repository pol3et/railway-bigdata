-- DB: append-only catalogue versions. Binding payload validation is owned by K/T.
SET ROLE data_owner;
CREATE TABLE catalog.column_semantics (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    semantics_key text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    measure_kind text NOT NULL CHECK (measure_kind IN ('stock','flow','rate','share','index','price','level_per_unit','duration','category','date')),
    unit_code text NOT NULL,
    unit_dimension text NOT NULL,
    scale_to_base numeric NOT NULL DEFAULT 1 CHECK (scale_to_base > 0 AND scale_to_base < 'Infinity'::numeric),
    additive_axes text[] NOT NULL DEFAULT '{}',
    time_rollup text NOT NULL DEFAULT 'none' CHECK (time_rollup IN ('sum','last','first','mean','ratio_of_sums','none')),
    geo_rollup text NOT NULL DEFAULT 'none' CHECK (geo_rollup IN ('sum','last','first','mean','ratio_of_sums','none')),
    price_basis text,
    currency text,
    adjustment text,
    flag_rules jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(flag_rules) = 'object'),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','accepted','retired')),
    proposed_by uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    UNIQUE (semantics_key,version)
);
CREATE TABLE catalog.metric (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    metric_key text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    label text NOT NULL,
    definition text NOT NULL,
    semantics_id uuid NOT NULL REFERENCES catalog.column_semantics(id) ON DELETE RESTRICT,
    numerator_metric_id uuid REFERENCES catalog.metric(id) ON DELETE RESTRICT,
    denominator_metric_id uuid REFERENCES catalog.metric(id) ON DELETE RESTRICT,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','accepted','retired')),
    proposed_by uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    UNIQUE (metric_key,version)
);
CREATE TABLE catalog.metric_binding (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    binding_key text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    metric_id uuid NOT NULL REFERENCES catalog.metric(id) ON DELETE RESTRICT,
    dataset_id uuid NOT NULL REFERENCES core.dataset(id) ON DELETE RESTRICT,
    native_filter jsonb NOT NULL CHECK (jsonb_typeof(native_filter) = 'object'),
    dimension_map jsonb NOT NULL CHECK (jsonb_typeof(dimension_map) = 'object'),
    frequency text NOT NULL CHECK (frequency IN ('A','Q','M')),
    semantics_id uuid NOT NULL REFERENCES catalog.column_semantics(id) ON DELETE RESTRICT,
    conversion_scale numeric NOT NULL DEFAULT 1 CHECK (conversion_scale > 0 AND conversion_scale < 'Infinity'::numeric),
    conversion_offset numeric NOT NULL DEFAULT 0 CHECK (conversion_offset > '-Infinity'::numeric AND conversion_offset < 'Infinity'::numeric),
    comparability_class text NOT NULL,
    compiled_from_source_ids uuid[] NOT NULL DEFAULT '{}',
    default_codes jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(default_codes) = 'object'),
    population_note text,
    definition_note text,
    derived_from_binding_id uuid REFERENCES catalog.metric_binding(id) ON DELETE RESTRICT,
    rationale text,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','accepted','retired')),
    proposed_by uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    UNIQUE (binding_key,version),
    CHECK (derived_from_binding_id IS DISTINCT FROM id)
);
CREATE TABLE catalog.preference_policy (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    policy_key text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    metric_id uuid NOT NULL REFERENCES catalog.metric(id) ON DELETE RESTRICT,
    scope jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(scope) = 'object'),
    tie_behaviour text NOT NULL CHECK (tie_behaviour IN ('show_all','require_choice')),
    agreement_tolerance numeric NOT NULL CHECK (agreement_tolerance >= 0 AND agreement_tolerance < 'Infinity'::numeric),
    rationale text,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','accepted','retired')),
    proposed_by uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    UNIQUE (policy_key,version)
);
CREATE TABLE catalog.preference_rule (
    policy_id uuid NOT NULL REFERENCES catalog.preference_policy(id) ON DELETE RESTRICT,
    ordinal smallint NOT NULL CHECK (ordinal >= 0),
    binding_id uuid NOT NULL REFERENCES catalog.metric_binding(id) ON DELETE RESTRICT,
    use_when text NOT NULL CHECK (use_when IN ('always','annual_missing','named_only')),
    conditions jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(conditions) = 'object'),
    version integer NOT NULL CHECK (version > 0),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','accepted','retired')),
    proposed_by uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    PRIMARY KEY (policy_id,ordinal),
    UNIQUE (policy_id,binding_id)
);
CREATE TABLE catalog.term (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    term text NOT NULL CHECK (btrim(term) <> ''),
    term_norm text GENERATED ALWAYS AS (lower(btrim(term))) STORED,
    language text NOT NULL,
    target_kind text NOT NULL CHECK (target_kind IN ('metric','dimension','code','entity_type')),
    target_key text NOT NULL,
    is_default boolean NOT NULL DEFAULT false,
    weight numeric NOT NULL DEFAULT 1 CHECK (weight >= 0 AND weight < 'Infinity'::numeric),
    origin text NOT NULL CHECK (origin IN ('curated','source_label','proposed')),
    lex tsvector GENERATED ALWAYS AS (to_tsvector('pg_catalog.simple'::regconfig,term)) STORED,
    embedding public.vector,
    version integer NOT NULL CHECK (version > 0),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','accepted','retired')),
    proposed_by uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    -- Versions must coexist; the unversioned prose key would prohibit corrections.
    UNIQUE (term_norm,language,target_kind,target_key,version)
);
CREATE INDEX catalog_term_lex ON catalog.term USING gin(lex);
DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY['column_semantics','metric','metric_binding','preference_policy','preference_rule','term'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON catalog.%I FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()',t);
    END LOOP;
END $$;
RESET ROLE;
