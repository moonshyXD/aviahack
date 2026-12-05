CREATE TABLE IF NOT EXISTS corpus.bootstrap_observations AS TABLE corpus.observations;
CREATE TABLE IF NOT EXISTS corpus.vault_receipts (
    capture_id uuid PRIMARY KEY REFERENCES rv.capture,
    fingerprint text NOT NULL
);
CREATE TABLE IF NOT EXISTS corpus.text_extraction (
    artifact_sha rv.sha NOT NULL REFERENCES rv.h_artifact,
    parser_version rv.label NOT NULL,
    fragment_count integer NOT NULL CHECK (fragment_count >= 0),
    status text GENERATED ALWAYS AS
        (CASE WHEN fragment_count = 0 THEN 'no_text' ELSE 'extracted' END) STORED,
    PRIMARY KEY (artifact_sha, parser_version)
);
INSERT INTO corpus.text_extraction (artifact_sha, parser_version, fragment_count)
SELECT artifact_sha, parser_version, count(*) FROM rv.fragment GROUP BY artifact_sha, parser_version
ON CONFLICT DO NOTHING;
