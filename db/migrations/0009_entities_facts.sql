-- DB: typed identities and facts. Forward doc keys are installed in 0010.
SET ROLE data_owner;
CREATE TABLE entity.entity (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'entity' CHECK (kind = 'entity'),
    entity_type text NOT NULL CHECK (entity_type IN ('organisation','project','place','funding_programme','funding_record','contract','document')),
    origin_source_id uuid REFERENCES raw.source(id) ON DELETE RESTRICT,
    native_namespace text,
    native_key text,
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT,
    CHECK ((native_namespace IS NULL) = (native_key IS NULL)),
    CHECK (native_key IS NULL OR origin_source_id IS NOT NULL)
);
-- A source identity is unique where present (M 3.6).
CREATE UNIQUE INDEX entity_source_identity ON entity.entity(origin_source_id,native_namespace,native_key) WHERE native_key IS NOT NULL;
CREATE TABLE entity.entity_name (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'entity_name' CHECK (kind = 'entity_name'),
    entity_id uuid NOT NULL REFERENCES entity.entity(id) ON DELETE RESTRICT,
    name text NOT NULL CHECK (btrim(name) <> ''),
    language text,
    name_kind text NOT NULL CHECK (name_kind IN ('source_label','legal','alias')),
    normalised_name text GENERATED ALWAYS AS (lower(btrim(name))) STORED,
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT
);
CREATE INDEX entity_name_normalised ON entity.entity_name(normalised_name);
CREATE TABLE entity.entity_identifier (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'entity_identifier' CHECK (kind = 'entity_identifier'),
    entity_id uuid NOT NULL REFERENCES entity.entity(id) ON DELETE RESTRICT,
    scheme text NOT NULL,
    namespace text NOT NULL,
    value text NOT NULL,
    valid_period daterange CHECK (NOT isempty(valid_period)),
    assignment_status text NOT NULL CHECK (assignment_status IN ('reported','verified','disputed')),
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT
);
CREATE INDEX entity_identifier_lookup ON entity.entity_identifier(scheme,namespace,value);
CREATE TABLE entity.organisation (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'organisation' CHECK (kind = 'organisation'),
    entity_id uuid NOT NULL REFERENCES entity.entity(id) ON DELETE RESTRICT,
    organisation_kind text,
    jurisdiction_code text,
    legal_form text,
    source_id uuid REFERENCES raw.source(id) ON DELETE RESTRICT,
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT
);
CREATE TABLE entity.project (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'project' CHECK (kind = 'project'),
    entity_id uuid NOT NULL REFERENCES entity.entity(id) ON DELETE RESTRICT,
    scope_text text,
    project_kind text,
    country_codes text[] NOT NULL DEFAULT '{}',
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT
);
CREATE TABLE entity.funding_record (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'funding_record' CHECK (kind = 'funding_record'),
    entity_id uuid NOT NULL REFERENCES entity.entity(id) ON DELETE RESTRICT,
    record_kind text NOT NULL CHECK (record_kind IN ('grant','cohesion_operation','recovery_milestone')),
    native_number text NOT NULL,
    acronym text,
    title text,
    programme_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    status_raw text,
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT
);
CREATE TABLE entity.contract (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'contract' CHECK (kind = 'contract'),
    entity_id uuid NOT NULL REFERENCES entity.entity(id) ON DELETE RESTRICT,
    issuing_source_id uuid REFERENCES raw.source(id) ON DELETE RESTRICT,
    notice_document_id uuid, -- doc.document FK added in 0010.
    buyer_scoped_key text,
    lot_key text,
    scope_text text,
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT
);
CREATE TABLE entity.party_role (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'party_role' CHECK (kind = 'party_role'),
    party_id uuid NOT NULL REFERENCES entity.entity(id) ON DELETE RESTRICT,
    role text NOT NULL CHECK (role IN ('buyer','supplier','beneficiary','coordinator','operator','auditor','publisher')),
    context_id uuid NOT NULL REFERENCES entity.entity(id) ON DELETE RESTRICT,
    qualifiers jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(qualifiers) = 'object'),
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT
);
CREATE TABLE fact.statement (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'statement' CHECK (kind = 'statement'),
    subject_id uuid REFERENCES core.record(id) ON DELETE RESTRICT,
    subject_label text,
    property_code text NOT NULL,
    statement_role text NOT NULL CHECK (statement_role IN ('promise','outcome','forecast','observation','condition','other')),
    value_type text NOT NULL CHECK (value_type IN ('number','text','date','reference')),
    value_num numeric CHECK (value_num > '-Infinity'::numeric AND value_num < 'Infinity'::numeric),
    value_text text,
    value_date date,
    value_ref uuid REFERENCES core.record(id) ON DELETE RESTRICT,
    unit text,
    qualifiers jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(qualifiers) = 'object'),
    rank text,
    supersedes_statement_id uuid REFERENCES fact.statement(id) ON DELETE RESTRICT,
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT,
    CHECK (subject_id IS NOT NULL OR subject_label IS NOT NULL),
    CHECK (num_nonnulls(value_num,value_text,value_date,value_ref) = 1),
    CHECK ((value_type = 'number' AND value_num IS NOT NULL) OR (value_type = 'text' AND value_text IS NOT NULL)
        OR (value_type = 'date' AND value_date IS NOT NULL) OR (value_type = 'reference' AND value_ref IS NOT NULL)),
    CHECK (supersedes_statement_id IS DISTINCT FROM id)
);
CREATE TABLE fact.money_flow (
    id uuid PRIMARY KEY,
    -- record_kind avoids collision with the specified money kind column.
    record_kind text NOT NULL DEFAULT 'money_flow' CHECK (record_kind = 'money_flow'),
    context_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    context_label text,
    kind text NOT NULL CHECK (kind IN ('budget','planned_disbursement','commitment','award_value','contract_value','amendment','payment','expenditure','final_value')),
    amount numeric NOT NULL CHECK (amount > '-Infinity'::numeric AND amount < 'Infinity'::numeric),
    amount_raw text NOT NULL,
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    currency_source text NOT NULL,
    price_basis text NOT NULL,
    price_base_year integer,
    vat_basis text NOT NULL,
    determination text NOT NULL,
    balance_role text NOT NULL,
    valid_period daterange CHECK (NOT isempty(valid_period)),
    payer_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    payee_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    programme_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    project_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    contract_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    qualifiers jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(qualifiers) = 'object'),
    FOREIGN KEY (id,record_kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT,
    CHECK (context_id IS NOT NULL OR context_label IS NOT NULL)
);
CREATE TABLE fact.claim (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'claim' CHECK (kind = 'claim'),
    passage_id uuid NOT NULL, -- doc.passage FK added in 0010.
    speaker_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    speaker_label text,
    uttered_period daterange CHECK (NOT isempty(uttered_period)),
    modality text NOT NULL CHECK (modality IN ('assertion','plan','forecast','promise','denial')),
    polarity text NOT NULL CHECK (polarity IN ('positive','negative','neutral')),
    quote_exact text NOT NULL CHECK (quote_exact <> ''),
    quote_prefix text,
    quote_suffix text,
    condition_text text,
    statement_id uuid REFERENCES fact.statement(id) ON DELETE RESTRICT,
    extraction_confidence numeric CHECK (extraction_confidence BETWEEN 0 AND 1),
    quote_verified boolean NOT NULL DEFAULT false,
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT
);
CREATE TABLE fact.assertion (
    id uuid PRIMARY KEY,
    kind text NOT NULL DEFAULT 'assertion' CHECK (kind = 'assertion'),
    subject_id uuid NOT NULL REFERENCES core.record(id) ON DELETE RESTRICT,
    predicate text NOT NULL CHECK (predicate IN ('about','funds','has_contract','same_as','part_of')),
    object_id uuid NOT NULL REFERENCES core.record(id) ON DELETE RESTRICT,
    basis text NOT NULL CHECK (basis IN ('declared','inferred')),
    method text NOT NULL,
    method_ref text,
    score numeric CHECK (score BETWEEN 0 AND 1),
    FOREIGN KEY (id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT,
    CHECK (subject_id <> object_id)
);
CREATE INDEX assertion_subject_object ON fact.assertion(subject_id,predicate,object_id);
CREATE TABLE fact.assertion_evidence (
    assertion_id uuid NOT NULL REFERENCES fact.assertion(id) ON DELETE RESTRICT,
    evidence_id uuid NOT NULL REFERENCES raw.evidence(id) ON DELETE RESTRICT,
    role text NOT NULL CHECK (role IN ('supports','contradicts','matched_on')),
    PRIMARY KEY (assertion_id,evidence_id,role)
);
DO $$ DECLARE t record; BEGIN
    FOR t IN SELECT * FROM (VALUES
        ('entity','entity'),('entity','entity_name'),('entity','entity_identifier'),('entity','organisation'),
        ('entity','project'),('entity','funding_record'),('entity','contract'),('entity','party_role'),
        ('fact','statement'),('fact','money_flow'),('fact','claim'),('fact','assertion'),('fact','assertion_evidence')) AS x(s,n)
    LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON %I.%I FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()', t.s,t.n);
    END LOOP;
END $$;
RESET ROLE;
