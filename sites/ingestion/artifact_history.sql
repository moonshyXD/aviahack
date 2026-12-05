CREATE OR REPLACE FUNCTION rv.edition_artifact_scd2_at(known_at timestamptz)
RETURNS TABLE (
    edition_hk rv.sha, record_source text, source_reference text, artifact_role text,
    language_code text, version_hk rv.sha, valid_from timestamptz, valid_to timestamptz,
    is_current boolean, artifact_sha rv.sha, candidate_shas bytea[],
    replaced_by_artifact_sha rv.sha
)
LANGUAGE sql STABLE AS $$
    WITH observations AS (
        SELECT e.edition_hk, c.record_source, c.source_reference, a.role, a.language_code,
               c.observed_at, e.artifact_sha,
               rv.hk('edition-artifact-stream', encode(e.edition_hk, 'hex'),
                     c.record_source, c.source_reference, a.role, a.language_code) AS stream_key
        FROM rv.l_edition_artifact e
        JOIN rv.capture c USING (capture_id)
        JOIN rv.l_capture_artifact a USING (capture_id, artifact_sha, role)
        JOIN rv.h_artifact h USING (artifact_sha)
        WHERE greatest(c.observed_at, c.load_dts, e.load_dts, h.load_dts) <= known_at
    ), points AS (
        SELECT stream_key, edition_hk, record_source, source_reference, role, language_code,
               observed_at, array_agg(DISTINCT artifact_sha::bytea ORDER BY artifact_sha::bytea) AS hashes
        FROM observations
        GROUP BY stream_key, edition_hk, record_source, source_reference, role, language_code, observed_at
    ), compared AS (
        SELECT p.*, lag(hashes) OVER timeline AS previous_hashes
        FROM points p
        WINDOW timeline AS (PARTITION BY stream_key ORDER BY observed_at)
    ), versions AS (
        SELECT c.*, lead(observed_at) OVER timeline AS next_change,
               lead(hashes) OVER timeline AS next_hashes
        FROM compared c
        WHERE hashes IS DISTINCT FROM previous_hashes
        WINDOW timeline AS (PARTITION BY stream_key ORDER BY observed_at)
    )
    SELECT edition_hk, record_source::text, source_reference::text, role, language_code,
           rv.hk('edition-artifact-version', encode(stream_key, 'hex'),
                 extract(epoch FROM observed_at)::text,
                 array_to_string(ARRAY(SELECT encode(h, 'hex') FROM unnest(hashes) h), ','))::rv.sha,
           observed_at, next_change, next_change IS NULL,
           (CASE WHEN cardinality(hashes) = 1 THEN hashes[1] END)::rv.sha, hashes,
           (CASE WHEN cardinality(hashes) = 1 AND cardinality(next_hashes) = 1
                 THEN next_hashes[1] END)::rv.sha
    FROM versions;
$$;

CREATE OR REPLACE VIEW rv.s_edition_artifact_scd2 AS
SELECT * FROM rv.edition_artifact_scd2_at(statement_timestamp());
