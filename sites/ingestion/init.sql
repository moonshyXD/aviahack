\getenv meta_password AIRFLOW_DB_PASSWORD
\getenv writer_password CORPUS_DB_PASSWORD
SELECT format('CREATE ROLE airflow_meta LOGIN PASSWORD %L', :'meta_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'airflow_meta') \gexec
SELECT format('CREATE ROLE corpus_ingest LOGIN PASSWORD %L', :'writer_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'corpus_ingest') \gexec
SELECT 'CREATE DATABASE airflow OWNER airflow_meta'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow') \gexec
\ir schema.sql
GRANT USAGE ON SCHEMA corpus TO corpus_ingest;
GRANT SELECT, INSERT, UPDATE ON corpus.observations TO corpus_ingest;
SELECT to_regnamespace('rv') IS NULL AS install_vault \gset
\if :install_vault
\ir data_vault.sql
\endif
\ir vault_delivery.sql
\ir artifact_history.sql
\ir references_delivery.sql
GRANT SELECT ON corpus.bootstrap_observations TO corpus_ingest;
GRANT SELECT, INSERT ON corpus.vault_receipts, corpus.text_extraction, corpus.reference_extraction TO corpus_ingest;
GRANT USAGE ON SCHEMA rv TO corpus_ingest;
GRANT SELECT, INSERT ON rv.h_document, rv.h_edition, rv.h_artifact, rv.capture,
    rv.l_capture_artifact, rv.l_edition_artifact, rv.s_edition, rv.fragment, rv.l_edition_fragment,
    rv.quote, rv.l_reference, rv.s_reference_target TO corpus_ingest;
GRANT SELECT ON rv.reference_observations, rv.document_reference_edges TO corpus_ingest;
\getenv reader_password CORPUS_MCP_PASSWORD
SELECT format('CREATE ROLE corpus_mcp LOGIN PASSWORD %L', :'reader_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='corpus_mcp') \gexec
ALTER ROLE corpus_mcp SET default_transaction_read_only = on;
CREATE OR REPLACE VIEW corpus.mcp_fragments AS
SELECT fragment_hk, artifact_sha, parser_version, locator_key, address, source_text FROM rv.fragment;
GRANT USAGE ON SCHEMA corpus TO corpus_mcp;
GRANT SELECT ON corpus.mcp_fragments TO corpus_mcp;
