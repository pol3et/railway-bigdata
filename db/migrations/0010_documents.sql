-- DB: reading-bound representations. No representation is a core.record.
SET ROLE data_owner;
CREATE FUNCTION doc.valid_box(box numeric[], normalised boolean DEFAULT false)
RETURNS boolean LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT box IS NULL OR (array_ndims(box) = 1 AND array_lower(box,1) = 1
        AND cardinality(box) = 4 AND array_position(box,NULL) IS NULL
        AND box[1] >= 0 AND box[2] >= 0 AND box[3] >= box[1] AND box[4] >= box[2]
        AND box[3] < 'Infinity'::numeric AND box[4] < 'Infinity'::numeric
        AND (NOT normalised OR (box[3] <= 1 AND box[4] <= 1)))
$$;
CREATE TABLE doc.document (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    edition_id uuid NOT NULL REFERENCES core.edition(id) ON DELETE RESTRICT,
    artifact_sha text NOT NULL REFERENCES raw.artifact(sha256) ON DELETE RESTRICT,
    doc_type text NOT NULL CHECK (doc_type IN ('report','audit_report','news_article','web_page','procurement_notice','web_excerpt','transcription')),
    title text,
    issued_period daterange CHECK (NOT isempty(issued_period)),
    date_precision text,
    issuer_id uuid REFERENCES entity.entity(id) ON DELETE RESTRICT,
    issuer_label text,
    outlet_label text,
    languages text[] NOT NULL DEFAULT '{}',
    retention text NOT NULL DEFAULT 'original_bytes' CHECK (retention IN ('original_bytes','excerpt_only','transcription','metadata_only')),
    display text NOT NULL DEFAULT 'excerpt' CHECK (display IN ('full','excerpt','link_only')),
    rights_case text NOT NULL DEFAULT 'keep_full_show_excerpt_link',
    reuse_class text,
    UNIQUE (edition_id,artifact_sha)
);
CREATE TABLE doc.parse_run (
    reading_id uuid PRIMARY KEY REFERENCES core.reading(id) ON DELETE RESTRICT,
    pipeline_version text NOT NULL,
    policy jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(policy) = 'object'),
    reader_plan jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(reader_plan) = 'object'),
    status text NOT NULL CHECK (status IN ('running','text_ready','published','failed','abandoned')),
    page_status_summary jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(page_status_summary) = 'object'),
    counts jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(counts) = 'object'),
    instruction_like_text boolean NOT NULL DEFAULT false,
    seconds numeric CHECK (seconds >= 0 AND seconds < 'Infinity'::numeric),
    parse_output_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT
);
CREATE TABLE doc.page (
    reading_id uuid NOT NULL REFERENCES doc.parse_run(reading_id) ON DELETE RESTRICT,
    page_no integer NOT NULL CHECK (page_no > 0),
    page_label text,
    width_pt numeric NOT NULL CHECK (width_pt > 0 AND width_pt < 'Infinity'::numeric),
    height_pt numeric NOT NULL CHECK (height_pt > 0 AND height_pt < 'Infinity'::numeric),
    rotation integer NOT NULL DEFAULT 0 CHECK (rotation IN (0,90,180,270)),
    signals jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(signals) = 'object'),
    route text,
    status text NOT NULL CHECK (status IN ('accepted','accepted_with_flags','needs_review','failed')),
    text_available boolean NOT NULL DEFAULT false,
    ocr_mean_conf numeric CHECK (ocr_mean_conf BETWEEN 0 AND 1),
    ocr_words_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT,
    image_sha_thumb text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT,
    image_sha_view text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT,
    renderer_version text,
    PRIMARY KEY (reading_id,page_no)
);
CREATE TABLE doc.passage (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    reading_id uuid NOT NULL REFERENCES doc.parse_run(reading_id) ON DELETE RESTRICT,
    document_id uuid NOT NULL REFERENCES doc.document(id) ON DELETE RESTRICT,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    kind text NOT NULL,
    text text NOT NULL,
    text_unaccented text,
    page_no integer,
    bbox numeric[] CHECK (doc.valid_box(bbox)),
    bbox_norm numeric[] CHECK (doc.valid_box(bbox_norm,true)),
    heading_path text[] NOT NULL DEFAULT '{}',
    char_start integer CHECK (char_start >= 0),
    char_end integer,
    language text,
    strength text NOT NULL CHECK (strength IN ('text_layer_verified','native_verified','text_layer_unchecked','ocr_read','model_read','generated')),
    ocr_conf numeric CHECK (ocr_conf BETWEEN 0 AND 1),
    flags text[] NOT NULL DEFAULT '{}',
    retention text NOT NULL DEFAULT 'original_bytes' CHECK (retention IN ('original_bytes','excerpt_only','transcription','metadata_only')),
    display text NOT NULL DEFAULT 'excerpt' CHECK (display IN ('full','excerpt','link_only')),
    evidence_id uuid NOT NULL REFERENCES raw.evidence(id) ON DELETE RESTRICT,
    UNIQUE (reading_id,ordinal),
    UNIQUE (id,reading_id,document_id),
    FOREIGN KEY (reading_id,page_no) REFERENCES doc.page(reading_id,page_no) ON DELETE RESTRICT,
    CHECK ((char_start IS NULL AND char_end IS NULL) OR (char_start IS NOT NULL AND char_end IS NOT NULL AND char_end >= char_start))
);
CREATE TABLE doc.doc_table (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    reading_id uuid NOT NULL REFERENCES doc.parse_run(reading_id) ON DELETE RESTRICT,
    table_key text NOT NULL,
    document_id uuid NOT NULL REFERENCES doc.document(id) ON DELETE RESTRICT,
    passage_id uuid NOT NULL,
    pages integer[] NOT NULL DEFAULT '{}',
    title text,
    unit_source text,
    checks jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(checks) = 'object'),
    UNIQUE (reading_id,table_key),
    FOREIGN KEY (passage_id,reading_id,document_id) REFERENCES doc.passage(id,reading_id,document_id) ON DELETE RESTRICT
);
CREATE TABLE doc.table_cell (
    table_id uuid NOT NULL REFERENCES doc.doc_table(id) ON DELETE RESTRICT,
    r integer NOT NULL CHECK (r >= 0),
    c integer NOT NULL CHECK (c >= 0),
    text_raw text NOT NULL,
    symbol_raw text,
    value_num numeric CHECK (value_num > '-Infinity'::numeric AND value_num < 'Infinity'::numeric),
    value_status text CHECK (value_status IN ('observed','provisional','estimated_publisher')),
    missing_reason text CHECK (missing_reason IN ('not_observed','suppressed','not_applicable','not_yet_published')),
    missing_detail text,
    unit text,
    row_header text[],
    col_header text[],
    bbox numeric[] CHECK (doc.valid_box(bbox)),
    bbox_norm numeric[] CHECK (doc.valid_box(bbox_norm,true)),
    page_no integer CHECK (page_no > 0),
    strength text NOT NULL CHECK (strength IN ('text_layer_verified','native_verified','text_layer_unchecked','ocr_read','model_read','generated')),
    flags text[] NOT NULL DEFAULT '{}',
    evidence_id uuid REFERENCES raw.evidence(id) ON DELETE RESTRICT,
    PRIMARY KEY (table_id,r,c),
    CONSTRAINT table_cell_value_xor_reason CHECK (
        (value_num IS NOT NULL AND value_status IS NOT NULL AND missing_reason IS NULL)
        OR (value_num IS NULL AND value_status IS NULL AND missing_reason IS NOT NULL))
);
CREATE TABLE doc.chunk (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    reading_id uuid NOT NULL REFERENCES doc.parse_run(reading_id) ON DELETE RESTRICT,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    document_id uuid NOT NULL REFERENCES doc.document(id) ON DELETE RESTRICT,
    search_text text NOT NULL,
    heading_path text[] NOT NULL DEFAULT '{}',
    language text NOT NULL,
    search_cfg regconfig NOT NULL DEFAULT 'pg_catalog.simple'::regconfig,
    token_count integer NOT NULL CHECK (token_count >= 0),
    lex tsvector GENERATED ALWAYS AS (to_tsvector(search_cfg,search_text)) STORED,
    UNIQUE (reading_id,ordinal)
);
CREATE INDEX chunk_lex ON doc.chunk USING gin(lex);
-- Keep the GIN fallback for other configurations. Build BM25 only after DA's
-- actual language/index/query probe qualified the installed extension.
DO $$ DECLARE lang text; probe jsonb; BEGIN
    SELECT obj_description(oid,'pg_extension')::jsonb INTO probe
    FROM pg_extension WHERE extname='vector';
    IF probe->>'keyword_engine' = 'bm25' THEN
        FOREACH lang IN ARRAY ARRAY['english','german','hungarian','simple'] LOOP
            EXECUTE format('CREATE INDEX %I ON doc.chunk USING bm25(search_text)
                WITH (text_config=%L) WHERE search_cfg=%L::regconfig',
                'chunk_bm25_' || lang,lang,lang);
        END LOOP;
    END IF;
END $$;
CREATE TABLE doc.chunk_passage (
    chunk_id uuid NOT NULL REFERENCES doc.chunk(id) ON DELETE RESTRICT,
    passage_id uuid NOT NULL REFERENCES doc.passage(id) ON DELETE RESTRICT,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    char_start integer NOT NULL CHECK (char_start >= 0),
    char_end integer NOT NULL CHECK (char_end > char_start),
    PRIMARY KEY (chunk_id,passage_id),
    UNIQUE (chunk_id,ordinal)
);
CREATE FUNCTION doc.check_chunk_passage() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM doc.chunk c JOIN doc.passage p
        ON (c.reading_id,c.document_id) = (p.reading_id,p.document_id)
        WHERE c.id = NEW.chunk_id AND p.id = NEW.passage_id
          AND NEW.char_end <= char_length(c.search_text)) THEN
        RAISE EXCEPTION 'chunk/passages must share reading and document; offsets must fit chunk text' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER chunk_passage_match BEFORE INSERT ON doc.chunk_passage FOR EACH ROW EXECUTE FUNCTION doc.check_chunk_passage();
CREATE TABLE doc.chunk_embedding (
    chunk_id uuid NOT NULL REFERENCES doc.chunk(id) ON DELETE RESTRICT,
    model text NOT NULL,
    model_revision text NOT NULL,
    dimension integer NOT NULL CHECK (dimension > 0),
    input_digest text NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
    vec public.vector,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','ready','failed')),
    PRIMARY KEY (chunk_id,model,model_revision),
    CHECK ((state = 'ready' AND vec IS NOT NULL) OR (state <> 'ready' AND vec IS NULL)),
    CHECK (vec IS NULL OR public.vector_dims(vec) = dimension)
);
-- HNSW indexes require the registered model revision/dimension; F creates them then.
CREATE TABLE doc.reader_cell (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    reading_id uuid NOT NULL REFERENCES doc.parse_run(reading_id) ON DELETE RESTRICT,
    table_id uuid NOT NULL REFERENCES doc.doc_table(id) ON DELETE RESTRICT,
    r integer NOT NULL CHECK (r >= 0),
    c integer NOT NULL CHECK (c >= 0),
    page_no integer CHECK (page_no > 0),
    reader text NOT NULL,
    text text NOT NULL,
    value_norm numeric CHECK (value_norm > '-Infinity'::numeric AND value_norm < 'Infinity'::numeric),
    unit text,
    bbox numeric[] CHECK (doc.valid_box(bbox)),
    bbox_norm numeric[] CHECK (doc.valid_box(bbox_norm,true)),
    comparison_run_id uuid REFERENCES ops.run(id) ON DELETE RESTRICT,
    UNIQUE (reading_id,table_id,r,c),
    FOREIGN KEY (reading_id,page_no) REFERENCES doc.page(reading_id,page_no) ON DELETE RESTRICT
);

-- Representations must belong to the edition that their reading parsed.
CREATE FUNCTION doc.check_reading_document() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM core.reading r JOIN doc.document d ON d.edition_id = r.edition_id
        WHERE r.id = NEW.reading_id AND d.id = NEW.document_id) THEN
        RAISE EXCEPTION 'document must belong to reading edition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER passage_reading_document BEFORE INSERT ON doc.passage FOR EACH ROW EXECUTE FUNCTION doc.check_reading_document();
CREATE TRIGGER chunk_reading_document BEFORE INSERT ON doc.chunk FOR EACH ROW EXECUTE FUNCTION doc.check_reading_document();
ALTER TABLE entity.contract ADD CONSTRAINT contract_notice_document_fk FOREIGN KEY (notice_document_id) REFERENCES doc.document(id) ON DELETE RESTRICT;
ALTER TABLE fact.claim ADD CONSTRAINT claim_passage_fk FOREIGN KEY (passage_id) REFERENCES doc.passage(id) ON DELETE RESTRICT;
DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY['document','parse_run','page','passage','doc_table','table_cell','chunk','chunk_passage','chunk_embedding','reader_cell'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON doc.%I FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()',t);
    END LOOP;
END $$;
RESET ROLE;
