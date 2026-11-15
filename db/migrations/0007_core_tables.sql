SET LOCAL ROLE data_owner;
CREATE TABLE core.dataset (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    source_id uuid NOT NULL REFERENCES raw.source(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    publisher_code text NOT NULL,
    release_lineage text NOT NULL,
    title text NOT NULL,
    domain text NOT NULL CHECK (domain IN ('stats','registry','documents','news','legacy')),
    successor_dataset_id uuid REFERENCES core.dataset(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_id,publisher_code,release_lineage),
    CHECK (successor_dataset_id IS NULL OR successor_dataset_id<>id)
);
CREATE TABLE core.edition (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    dataset_id uuid NOT NULL REFERENCES core.dataset(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    edition_key text NOT NULL,
    first_fetch_id uuid REFERENCES raw.fetch(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    captured_basis text NOT NULL CHECK (captured_basis IN ('captured','inherited','inherited_unverified','import_time','derived')),
    published_period text,
    scope jsonb NOT NULL CHECK (jsonb_typeof(scope)='object'),
    completeness text NOT NULL CHECK (completeness IN ('complete_scoped','partial','unknown')),
    captured_at timestamptz NOT NULL,
    publisher_released_at timestamptz,
    publisher_released_precision text CHECK (publisher_released_precision IN ('instant','day','month','year','unknown')),
    UNIQUE (dataset_id,edition_key)
);
CREATE TABLE core.reading (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    edition_id uuid REFERENCES core.edition(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    processor_key text NOT NULL REFERENCES ops.processor(processor_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
    processor_version text NOT NULL,
    config_digest text NOT NULL CHECK (config_digest ~ '^[0-9a-f]{64}$'),
    role text NOT NULL CHECK (role IN ('primary','shadow','inference')),
    run_id uuid REFERENCES ops.run(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    status text NOT NULL CHECK (status IN ('running','published','failed','abandoned')),
    supersedes_reading_id uuid REFERENCES core.reading(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    reason text NOT NULL CHECK (reason IN ('initial','reparse','correction','model_upgrade')),
    counters jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(counters)='object'),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    published_at timestamptz,
    UNIQUE (edition_id,processor_key,processor_version,config_digest,role),
    CHECK ((role='inference')=(edition_id IS NULL)),
    CHECK (role<>'inference' OR supersedes_reading_id IS NULL),
    CHECK (supersedes_reading_id IS NULL OR supersedes_reading_id<>id),
    CHECK ((status='published')=(published_at IS NOT NULL)),
    CHECK (finished_at IS NULL OR finished_at>=started_at)
);
CREATE INDEX reading_edition_time ON core.reading(edition_id,published_at) WHERE status='published';
CREATE TABLE core.record (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    kind text NOT NULL CHECK (kind IN ('observation','entity','entity_name','entity_identifier','organisation',
        'project','place','funding_programme','funding_record','contract','party_role','statement','money_flow','claim','assertion')),
    lineage_key text NOT NULL CHECK (btrim(lineage_key)<>''),
    reading_id uuid NOT NULL REFERENCES core.reading(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    evidence_id uuid REFERENCES raw.evidence(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    known_from_basis text NOT NULL CHECK (known_from_basis IN ('captured','inherited','inherited_unverified','import_time','derived')),
    state text NOT NULL CHECK (state IN ('present','withdrawn')),
    known_from timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL,
    UNIQUE (id,kind)
);
CREATE INDEX record_lineage_time ON core.record(kind,lineage_key,known_from,recorded_at);
CREATE INDEX record_reading ON core.record(reading_id);
DO $$ DECLARE name text; BEGIN
    FOREACH name IN ARRAY ARRAY['dataset','edition','reading','record'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON core.%I
            FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()',name);
    END LOOP;
END $$;
-- Time/publication writers and the record insert trigger belong to lane T's
-- 0017a/0018a. T defines the controlled reading lifecycle exception there.
RESET ROLE;
