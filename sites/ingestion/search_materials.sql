WITH publications AS (
    SELECT DISTINCT ON (l.edition_hk, l.artifact_sha, c.record_source, a.language_code)
           l.edition_hk, l.artifact_sha, l.capture_id, c.observed_at, c.record_source, a.language_code,
           a.source_filename, a.source_url, a.s3_bucket, a.s3_key
    FROM rv.l_edition_artifact l
    JOIN rv.capture c USING (capture_id)
    JOIN rv.l_capture_artifact a USING (capture_id, artifact_sha, role)
    WHERE l.role = 'original'
    ORDER BY l.edition_hk, l.artifact_sha, c.record_source, a.language_code, c.observed_at DESC, l.capture_id
), ranked AS (
    SELECT p.*, observed_at = max(observed_at) OVER
        (PARTITION BY edition_hk, record_source, language_code) AS latest_observed
    FROM publications p
)
SELECT encode(rv.hk('search',encode(e.edition_hk,'hex'),encode(f.fragment_hk,'hex'),p.record_source,coalesce(p.language_code,'')),'hex') AS id,
       encode(e.edition_hk,'hex') AS edition_id, e.namespace, e.document_code AS doc_id, e.edition_key,
       encode(f.fragment_hk,'hex') AS fragment_id, encode(f.artifact_sha,'hex') AS artifact_sha,
       f.parser_version, f.locator_key, f.address, f.source_text AS text, s.title,
       p.record_source, p.language_code, p.latest_observed, to_char(p.observed_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS observed_at,
       p.source_filename, p.source_url, p.s3_bucket, p.s3_key
FROM ranked p
JOIN rv.h_edition e USING (edition_hk)
JOIN rv.l_edition_fragment l USING (edition_hk,capture_id,artifact_sha)
JOIN rv.fragment f USING (fragment_hk,artifact_sha,parser_version)
LEFT JOIN LATERAL (
    SELECT s.title FROM rv.s_edition s
    WHERE s.edition_hk=p.edition_hk AND s.capture_id=p.capture_id
    ORDER BY (s.evidence_role='card') DESC, s.evidence_sha LIMIT 1
) s ON true
ORDER BY e.edition_hk, f.fragment_hk
