CREATE SCHEMA IF NOT EXISTS corpus;
CREATE TABLE IF NOT EXISTS corpus.observations (
    fingerprint char(64) PRIMARY KEY,
    source text NOT NULL,
    reference text NOT NULL,
    filename text NOT NULL,
    number text,
    title text,
    file_url text,
    file_sha256 char(64) NOT NULL,
    file_key text NOT NULL,
    card_url text,
    card_sha256 char(64),
    card_key text,
    downloaded_at timestamptz,
    first_received_at timestamptz NOT NULL,
    last_received_at timestamptz NOT NULL
);
