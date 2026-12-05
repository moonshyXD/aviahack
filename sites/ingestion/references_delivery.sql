CREATE TABLE IF NOT EXISTS corpus.reference_extraction (
    source_edition rv.sha NOT NULL,
    capture_id uuid NOT NULL,
    artifact_sha rv.sha NOT NULL,
    role text NOT NULL,
    parser_version rv.label NOT NULL,
    extractor_version rv.label NOT NULL,
    load_dts timestamptz NOT NULL DEFAULT transaction_timestamp(),
    PRIMARY KEY (source_edition, capture_id, artifact_sha, role, parser_version, extractor_version),
    FOREIGN KEY (source_edition, capture_id, artifact_sha, role) REFERENCES rv.l_edition_artifact
);

CREATE TABLE IF NOT EXISTS rv.s_reference_target (
    source_edition rv.sha NOT NULL,
    capture_id uuid NOT NULL,
    artifact_sha rv.sha NOT NULL,
    role text NOT NULL,
    parser_version rv.label NOT NULL,
    quote_hk rv.sha NOT NULL,
    relation_kind rv.label NOT NULL,
    target_literal rv.label NOT NULL,
    extractor_version rv.label NOT NULL,
    target_namespace rv.label,
    target_code rv.label,
    target_edition_key rv.label,
    target_locator_key rv.label,
    PRIMARY KEY (source_edition, capture_id, artifact_sha, role, quote_hk, relation_kind, target_literal,
                 extractor_version),
    FOREIGN KEY (source_edition, capture_id, artifact_sha, role, quote_hk, relation_kind, target_literal)
        REFERENCES rv.l_reference,
    FOREIGN KEY (source_edition, capture_id, artifact_sha, role, parser_version, extractor_version)
        REFERENCES corpus.reference_extraction
);

CREATE OR REPLACE VIEW rv.reference_observations AS
WITH identified AS (
    SELECT r.source_edition, r.capture_id, r.artifact_sha, r.role, r.parser_version, r.fragment_hk, r.quote_hk,
           r.relation_kind, r.target_literal, t.extractor_version,
           t.target_namespace, t.target_code, t.target_edition_key,
           COALESCE(r.target_locator_key, t.target_locator_key) AS target_locator_key,
           COALESCE(r.target_document, d.document_hk) AS resolved_target_document,
           COALESCE(r.target_edition, e.edition_hk) AS resolved_target_edition
    FROM rv.l_reference r
    LEFT JOIN rv.s_reference_target t
        USING (source_edition, capture_id, artifact_sha, role, quote_hk, relation_kind, target_literal)
    LEFT JOIN rv.h_document d ON d.namespace = t.target_namespace AND d.document_code = t.target_code
    LEFT JOIN rv.h_edition e ON e.document_hk = COALESCE(r.target_document, d.document_hk)
                            AND e.edition_key = t.target_edition_key
), located AS (
    SELECT i.*, CASE WHEN (
        SELECT count(DISTINCT l.fragment_hk)
        FROM rv.l_edition_fragment l JOIN rv.fragment target USING (fragment_hk)
        WHERE l.edition_hk = i.resolved_target_edition AND target.locator_key = i.target_locator_key
    ) = 1 THEN i.target_locator_key END AS resolved_target_locator_key
    FROM identified i
)
SELECT r.*, q.start_char, q.end_char, f.locator_key AS source_locator, f.address AS source_address,
       substring(f.source_text FROM q.start_char + 1 FOR q.end_char - q.start_char) AS quote,
       c.record_source, c.observed_at,
       CASE
           WHEN r.resolved_target_document IS NULL THEN 'unresolved_document'
           WHEN r.target_edition_key IS NOT NULL AND r.resolved_target_edition IS NULL THEN 'unresolved_edition'
           WHEN r.target_locator_key IS NOT NULL AND r.resolved_target_locator_key IS NULL THEN 'unresolved_locator'
           ELSE 'resolved'
       END AS resolution_status,
       a.source_filename, a.source_url, a.s3_bucket, a.s3_key
FROM located r
JOIN rv.quote q ON q.quote_hk = r.quote_hk AND q.fragment_hk = r.fragment_hk
JOIN rv.fragment f ON f.fragment_hk = r.fragment_hk
JOIN rv.capture c ON c.capture_id = r.capture_id
JOIN rv.l_capture_artifact a ON (a.capture_id, a.artifact_sha, a.role) = (r.capture_id, r.artifact_sha, r.role);

CREATE OR REPLACE VIEW rv.document_reference_edges AS
WITH publication_captures AS (
    SELECT a.edition_hk, a.capture_id, a.artifact_sha, a.role, c.observed_at,
           max(c.observed_at) OVER (PARTITION BY v.version_hk) AS latest_observed_at
    FROM rv.s_edition_artifact_scd2 v
    JOIN rv.l_edition_artifact a ON a.edition_hk = v.edition_hk
                               AND a.artifact_sha = v.artifact_sha AND a.role = v.artifact_role
    JOIN rv.capture c ON c.capture_id = a.capture_id AND c.record_source = v.record_source
                     AND c.source_reference = v.source_reference
    JOIN rv.l_capture_artifact p ON (p.capture_id, p.artifact_sha, p.role) = (a.capture_id, a.artifact_sha, a.role)
                                AND p.language_code IS NOT DISTINCT FROM v.language_code
    JOIN rv.h_artifact h ON h.artifact_sha = a.artifact_sha
    WHERE v.is_current AND c.observed_at >= v.valid_from
      AND greatest(c.observed_at, c.load_dts, a.load_dts, h.load_dts) <= statement_timestamp()
)
SELECT DISTINCT r.source_edition, e.document_hk AS source_document, e.namespace AS source_namespace,
       e.document_code AS source_document_code, e.edition_key AS source_edition_key,
       d.document_hk AS target_document, d.namespace AS target_namespace,
       d.document_code AS target_document_code, r.relation_kind
FROM rv.reference_observations r
JOIN publication_captures p ON (p.edition_hk, p.capture_id, p.artifact_sha, p.role) =
                              (r.source_edition, r.capture_id, r.artifact_sha, r.role)
                          AND p.observed_at = p.latest_observed_at
JOIN rv.h_edition e ON e.edition_hk = r.source_edition
JOIN rv.h_document d ON d.document_hk = r.resolved_target_document
WHERE r.extractor_version IS NULL OR r.extractor_version = (
    SELECT x.extractor_version FROM corpus.reference_extraction x
    WHERE (x.source_edition, x.capture_id, x.artifact_sha, x.role, x.parser_version) =
          (r.source_edition, r.capture_id, r.artifact_sha, r.role, r.parser_version)
    ORDER BY x.load_dts DESC, x.extractor_version DESC
    LIMIT 1
);
