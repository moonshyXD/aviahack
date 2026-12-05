BEGIN;

CREATE SCHEMA rv;
CREATE SCHEMA bv;
CREATE SCHEMA review;
CREATE SCHEMA mart;

CREATE DOMAIN rv.label AS text CHECK (btrim(VALUE) <> '');
CREATE DOMAIN rv.sha AS bytea CHECK (octet_length(VALUE) = 32);

CREATE FUNCTION rv.hk(VARIADIC parts text[]) RETURNS bytea
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
RETURN sha256(convert_to(array_to_json(parts)::text, 'UTF8'));

CREATE TABLE rv.h_document (
    namespace rv.label NOT NULL,
    document_code rv.label NOT NULL,
    document_hk rv.sha GENERATED ALWAYS AS (rv.hk('document', namespace, document_code)) STORED PRIMARY KEY,
    load_dts timestamptz NOT NULL DEFAULT transaction_timestamp(),
    record_source rv.label NOT NULL,
    UNIQUE (namespace, document_code)
);

CREATE TABLE rv.h_edition (
    namespace rv.label NOT NULL,
    document_code rv.label NOT NULL,
    edition_key rv.label NOT NULL,
    document_hk rv.sha GENERATED ALWAYS AS (rv.hk('document', namespace, document_code)) STORED REFERENCES rv.h_document,
    edition_hk rv.sha GENERATED ALWAYS AS (rv.hk('edition', namespace, document_code, edition_key)) STORED PRIMARY KEY,
    load_dts timestamptz NOT NULL DEFAULT transaction_timestamp(),
    record_source rv.label NOT NULL,
    UNIQUE (namespace, document_code, edition_key),
    UNIQUE (document_hk, edition_hk)
);

CREATE TABLE rv.h_artifact (
    artifact_sha rv.sha PRIMARY KEY,
    byte_count bigint NOT NULL CHECK (byte_count >= 0),
    load_dts timestamptz NOT NULL DEFAULT transaction_timestamp(),
    record_source rv.label NOT NULL
);

CREATE TABLE rv.h_model (
    authority rv.label NOT NULL,
    model_code rv.label NOT NULL,
    model_hk rv.sha GENERATED ALWAYS AS (rv.hk('model', authority, model_code)) STORED PRIMARY KEY,
    load_dts timestamptz NOT NULL DEFAULT transaction_timestamp(),
    record_source rv.label NOT NULL,
    UNIQUE (authority, model_code)
);

CREATE TABLE rv.capture (
    capture_id uuid PRIMARY KEY,
    record_source rv.label NOT NULL,
    source_event_key rv.label NOT NULL,
    source_reference rv.label NOT NULL,
    observed_at timestamptz NOT NULL,
    load_dts timestamptz NOT NULL DEFAULT transaction_timestamp(),
    source_first_seen_at timestamptz,
    source_last_seen_at timestamptz,
    CHECK ((source_first_seen_at IS NULL AND source_last_seen_at IS NULL)
        OR (source_first_seen_at IS NOT NULL AND source_last_seen_at IS NOT NULL
            AND source_first_seen_at <= source_last_seen_at AND observed_at = source_last_seen_at)),
    UNIQUE (record_source, source_event_key)
);

CREATE TABLE rv.l_capture_artifact (
    capture_id uuid NOT NULL REFERENCES rv.capture,
    artifact_sha rv.sha NOT NULL REFERENCES rv.h_artifact,
    role text NOT NULL CHECK (role IN ('original', 'card', 'catalog')),
    source_filename rv.label NOT NULL,
    source_url text,
    s3_bucket rv.label NOT NULL,
    s3_key rv.label NOT NULL,
    media_type rv.label NOT NULL,
    language_code text,
    downloaded_at timestamptz,
    PRIMARY KEY (capture_id, artifact_sha, role)
);

CREATE TABLE rv.l_edition_artifact (
    edition_hk rv.sha NOT NULL REFERENCES rv.h_edition,
    capture_id uuid NOT NULL,
    artifact_sha rv.sha NOT NULL,
    role text NOT NULL,
    load_dts timestamptz NOT NULL DEFAULT transaction_timestamp(),
    PRIMARY KEY (edition_hk, capture_id, artifact_sha, role),
    FOREIGN KEY (capture_id, artifact_sha, role) REFERENCES rv.l_capture_artifact
);

CREATE TABLE rv.s_edition (
    edition_hk rv.sha NOT NULL,
    capture_id uuid NOT NULL,
    evidence_sha rv.sha NOT NULL,
    evidence_role text NOT NULL,
    title text,
    document_type text,
    issued_on date,
    effective_from date,
    effective_until date,
    status_as_printed text,
    priority_as_printed text,
    technical_metadata jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(technical_metadata) = 'object'),
    created_for_testing boolean,
    hashdiff rv.sha GENERATED ALWAYS AS (rv.hk('edition-metadata', title, document_type,
        (issued_on - DATE '2000-01-01')::text, (effective_from - DATE '2000-01-01')::text,
        (effective_until - DATE '2000-01-01')::text, status_as_printed, priority_as_printed,
        technical_metadata::text, created_for_testing::text)) STORED,
    load_dts timestamptz NOT NULL DEFAULT transaction_timestamp(),
    PRIMARY KEY (edition_hk, capture_id, evidence_sha, evidence_role),
    FOREIGN KEY (edition_hk, capture_id, evidence_sha, evidence_role) REFERENCES rv.l_edition_artifact,
    CHECK (effective_until IS NULL OR effective_from IS NULL OR effective_until > effective_from)
);

CREATE TABLE rv.fragment (
    artifact_sha rv.sha NOT NULL REFERENCES rv.h_artifact,
    parser_version rv.label NOT NULL,
    locator_key rv.label NOT NULL,
    fragment_hk rv.sha GENERATED ALWAYS AS
        (rv.hk('fragment', encode(artifact_sha, 'hex'), parser_version, locator_key)) STORED PRIMARY KEY,
    address jsonb NOT NULL CHECK (jsonb_typeof(address) = 'object' AND address <> '{}'::jsonb),
    source_text text NOT NULL CHECK (source_text <> ''),
    UNIQUE (artifact_sha, parser_version, locator_key),
    UNIQUE (fragment_hk, artifact_sha, parser_version)
);

CREATE TABLE rv.quote (
    fragment_hk rv.sha NOT NULL REFERENCES rv.fragment,
    start_char integer NOT NULL CHECK (start_char >= 0),
    end_char integer NOT NULL CHECK (end_char > start_char),
    quote_hk rv.sha GENERATED ALWAYS AS
        (rv.hk('quote', encode(fragment_hk, 'hex'), start_char::text, end_char::text)) STORED PRIMARY KEY,
    UNIQUE (fragment_hk, start_char, end_char),
    UNIQUE (quote_hk, fragment_hk)
);

CREATE TABLE rv.l_edition_fragment (
    edition_hk rv.sha NOT NULL,
    capture_id uuid NOT NULL,
    artifact_sha rv.sha NOT NULL,
    role text NOT NULL,
    parser_version rv.label NOT NULL,
    fragment_hk rv.sha NOT NULL,
    PRIMARY KEY (edition_hk, capture_id, artifact_sha, role, parser_version, fragment_hk),
    FOREIGN KEY (edition_hk, capture_id, artifact_sha, role) REFERENCES rv.l_edition_artifact,
    FOREIGN KEY (fragment_hk, artifact_sha, parser_version) REFERENCES rv.fragment (fragment_hk, artifact_sha, parser_version)
);

CREATE FUNCTION rv.check_quote_range() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.end_char > (SELECT char_length(source_text) FROM rv.fragment WHERE fragment_hk = NEW.fragment_hk) THEN
        RAISE EXCEPTION 'Quote extends beyond its source fragment' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_range BEFORE INSERT ON rv.quote FOR EACH ROW EXECUTE FUNCTION rv.check_quote_range();

CREATE TABLE rv.l_reference (
    source_edition rv.sha NOT NULL,
    capture_id uuid NOT NULL,
    artifact_sha rv.sha NOT NULL,
    role text NOT NULL,
    parser_version rv.label NOT NULL,
    fragment_hk rv.sha NOT NULL,
    quote_hk rv.sha NOT NULL,
    relation_kind rv.label NOT NULL,
    target_literal rv.label NOT NULL,
    target_document rv.sha REFERENCES rv.h_document,
    target_edition rv.sha,
    target_locator_key rv.label,
    PRIMARY KEY (source_edition, capture_id, artifact_sha, role, quote_hk, relation_kind, target_literal),
    FOREIGN KEY (source_edition, capture_id, artifact_sha, role, parser_version, fragment_hk) REFERENCES rv.l_edition_fragment,
    FOREIGN KEY (quote_hk, fragment_hk) REFERENCES rv.quote (quote_hk, fragment_hk),
    FOREIGN KEY (target_document, target_edition) REFERENCES rv.h_edition (document_hk, edition_hk),
    CHECK (target_edition IS NULL OR target_document IS NOT NULL)
);

CREATE TABLE rv.l_applicability (
    edition_hk rv.sha NOT NULL,
    model_hk rv.sha NOT NULL REFERENCES rv.h_model,
    capture_id uuid NOT NULL,
    artifact_sha rv.sha NOT NULL,
    role text NOT NULL,
    parser_version rv.label NOT NULL,
    fragment_hk rv.sha NOT NULL,
    quote_hk rv.sha NOT NULL,
    scope_text rv.label NOT NULL,
    PRIMARY KEY (edition_hk, model_hk, capture_id, artifact_sha, role, quote_hk),
    FOREIGN KEY (edition_hk, capture_id, artifact_sha, role, parser_version, fragment_hk) REFERENCES rv.l_edition_fragment,
    FOREIGN KEY (quote_hk, fragment_hk) REFERENCES rv.quote (quote_hk, fragment_hk)
);

CREATE TABLE rv.l_clause_retention (
    amendment_edition rv.sha NOT NULL REFERENCES rv.h_edition,
    amendment_quote rv.sha NOT NULL REFERENCES rv.quote,
    prior_edition rv.sha NOT NULL REFERENCES rv.h_edition,
    prior_fragment rv.sha NOT NULL REFERENCES rv.fragment,
    validator_version rv.label NOT NULL,
    PRIMARY KEY (amendment_edition, amendment_quote, prior_edition, prior_fragment),
    CHECK (amendment_edition <> prior_edition)
);

CREATE FUNCTION rv.check_retention() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM rv.l_reference r JOIN rv.fragment f ON f.locator_key = r.target_locator_key
        WHERE r.source_edition = NEW.amendment_edition AND f.fragment_hk = NEW.prior_fragment
          AND r.quote_hk = NEW.amendment_quote AND r.relation_kind = 'retains' AND r.target_edition = NEW.prior_edition)
       OR NOT EXISTS (SELECT FROM rv.l_edition_fragment f WHERE f.edition_hk = NEW.prior_edition
        AND f.fragment_hk = NEW.prior_fragment) THEN
        RAISE EXCEPTION 'Missing explicit retention reference or target fragment' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_retention BEFORE INSERT ON rv.l_clause_retention FOR EACH ROW EXECUTE FUNCTION rv.check_retention();

CREATE TABLE bv.document_set (
    set_id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT transaction_timestamp()
);

CREATE TABLE bv.set_publication (
    set_id uuid NOT NULL REFERENCES bv.document_set,
    edition_hk rv.sha NOT NULL,
    capture_id uuid NOT NULL,
    artifact_sha rv.sha NOT NULL,
    role text NOT NULL,
    admitted_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    PRIMARY KEY (set_id, edition_hk, capture_id, artifact_sha, role),
    FOREIGN KEY (edition_hk, capture_id, artifact_sha, role) REFERENCES rv.l_edition_artifact
);

CREATE TABLE bv.rule_definition (
    rule_version rv.label NOT NULL,
    rule_id rv.label NOT NULL,
    required_basis_roles text[] NOT NULL CHECK (array_position(required_basis_roles, NULL) IS NULL),
    PRIMARY KEY (rule_version, rule_id)
);

CREATE TABLE bv.analysis_run (
    run_id uuid PRIMARY KEY,
    set_id uuid NOT NULL REFERENCES bv.document_set,
    analysis_date date NOT NULL,
    known_at timestamptz NOT NULL,
    rule_version rv.label NOT NULL,
    extractor_version rv.label NOT NULL,
    normalizer_version rv.label NOT NULL,
    created_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    sealed_at timestamptz
);

CREATE TABLE bv.run_input (
    run_id uuid NOT NULL REFERENCES bv.analysis_run,
    input_no integer NOT NULL CHECK (input_no > 0),
    edition_hk rv.sha NOT NULL,
    capture_id uuid NOT NULL,
    artifact_sha rv.sha NOT NULL,
    role text NOT NULL,
    parser_version rv.label NOT NULL,
    metadata_capture uuid NOT NULL,
    metadata_sha rv.sha NOT NULL,
    metadata_role text NOT NULL,
    applied_priority integer,
    membership text NOT NULL CHECK (membership IN ('selected', 'retained_clause', 'supporting')),
    validity_basis text NOT NULL DEFAULT 'source_interval' CHECK (validity_basis IN ('source_interval','undated_submission')),
    retained_fragment rv.sha,
    amending_input_no integer,
    amendment_quote rv.sha,
    PRIMARY KEY (run_id, input_no),
    UNIQUE (run_id, input_no, artifact_sha, parser_version),
    FOREIGN KEY (edition_hk, capture_id, artifact_sha, role) REFERENCES rv.l_edition_artifact,
    FOREIGN KEY (edition_hk, metadata_capture, metadata_sha, metadata_role) REFERENCES rv.s_edition,
    FOREIGN KEY (edition_hk,capture_id,artifact_sha,role,parser_version,retained_fragment) REFERENCES rv.l_edition_fragment,
    CHECK (amending_input_no <> input_no),
    CHECK ((membership = 'retained_clause' AND num_nonnulls(retained_fragment, amending_input_no, amendment_quote) = 3)
        OR (membership <> 'retained_clause' AND num_nonnulls(retained_fragment, amending_input_no, amendment_quote) = 0))
);

CREATE TABLE bv.run_quote (
    run_id uuid NOT NULL,
    input_no integer NOT NULL,
    artifact_sha rv.sha NOT NULL,
    parser_version rv.label NOT NULL,
    fragment_hk rv.sha NOT NULL,
    quote_hk rv.sha NOT NULL,
    PRIMARY KEY (run_id, input_no, quote_hk),
    FOREIGN KEY (run_id, input_no, artifact_sha, parser_version)
        REFERENCES bv.run_input (run_id, input_no, artifact_sha, parser_version),
    FOREIGN KEY (fragment_hk, artifact_sha, parser_version) REFERENCES rv.fragment (fragment_hk, artifact_sha, parser_version),
    FOREIGN KEY (quote_hk, fragment_hk) REFERENCES rv.quote (quote_hk, fragment_hk)
);

ALTER TABLE bv.run_input ADD FOREIGN KEY (run_id, amending_input_no, amendment_quote) REFERENCES bv.run_quote
    DEFERRABLE INITIALLY DEFERRED;

CREATE FUNCTION bv.check_fragment_membership() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM bv.run_input i JOIN rv.l_edition_fragment ef
            USING (edition_hk, capture_id, artifact_sha, role, parser_version)
        WHERE (i.run_id, i.input_no) = (NEW.run_id, NEW.input_no) AND ef.fragment_hk = NEW.fragment_hk
          AND (i.retained_fragment IS NULL OR i.retained_fragment = NEW.fragment_hk)
    ) THEN
        RAISE EXCEPTION 'Fragment lies outside the selected edition or retained clause' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_fragment BEFORE INSERT ON bv.run_quote FOR EACH ROW EXECUTE FUNCTION bv.check_fragment_membership();

CREATE TABLE bv.claim (
    run_id uuid NOT NULL,
    claim_id rv.label NOT NULL,
    input_no integer NOT NULL,
    quote_hk rv.sha NOT NULL,
    statement_no integer NOT NULL CHECK (statement_no > 0),
    subject rv.label NOT NULL,
    attribute rv.label NOT NULL,
    operator_code text,
    value_raw text,
    unit_raw text,
    normalized_value numeric,
    normalized_unit text,
    modality text,
    time_anchor text,
    scope jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(scope) = 'object'),
    PRIMARY KEY (run_id, claim_id),
    UNIQUE (run_id, input_no, quote_hk, statement_no),
    FOREIGN KEY (run_id, input_no, quote_hk) REFERENCES bv.run_quote
);

CREATE TABLE bv.finding (
    run_id uuid NOT NULL,
    case_id rv.label NOT NULL,
    claim_a rv.label NOT NULL,
    claim_b rv.label,
    verdict text NOT NULL CHECK (verdict IN ('conflict', 'compatible', 'stale_reference', 'needs_expert')),
    finding_type rv.label NOT NULL,
    severity rv.label NOT NULL,
    rule_id rv.label NOT NULL,
    reason rv.label NOT NULL,
    proposal rv.label,
    needs_expert boolean NOT NULL,
    confidence_label rv.label,
    confidence_score numeric CHECK (confidence_score BETWEEN 0 AND 1),
    PRIMARY KEY (run_id, case_id),
    FOREIGN KEY (run_id, claim_a) REFERENCES bv.claim,
    FOREIGN KEY (run_id, claim_b) REFERENCES bv.claim,
    CHECK (claim_a <> claim_b),
    CHECK (confidence_label IS NOT NULL OR confidence_score IS NOT NULL),
    CHECK (verdict <> 'conflict' OR claim_b IS NOT NULL OR finding_type = 'revision'),
    CHECK (verdict NOT IN ('conflict','stale_reference') OR proposal IS NOT NULL OR needs_expert),
    CHECK (verdict <> 'needs_expert' OR needs_expert)
);

CREATE TABLE bv.finding_basis (
    run_id uuid NOT NULL,
    case_id rv.label NOT NULL,
    input_no integer NOT NULL,
    quote_hk rv.sha NOT NULL,
    basis_role rv.label NOT NULL,
    PRIMARY KEY (run_id, case_id, input_no, quote_hk, basis_role),
    FOREIGN KEY (run_id, case_id) REFERENCES bv.finding,
    FOREIGN KEY (run_id, input_no, quote_hk) REFERENCES bv.run_quote
);

CREATE TABLE review.decision_event (
    event_id uuid PRIMARY KEY,
    event_sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    run_id uuid NOT NULL,
    case_id rv.label NOT NULL,
    actor_ref rv.label NOT NULL,
    action text NOT NULL CHECK (action IN ('accept', 'reject', 'edit')),
    edited_proposal rv.label,
    comment_text text,
    decided_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    FOREIGN KEY (run_id, case_id) REFERENCES bv.finding,
    CHECK ((action = 'edit') = (edited_proposal IS NOT NULL))
);

CREATE FUNCTION bv.input_known_at_cutoff() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    snapshot bv.analysis_run%ROWTYPE;
    metadata rv.s_edition%ROWTYPE;
BEGIN
    SELECT * INTO STRICT snapshot FROM bv.analysis_run WHERE run_id = NEW.run_id;
    IF EXISTS (
        SELECT FROM (VALUES (NEW.capture_id,NEW.artifact_sha,NEW.role),
                            (NEW.metadata_capture,NEW.metadata_sha,NEW.metadata_role)) AS witness(cap,sha,role)
        WHERE NOT EXISTS (SELECT FROM bv.set_publication p WHERE (p.set_id,p.edition_hk,p.capture_id,p.artifact_sha,p.role) =
          (snapshot.set_id,NEW.edition_hk,witness.cap,witness.sha,witness.role) AND p.admitted_at <= snapshot.created_at)
    ) THEN
        RAISE EXCEPTION 'Publication was not admitted to this set' USING ERRCODE = '23503';
    END IF;
    SELECT * INTO STRICT metadata FROM rv.s_edition WHERE (edition_hk,capture_id,evidence_sha,evidence_role) =
         (NEW.edition_hk,NEW.metadata_capture,NEW.metadata_sha,NEW.metadata_role);
    IF NEW.membership = 'selected' AND (
        (metadata.effective_from IS NULL) <> (NEW.validity_basis = 'undated_submission')
        OR metadata.effective_from > snapshot.analysis_date OR metadata.effective_until <= snapshot.analysis_date
    ) THEN
        RAISE EXCEPTION 'Selected edition outside its documented period or missing date basis' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT FROM rv.capture
        WHERE capture_id IN (NEW.capture_id, NEW.metadata_capture)
          AND greatest(observed_at, load_dts) > snapshot.known_at
    ) OR EXISTS (
        SELECT FROM rv.l_edition_artifact WHERE (edition_hk, capture_id, artifact_sha, role) =
            (NEW.edition_hk, NEW.capture_id, NEW.artifact_sha, NEW.role) AND load_dts > snapshot.known_at
    ) OR metadata.load_dts > snapshot.known_at THEN
        RAISE EXCEPTION 'Source evidence was not yet known at the run cutoff' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_cutoff BEFORE INSERT ON bv.run_input FOR EACH ROW EXECUTE FUNCTION bv.input_known_at_cutoff();

CREATE FUNCTION rv.prevent_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = '55000';
END;
$$;

CREATE FUNCTION bv.check_run_state() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    published timestamptz;
BEGIN
    SELECT sealed_at INTO STRICT published FROM bv.analysis_run WHERE run_id = NEW.run_id FOR SHARE;
    IF (published IS NOT NULL) <> (TG_TABLE_SCHEMA = 'review') THEN
        RAISE EXCEPTION 'Run state does not allow this insert' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION bv.seal_run() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.sealed_at IS NOT NULL THEN
            RAISE EXCEPTION 'Create the manifest before sealing it' USING ERRCODE = '55000';
        END IF;
    ELSIF OLD.sealed_at IS NOT NULL OR NEW.sealed_at IS NULL
          OR NEW.sealed_at < OLD.created_at
          OR (to_jsonb(OLD) - 'sealed_at') <> (to_jsonb(NEW) - 'sealed_at')
          OR NOT EXISTS (SELECT FROM bv.run_input WHERE run_id = OLD.run_id) THEN
        RAISE EXCEPTION 'Only sealing a populated open run is allowed' USING ERRCODE = '55000';
    ELSIF EXISTS (
        SELECT FROM bv.run_input i WHERE i.run_id = OLD.run_id AND i.membership = 'retained_clause'
        AND NOT EXISTS (SELECT FROM bv.run_input a JOIN rv.l_clause_retention t ON t.amendment_edition = a.edition_hk
                         WHERE (a.run_id,a.input_no) = (i.run_id,i.amending_input_no) AND a.membership = 'selected'
                           AND (t.amendment_quote,t.prior_edition,t.prior_fragment) =
                               (i.amendment_quote,i.edition_hk,i.retained_fragment))
    ) OR EXISTS (
        SELECT FROM bv.finding f WHERE f.run_id = OLD.run_id AND f.claim_b IS NULL
          AND f.verdict IN ('conflict','stale_reference')
          AND NOT EXISTS (SELECT FROM bv.finding_basis b WHERE (b.run_id,b.case_id) = (f.run_id,f.case_id)
                            AND b.basis_role = 'revision')
    ) THEN
        RAISE EXCEPTION 'Missing selected amendment or edition evidence' USING ERRCODE = '23514';
    ELSIF EXISTS (
        SELECT FROM bv.finding f LEFT JOIN bv.rule_definition d
            ON (d.rule_version,d.rule_id) = (OLD.rule_version,f.rule_id)
        WHERE f.run_id = OLD.run_id AND (d.rule_id IS NULL OR EXISTS (
            SELECT FROM unnest(d.required_basis_roles) need(role) WHERE NOT EXISTS (
                SELECT FROM bv.finding_basis b WHERE (b.run_id,b.case_id,b.basis_role) = (f.run_id,f.case_id,need.role)
            )
        ))
    ) THEN
        RAISE EXCEPTION 'Unknown rule or missing required evidence role' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER seal_run BEFORE INSERT OR UPDATE ON bv.analysis_run FOR EACH ROW EXECUTE FUNCTION bv.seal_run();
CREATE TRIGGER keep_run BEFORE DELETE OR TRUNCATE ON bv.analysis_run FOR EACH STATEMENT EXECUTE FUNCTION rv.prevent_rewrite();

DO $$
DECLARE
    t regclass;
BEGIN
    FOR t IN SELECT c.oid::regclass FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname IN ('rv','bv','review') AND c.relkind = 'r' AND c.oid <> 'bv.analysis_run'::regclass
    LOOP
        EXECUTE format('CREATE TRIGGER keep_rows BEFORE UPDATE OR DELETE OR TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION rv.prevent_rewrite()', t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['bv.run_input'::regclass, 'bv.run_quote'::regclass, 'bv.claim'::regclass,
                'bv.finding'::regclass, 'bv.finding_basis'::regclass, 'review.decision_event'::regclass]
    LOOP
        EXECUTE format('CREATE TRIGGER check_run_state BEFORE INSERT ON %s FOR EACH ROW EXECUTE FUNCTION bv.check_run_state()', t);
    END LOOP;
END;
$$;

CREATE INDEX reference_target ON rv.l_reference (target_document, target_edition);
CREATE INDEX edition_inputs ON bv.run_input (edition_hk, run_id);
CREATE INDEX capture_observed ON rv.capture (record_source, source_reference, observed_at DESC);
CREATE INDEX finding_decisions ON review.decision_event (run_id, case_id, event_sequence);

CREATE FUNCTION rv.publications_at(edition rv.sha, source_name text, artifact_role text, lang text, cutoff timestamptz)
RETURNS TABLE(capture_id uuid, artifact_sha rv.sha, observed_at timestamptz)
LANGUAGE sql STABLE AS $$
    WITH candidates AS (
        SELECT c.capture_id, a.artifact_sha, c.observed_at,
               dense_rank() OVER (ORDER BY c.observed_at DESC) AS position
        FROM rv.l_edition_artifact a JOIN rv.capture c USING (capture_id)
        JOIN rv.l_capture_artifact f USING (capture_id, artifact_sha, role)
        WHERE a.edition_hk = edition AND c.record_source = source_name AND a.role = artifact_role
          AND f.language_code IS NOT DISTINCT FROM lang AND greatest(c.observed_at, c.load_dts, a.load_dts) <= cutoff
    )
    SELECT capture_id, artifact_sha, observed_at FROM candidates WHERE position = 1;
$$;

CREATE VIEW mart.documents AS
SELECT i.run_id, i.input_no, h.namespace, h.document_code AS doc_id, h.document_hk, h.edition_hk,
       h.edition_key, s.title, s.document_type AS doc_type, s.issued_on AS version_date,
       s.effective_from, s.effective_until, s.status_as_printed, i.applied_priority AS priority_level,
       s.created_for_testing, a.source_filename, a.source_url, a.s3_bucket, a.s3_key,
       i.artifact_sha, a.language_code, c.record_source, c.observed_at, a.downloaded_at,
       i.membership, i.validity_basis, i.amending_input_no, i.amendment_quote, i.retained_fragment,
       i.metadata_capture, i.metadata_sha, i.metadata_role
FROM bv.run_input i
JOIN bv.analysis_run r ON r.run_id = i.run_id AND r.sealed_at IS NOT NULL
JOIN rv.h_edition h ON h.edition_hk = i.edition_hk
JOIN rv.s_edition s ON (s.edition_hk, s.capture_id, s.evidence_sha, s.evidence_role) =
                       (i.edition_hk, i.metadata_capture, i.metadata_sha, i.metadata_role)
JOIN rv.l_capture_artifact a ON (a.capture_id, a.artifact_sha, a.role) = (i.capture_id, i.artifact_sha, i.role)
JOIN rv.capture c ON c.capture_id = i.capture_id;

CREATE VIEW mart.quotes AS
SELECT q.run_id, q.input_no, q.quote_hk, d.namespace, d.doc_id, d.edition_key, d.source_filename,
       d.artifact_sha, d.s3_bucket, d.s3_key, d.source_url, f.address AS location, f.parser_version,
       p.start_char, p.end_char, substr(f.source_text, p.start_char + 1, p.end_char - p.start_char) AS quote
FROM bv.run_quote q
JOIN mart.documents d USING (run_id, input_no)
JOIN rv.quote p USING (quote_hk)
JOIN rv.fragment f ON f.fragment_hk = p.fragment_hk;

CREATE VIEW mart.claims AS
SELECT c.*, q.namespace, q.doc_id, q.edition_key, q.source_filename, q.location, q.quote
FROM bv.claim c JOIN mart.quotes q USING (run_id, input_no, quote_hk);

CREATE VIEW mart.findings AS
SELECT f.*, r.set_id, r.analysis_date, r.known_at, r.rule_version, r.extractor_version, r.normalizer_version
FROM bv.finding f JOIN bv.analysis_run r USING (run_id) WHERE r.sealed_at IS NOT NULL;

CREATE VIEW mart.conflicts AS
SELECT run_id, case_id AS conflict_id, claim_a, claim_b, finding_type AS type, severity,
       rule_id AS rule_applied, reason, proposal, needs_expert, confidence_label, confidence_score AS confidence
FROM mart.findings WHERE verdict IN ('conflict','stale_reference');

CREATE VIEW mart.finding_evidence AS
WITH primary_and_basis AS (
    SELECT f.run_id, f.case_id, c.input_no, c.quote_hk, 'claim_a' AS basis_role
    FROM bv.finding f JOIN bv.claim c ON (c.run_id,c.claim_id) = (f.run_id,f.claim_a)
    UNION ALL
    SELECT f.run_id, f.case_id, c.input_no, c.quote_hk, 'claim_b' AS basis_role
    FROM bv.finding f JOIN bv.claim c ON (c.run_id,c.claim_id) = (f.run_id,f.claim_b)
    UNION ALL
    SELECT run_id, case_id, input_no, quote_hk, basis_role FROM bv.finding_basis
), evidence AS (
    SELECT * FROM primary_and_basis
    UNION
    SELECT p.run_id, p.case_id, i.amending_input_no, i.amendment_quote, 'amendment'
    FROM primary_and_basis p JOIN bv.run_input i USING (run_id,input_no) WHERE i.membership = 'retained_clause'
)
SELECT e.case_id, e.basis_role, q.* FROM evidence e JOIN mart.quotes q USING (run_id, input_no, quote_hk);

CREATE FUNCTION rv.edition_scd2_at(known_at timestamptz)
RETURNS TABLE (
    edition_hk rv.sha, record_source text, evidence_role text, language_code text,
    version_hk rv.sha, valid_from timestamptz, valid_to timestamptz, is_current boolean,
    hashdiff rv.sha, candidate_hashes bytea[], title text, document_type text, issued_on date,
    effective_from date, effective_until date, status_as_printed text, priority_as_printed text,
    technical_metadata jsonb, created_for_testing boolean
)
LANGUAGE sql STABLE AS $$
    WITH observations AS (
        SELECT s.*, c.record_source, c.observed_at, f.language_code,
               rv.hk('edition-metadata-stream', encode(s.edition_hk, 'hex'),
                     c.record_source, s.evidence_role, f.language_code) AS stream_key
        FROM rv.s_edition s
        JOIN rv.capture c USING (capture_id)
        JOIN rv.l_edition_artifact a ON (a.edition_hk,a.capture_id,a.artifact_sha,a.role) =
                                        (s.edition_hk,s.capture_id,s.evidence_sha,s.evidence_role)
        JOIN rv.l_capture_artifact f ON (f.capture_id,f.artifact_sha,f.role) = (a.capture_id,a.artifact_sha,a.role)
        WHERE greatest(c.observed_at, c.load_dts, a.load_dts, s.load_dts) <= known_at
    ), points AS (
        SELECT stream_key, observed_at,
               array_agg(DISTINCT hashdiff::bytea ORDER BY hashdiff::bytea) AS hashes
        FROM observations GROUP BY stream_key, observed_at
    ), compared AS (
        SELECT p.*, lag(hashes) OVER (PARTITION BY stream_key ORDER BY observed_at) AS previous_hashes
        FROM points p
    ), versions AS (
        SELECT c.*, lead(observed_at) OVER (PARTITION BY stream_key ORDER BY observed_at) AS next_change
        FROM compared c WHERE hashes IS DISTINCT FROM previous_hashes
    ), witnesses AS (
        SELECT DISTINCT ON (stream_key, observed_at) stream_key, observed_at, edition_hk, record_source,
               evidence_role, language_code, capture_id, evidence_sha, hashdiff
        FROM observations ORDER BY stream_key, observed_at, capture_id, evidence_sha
    )
    SELECT o.edition_hk, o.record_source::text, o.evidence_role, o.language_code,
           rv.hk('edition-scd2', encode(v.stream_key,'hex'), extract(epoch FROM v.observed_at)::text,
                 array_to_string(ARRAY(SELECT encode(h,'hex') FROM unnest(v.hashes) h), ','))::rv.sha,
           v.observed_at, v.next_change, v.next_change IS NULL,
           CASE WHEN cardinality(v.hashes)=1 THEN o.hashdiff END, v.hashes,
           s.title, s.document_type, s.issued_on, s.effective_from, s.effective_until,
           s.status_as_printed, s.priority_as_printed, s.technical_metadata, s.created_for_testing
    FROM versions v
    JOIN witnesses o USING (stream_key, observed_at)
    LEFT JOIN rv.s_edition s ON cardinality(v.hashes)=1 AND
        (s.edition_hk,s.capture_id,s.evidence_sha,s.evidence_role) = (o.edition_hk,o.capture_id,o.evidence_sha,o.evidence_role);
$$;

CREATE VIEW rv.s_edition_scd2 AS SELECT * FROM rv.edition_scd2_at(statement_timestamp());

COMMIT;
