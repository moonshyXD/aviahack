CREATE TABLE IF NOT EXISTS sets (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    head uuid,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS runs (
    id uuid PRIMARY KEY,
    set_id uuid NOT NULL REFERENCES sets(id),
    parent_id uuid REFERENCES runs(id),
    operation_id uuid NOT NULL UNIQUE,
    fingerprint text NOT NULL,
    analysis_date date NOT NULL,
    report jsonb NOT NULL,
    materials jsonb NOT NULL,
    index_status text NOT NULL DEFAULT 'pending' CHECK (index_status IN ('ready', 'pending')),
    index_error text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS originals (
    sha256 text PRIMARY KEY,
    content bytea NOT NULL
);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS analysis_state bytea;
CREATE TABLE IF NOT EXISTS run_files (
    run_id uuid NOT NULL REFERENCES runs(id),
    name text NOT NULL,
    doc_id text,
    version text,
    sha256 text NOT NULL REFERENCES originals(sha256),
    PRIMARY KEY (run_id, name)
);
ALTER TABLE run_files ADD COLUMN IF NOT EXISTS provenance jsonb;
CREATE TABLE IF NOT EXISTS alerts (
    id uuid PRIMARY KEY,
    recipient text NOT NULL,
    run_id uuid NOT NULL REFERENCES runs(id),
    case_id text NOT NULL,
    reason text NOT NULL,
    source_file text NOT NULL,
    section_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    read_at timestamptz,
    UNIQUE (recipient, run_id, case_id)
);

CREATE TABLE IF NOT EXISTS editor_decisions (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    id uuid NOT NULL UNIQUE,
    run_id uuid NOT NULL REFERENCES runs(id),
    case_id text NOT NULL,
    editor text NOT NULL DEFAULT 'editor',
    action text NOT NULL CHECK (action IN ('accepted','rejected','modified','referred')),
    previous_id uuid REFERENCES editor_decisions(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    content jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS editor_decisions_case ON editor_decisions(run_id,case_id,seq);

CREATE TABLE IF NOT EXISTS search_snapshots (
    fingerprint text PRIMARY KEY,
    index_id uuid NOT NULL UNIQUE,
    ready boolean NOT NULL
);
ALTER TABLE search_snapshots ADD COLUMN IF NOT EXISTS probe_error text;

CREATE OR REPLACE VIEW run_overviews AS
SELECT r.id, r.set_id, r.parent_id, r.operation_id, r.fingerprint, r.analysis_date, r.report,
       CASE WHEN r.report->'retrieval'->>'snapshot_key' IS NULL THEN r.index_status
            WHEN ss.ready AND ss.probe_error IS NULL THEN 'ready' ELSE 'pending' END AS index_status,
       CASE WHEN ss.ready AND ss.probe_error IS NULL THEN NULL
            ELSE COALESCE(ss.probe_error, r.index_error) END AS index_error
FROM runs r LEFT JOIN search_snapshots ss ON ss.fingerprint = r.report->'retrieval'->>'snapshot_key';
