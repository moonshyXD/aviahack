\set ON_ERROR_STOP on
BEGIN;

CREATE FUNCTION pg_temp.expect(ok boolean, label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF ok IS NOT TRUE THEN RAISE EXCEPTION 'FAILED: %', label; END IF;
    RAISE NOTICE 'OK: %', label;
END;
$$;
CREATE FUNCTION pg_temp.reject(statement text, expected text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    BEGIN
        EXECUTE statement;
    EXCEPTION WHEN OTHERS THEN
        IF SQLSTATE = expected THEN RAISE NOTICE 'OK: rejected with %', expected; RETURN; END IF;
        RAISE;
    END;
    RAISE EXCEPTION 'Expected SQLSTATE % for %', expected, statement;
END;
$$;

CREATE TEMP TABLE samples AS
WITH names(doc, edition, filename, section_id, effective_from, effective_until) AS (VALUES
    ('I82','1','instruktsiya_tsekh.txt','2.1',DATE '2025-01-01',NULL::date),
    ('I31','1','instruktsiya_sklad.txt','2.1',DATE '2025-01-01',NULL::date),
    ('R47','1','reglament.txt','1.1',DATE '2025-01-01',NULL::date),
    ('P26','1','prilozhenie_pervoe.txt','3.1',DATE '2025-01-01',DATE '2026-04-01'),
    ('P26','2','prilozhenie_vtoroe.txt','3.1',DATE '2026-04-01',NULL::date)
), bytes AS (
    SELECT n.*, pg_read_binary_file('/tmp/vault-fixtures/' || filename) AS body FROM names n
), anchored AS (
    SELECT b.*, sha256(body) AS sha, t.line, t.line_no,
           rv.hk('edition','fixture:T1',doc,edition) AS ed,
           md5('fixture:' || filename)::uuid AS cap
    FROM bytes b CROSS JOIN LATERAL
        regexp_split_to_table(convert_from(body,'UTF8'), E'\n') WITH ORDINALITY AS t(line,line_no)
    WHERE starts_with(t.line, section_id || '. ')
), ids AS (
    SELECT a.*, rv.hk('fragment',encode(sha,'hex'),'txt/v1','line:' || line_no) AS frag FROM anchored a
)
SELECT i.*, rv.hk('quote',encode(frag,'hex'),'0',char_length(line)::text) AS qt FROM ids i;

SELECT pg_temp.expect(count(*) = 5, 'five anchored TXT originals') FROM samples;
INSERT INTO rv.h_document(namespace,document_code,record_source) SELECT DISTINCT 'fixture:T1',doc,'fixture' FROM samples;
INSERT INTO rv.h_document(namespace,document_code,record_source) VALUES ('other:set','I82','manual');
SELECT pg_temp.expect(count(DISTINCT document_hk) = 2,'same code in different sets') FROM rv.h_document WHERE document_code='I82';
INSERT INTO rv.h_edition(namespace,document_code,edition_key,record_source) SELECT 'fixture:T1',doc,edition,'fixture' FROM samples;
INSERT INTO rv.h_artifact SELECT sha,octet_length(body),'2026-03-15','fixture' FROM samples ON CONFLICT DO NOTHING;
INSERT INTO rv.h_artifact SELECT sha,octet_length(body),'2026-03-15','fixture' FROM samples ON CONFLICT DO NOTHING;
SELECT pg_temp.expect(count(*) = 5,'byte-identical replay uses five artifacts') FROM rv.h_artifact;
INSERT INTO rv.capture SELECT cap,'fixture',filename,filename,'2026-03-15','2026-03-16' FROM samples;
INSERT INTO rv.l_capture_artifact(capture_id, artifact_sha, role, source_filename, s3_bucket, s3_key, media_type)
SELECT cap,sha,'original',filename,'fixture-bucket',encode(sha,'hex'),'text/plain' FROM samples;
INSERT INTO rv.l_edition_artifact SELECT ed,cap,sha,'original','2026-03-16' FROM samples;
INSERT INTO rv.s_edition(edition_hk,capture_id,evidence_sha,evidence_role,title,document_type,
                          effective_from,effective_until,created_for_testing,load_dts)
SELECT ed,cap,sha,'original',doc,CASE doc WHEN 'R47' THEN 'regulation' WHEN 'P26' THEN 'appendix' ELSE 'instruction' END,
       effective_from,effective_until,true,'2026-03-16' FROM samples;
INSERT INTO rv.fragment(artifact_sha,parser_version,locator_key,address,source_text)
SELECT sha,'txt/v1','line:' || line_no,jsonb_build_object('line',line_no,'section',section_id),line FROM samples;
INSERT INTO rv.quote(fragment_hk,start_char,end_char) SELECT frag,0,char_length(line) FROM samples;
INSERT INTO rv.l_edition_fragment SELECT ed,cap,sha,'original','txt/v1',frag FROM samples;
SELECT pg_temp.reject('INSERT INTO rv.quote(fragment_hk,start_char,end_char) SELECT frag,1,100000 FROM samples LIMIT 1','23514');

CREATE TEMP TABLE moments(run_id,as_of) AS VALUES (md5('before')::uuid,DATE '2026-03-31'), (md5('after')::uuid,DATE '2026-04-01');
INSERT INTO bv.document_set(set_id) VALUES (md5('T1')::uuid),(md5('other')::uuid),(md5('amendment')::uuid);
INSERT INTO bv.set_publication(set_id,edition_hk,capture_id,artifact_sha,role)
SELECT md5('T1')::uuid,ed,cap,sha,'original' FROM samples;
INSERT INTO bv.rule_definition VALUES ('rules/fixture','specific_exception',ARRAY['exception']),('r','trace_retained',ARRAY[]::text[]);
INSERT INTO bv.analysis_run(run_id,set_id,analysis_date,known_at,rule_version,extractor_version,normalizer_version)
SELECT run_id,md5('T1')::uuid,as_of,'2026-04-02','rules/fixture','extract/fixture','units/fixture' FROM moments;
INSERT INTO bv.analysis_run(run_id,set_id,analysis_date,known_at,rule_version,extractor_version,normalizer_version)
VALUES (md5('other-run')::uuid,md5('other')::uuid,'2026-04-01',now(),'r','e','n');
SELECT pg_temp.reject($q$INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,parser_version,
    metadata_capture,metadata_sha,metadata_role,membership) SELECT md5('other-run')::uuid,1,ed,cap,sha,'original','txt/v1',cap,sha,
    'original','selected' FROM samples WHERE doc='I82'$q$, '23503');
SELECT pg_temp.reject($q$INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,parser_version,
    metadata_capture,metadata_sha,metadata_role,membership) SELECT md5('before')::uuid,10,ed,cap,sha,'original','txt/v1',cap,sha,
    'original','selected' FROM samples WHERE doc='P26' AND edition='2'$q$, '23514');
CREATE TEMP TABLE members AS
SELECT m.*,s.*, CASE s.doc WHEN 'I82' THEN 1 WHEN 'R47' THEN 2 WHEN 'P26' THEN 3 ELSE 4 END AS no
FROM moments m CROSS JOIN samples s
WHERE s.effective_from <= m.as_of AND (s.effective_until IS NULL OR m.as_of < s.effective_until);
INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,parser_version,
                         metadata_capture,metadata_sha,metadata_role,membership)
SELECT run_id,no,ed,cap,sha,'original','txt/v1',cap,sha,'original','selected' FROM members;
INSERT INTO bv.run_quote SELECT run_id,no,sha,'txt/v1',frag,qt FROM members;
SELECT pg_temp.reject($q$INSERT INTO bv.run_quote
    SELECT m.run_id,m.no,b.sha,'txt/v1',b.frag,b.qt FROM members m,samples b
    WHERE m.doc='I82' AND b.doc='R47' LIMIT 1$q$,'23503');
INSERT INTO bv.claim(run_id,claim_id,input_no,quote_hk,statement_no,subject,attribute,operator_code,
                     value_raw,unit_raw,normalized_value,normalized_unit,modality,scope)
SELECT run_id,doc,no,qt,1,'Лира','интервал контроля',CASE doc WHEN 'I82' THEN 'eq' ELSE 'le' END,
       CASE doc WHEN 'I82' THEN '12' ELSE '6' END,'месяцев',CASE doc WHEN 'I82' THEN 12 ELSE 6 END,
       'calendar_month','must',CASE doc WHEN 'I82' THEN '{"variant":"Б"}'::jsonb ELSE '{}'::jsonb END
FROM members WHERE doc IN ('I82','R47');
INSERT INTO bv.finding(run_id,case_id,claim_a,claim_b,verdict,finding_type,severity,rule_id,reason,proposal,needs_expert,confidence_label)
SELECT run_id,'I82/2.1','I82','R47',CASE WHEN as_of < DATE '2026-04-01' THEN 'compatible' ELSE 'conflict' END,
       'dates','review','specific_exception','Предел для Б задан приложением P26.',
       CASE WHEN as_of >= DATE '2026-04-01' THEN 'Учесть предел в девять месяцев.' END,false,'high' FROM moments;
SELECT pg_temp.reject($q$UPDATE bv.analysis_run SET sealed_at=clock_timestamp() WHERE run_id=md5('before')::uuid$q$,'23514');
INSERT INTO bv.finding_basis SELECT run_id,'I82/2.1',no,qt,'exception' FROM members WHERE doc='P26';
SELECT pg_temp.reject($q$INSERT INTO bv.finding_basis SELECT md5('before')::uuid,'I82/2.1',3,qt,'wrong_version'
    FROM samples WHERE doc='P26' AND edition='2'$q$, '23503');
SELECT pg_temp.expect(count(*)=0,'open reports stay out of public views') FROM mart.findings;
SELECT pg_temp.reject($q$INSERT INTO review.decision_event(event_id,run_id,case_id,actor_ref,action,decided_at)
    VALUES (md5('premature')::uuid,md5('before')::uuid,'I82/2.1','editor-1','accept',now())$q$, '55000');
UPDATE bv.analysis_run SET sealed_at=clock_timestamp() WHERE run_id IN (SELECT run_id FROM moments);

SELECT pg_temp.expect(count(*)=2 AND count(DISTINCT verdict)=2,'same case with distinct results on the two dates') FROM mart.findings;
SELECT pg_temp.expect(count(*)=1 AND min(type)='dates','conflicts view contains only the incompatible pair') FROM mart.conflicts;
SELECT pg_temp.expect(count(*)=6 AND count(DISTINCT basis_role)=3,'two primary quotes and one exception per run') FROM mart.finding_evidence;
SELECT pg_temp.expect(bool_and(e.quote=s.line AND (e.location->>'line')::int=s.line_no AND e.artifact_sha=s.sha),
                      'every quote and line number trace to the corresponding original TXT')
FROM mart.finding_evidence e JOIN samples s ON s.filename=e.source_filename;
SELECT pg_temp.expect(count(*)=2 AND bool_and((r.analysis_date=DATE '2026-03-31' AND e.edition_key='1' AND e.quote LIKE '%12 месяцев%')
    OR (r.analysis_date=DATE '2026-04-01' AND e.edition_key='2' AND e.quote LIKE '%9 месяцев%')), 'dated exception uses the correct original')
FROM mart.finding_evidence e JOIN bv.analysis_run r USING(run_id) WHERE e.basis_role='exception';
SELECT pg_temp.reject($q$INSERT INTO bv.finding_basis SELECT run_id,'I82/2.1',no,qt,'late' FROM members WHERE doc='P26' LIMIT 1$q$, '55000');
SELECT pg_temp.reject($q$INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,parser_version,
    metadata_capture,metadata_sha,metadata_role,membership) SELECT run_id,99,ed,cap,sha,'original','txt/v1',cap,sha,'original','supporting'
    FROM members WHERE doc='P26' LIMIT 1$q$, '55000');
INSERT INTO review.decision_event(event_id,run_id,case_id,actor_ref,action,edited_proposal,decided_at)
VALUES (md5('d1')::uuid,md5('after')::uuid,'I82/2.1','editor-1','accept',NULL,now()),
       (md5('d2')::uuid,md5('after')::uuid,'I82/2.1','editor-1','edit','Проверять в пределах 9 месяцев.',now()),
       (md5('d3')::uuid,md5('after')::uuid,'I82/2.1','editor-1','reject',NULL,now());
INSERT INTO review.decision_event(event_id,run_id,case_id,actor_ref,action,decided_at)
VALUES (md5('d3')::uuid,md5('after')::uuid,'I82/2.1','editor-1','reject',now())
ON CONFLICT (event_id) DO NOTHING;
SELECT pg_temp.expect(count(*)=3 AND count(DISTINCT event_sequence)=3,'all editor actions are attributable and ordered') FROM review.decision_event;
SELECT pg_temp.reject('UPDATE review.decision_event SET action=''reject''','55000');
SELECT pg_temp.reject('DELETE FROM rv.quote','55000');
SELECT pg_temp.reject('TRUNCATE review.decision_event','55000');

INSERT INTO bv.analysis_run(run_id,set_id,analysis_date,known_at,rule_version,extractor_version,normalizer_version)
VALUES (md5('late')::uuid,md5('T1')::uuid,'2026-04-01','2026-03-15','rules/fixture','extract/fixture','units/fixture');
SELECT pg_temp.reject($q$INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,
       parser_version,metadata_capture,metadata_sha,metadata_role,membership)
    SELECT md5('late')::uuid,1,ed,cap,sha,'original','txt/v1',cap,sha,'original','selected' FROM samples LIMIT 1$q$, '23514');

CREATE TEMP TABLE captures AS
WITH events(event_no, seen, loaded, pdf, card) AS (VALUES
    (1,1,1,'A','one'), (2,2,2,'A','two'), (3,3,5,'B','two'), (4,6,6,'A','three')
)
SELECT e.*, md5('publication:' || event_no)::uuid AS cap,
       sha256(convert_to(pdf,'UTF8')) AS pdf_sha, sha256(convert_to(card,'UTF8')) AS card_sha,
       timestamptz '2026-03-01 00:00Z' + seen * interval '1 day' AS observed,
       timestamptz '2026-03-01 00:00Z' + loaded * interval '1 day' AS stored FROM events e;
INSERT INTO rv.h_document(namespace,document_code,record_source) VALUES ('fixture:EASA','SAMPLE','test');
INSERT INTO rv.h_edition(namespace,document_code,edition_key,record_source) VALUES ('fixture:EASA','SAMPLE','issue:original','test');
SELECT encode(edition_hk,'hex') AS history_ed FROM rv.h_edition WHERE document_code='SAMPLE' \gset
INSERT INTO rv.h_artifact(artifact_sha,byte_count,record_source,load_dts)
SELECT artifact_sha, byte_count, 'test', min(stored)
FROM (
    SELECT pdf_sha AS artifact_sha, length(pdf) AS byte_count, stored FROM captures
    UNION ALL SELECT card_sha, length(card), stored FROM captures
) originals GROUP BY artifact_sha, byte_count;
INSERT INTO rv.capture SELECT cap,'test','event:' || event_no,'SAMPLE',observed,stored FROM captures;
INSERT INTO rv.l_capture_artifact(capture_id, artifact_sha, role, source_filename, s3_bucket, s3_key, media_type, language_code)
SELECT cap,pdf_sha,'original','same.pdf','fixture',encode(pdf_sha,'hex'),'application/pdf','en' FROM captures
UNION ALL SELECT cap,card_sha,'card','same.html','fixture',encode(card_sha,'hex'),'text/html','en' FROM captures;
INSERT INTO rv.l_edition_artifact SELECT decode(:'history_ed','hex'),a.capture_id,a.artifact_sha,a.role,c.stored
FROM rv.l_capture_artifact a JOIN captures c ON a.capture_id=c.cap;
INSERT INTO rv.s_edition(edition_hk,capture_id,evidence_sha,evidence_role,title,effective_from,load_dts)
SELECT decode(:'history_ed','hex'),cap,card_sha,'card','Same official number',DATE '2026-03-20',stored FROM captures;
SELECT pg_temp.expect(count(DISTINCT hashdiff)=1 AND count(*)=4,
                     'identical metadata with different observations and unchanged effective date') FROM rv.s_edition
WHERE edition_hk=decode(:'history_ed','hex');
SELECT pg_temp.expect((SELECT artifact_sha FROM rv.publications_at(decode(:'history_ed','hex'),'test','original','en','2026-03-05')) =
                      (SELECT pdf_sha FROM captures WHERE event_no=1), 'late correction was not yet known');
SELECT pg_temp.expect((SELECT artifact_sha FROM rv.publications_at(decode(:'history_ed','hex'),'test','original','en','2026-03-06')) =
                      (SELECT pdf_sha FROM captures WHERE event_no=3), 'late correction becomes visible at load');
SELECT pg_temp.expect((SELECT artifact_sha FROM rv.publications_at(decode(:'history_ed','hex'),'test','original','en','2026-03-07')) =
                      (SELECT pdf_sha FROM captures WHERE event_no=1), 'republication A-B-A returns to first bytes');
SELECT pg_temp.expect((SELECT artifact_sha FROM rv.publications_at(decode(:'history_ed','hex'),'test','card','en','2026-03-03')) =
                      (SELECT card_sha FROM captures WHERE event_no=2), 'card can change with identical original');

CREATE TEMP TABLE mention AS
WITH lines AS (
    SELECT s.*,t.line AS mention_text,t.n FROM samples s CROSS JOIN LATERAL
        regexp_split_to_table(convert_from(s.body,'UTF8'), E'\n') WITH ORDINALITY AS t(line,n)
    WHERE s.doc='I82' AND starts_with(t.line,'2.3. ')
), ids AS (SELECT l.*,rv.hk('fragment',encode(sha,'hex'),'txt/v1','2.3') AS mention_fragment FROM lines l)
SELECT i.*,rv.hk('quote',encode(mention_fragment,'hex'),'0',char_length(mention_text)::text) AS mention_quote FROM ids i;
INSERT INTO rv.fragment(artifact_sha,parser_version,locator_key,address,source_text)
SELECT sha,'txt/v1','2.3',jsonb_build_object('line',n,'section','2.3'),mention_text FROM mention;
INSERT INTO rv.quote(fragment_hk,start_char,end_char) SELECT mention_fragment,0,char_length(mention_text) FROM mention;
INSERT INTO rv.l_edition_fragment SELECT ed,cap,sha,'original','txt/v1',mention_fragment FROM mention;
INSERT INTO rv.l_reference(source_edition,capture_id,artifact_sha,role,parser_version,fragment_hk,quote_hk,relation_kind,target_literal)
SELECT ed,cap,sha,'original','txt/v1',mention_fragment,mention_quote,'references','R93' FROM mention;
SELECT pg_temp.expect(count(*)=1 AND bool_and(target_document IS NULL),'a literal reference survives without a target document')
FROM rv.l_reference WHERE target_literal='R93';

CREATE TEMP TABLE amendment AS
WITH clause(edition,file,match,locator) AS (VALUES
    ('1','vypusk.txt','4.1.','4.1'), ('1','vypusk.txt','4.2.','4.2'),
    ('2','dopolnenie.txt','Редакция 2','@amendment')
), source AS (
    SELECT c.*,pg_read_binary_file('/tmp/vault-amendment/' || file) AS body FROM clause c
), anchored AS (
    SELECT s.*,sha256(body) AS sha, a.line, a.n, md5(file)::uuid AS cap,
           rv.hk('edition','fixture:amendment','P44',edition) AS ed
    FROM source s CROSS JOIN LATERAL
        regexp_split_to_table(convert_from(body,'UTF8'), E'\n') WITH ORDINALITY AS a(line,n)
    WHERE starts_with(line, match)
), ids AS (
    SELECT a.*,rv.hk('fragment',encode(sha,'hex'),'txt/v1',locator) AS frag FROM anchored a
)
SELECT i.*,rv.hk('quote',encode(frag,'hex'),'0',char_length(line)::text) AS qt FROM ids i;
SELECT pg_temp.expect(count(*)=3,'partial amendment and two old clauses are present in actual TXT') FROM amendment;
INSERT INTO rv.h_document(namespace,document_code,record_source) VALUES ('fixture:amendment','P44','test');
INSERT INTO rv.h_edition(namespace,document_code,edition_key,record_source) SELECT DISTINCT 'fixture:amendment','P44',edition,'test' FROM amendment;
INSERT INTO rv.h_artifact(artifact_sha,byte_count,record_source) SELECT DISTINCT sha,octet_length(body),'test' FROM amendment;
INSERT INTO rv.capture SELECT DISTINCT cap,'amendment',file,'P44',now(),now() FROM amendment;
INSERT INTO rv.l_capture_artifact(capture_id,artifact_sha,role,source_filename,s3_bucket,s3_key,media_type)
SELECT DISTINCT cap,sha,'original',file,'fixture',encode(sha,'hex'),'text/plain' FROM amendment;
INSERT INTO rv.l_edition_artifact(edition_hk,capture_id,artifact_sha,role) SELECT DISTINCT ed,cap,sha,'original' FROM amendment;
INSERT INTO rv.s_edition(edition_hk,capture_id,evidence_sha,evidence_role,title,created_for_testing,effective_from)
SELECT DISTINCT ed,cap,sha,'original','P44',true,CASE edition WHEN '2' THEN DATE '2028-09-01' ELSE DATE '2027-01-15' END FROM amendment;
INSERT INTO rv.fragment(artifact_sha,parser_version,locator_key,address,source_text)
SELECT sha,'txt/v1',locator,jsonb_build_object('line',n,'section',locator),line FROM amendment;
INSERT INTO rv.quote(fragment_hk,start_char,end_char) SELECT frag,0,char_length(line) FROM amendment;
INSERT INTO rv.l_edition_fragment SELECT ed,cap,sha,'original','txt/v1',frag FROM amendment;
INSERT INTO rv.l_reference(source_edition,capture_id,artifact_sha,role,parser_version,fragment_hk,quote_hk,relation_kind,target_literal,target_document,target_edition,target_locator_key)
SELECT a.ed,a.cap,a.sha,'original','txt/v1',a.frag,a.qt,'retains','P44/1 §4.2',rv.hk('document','fixture:amendment','P44'),o.ed,'4.2'
FROM amendment a,amendment o WHERE a.edition='2' AND o.locator='4.2';
INSERT INTO rv.l_clause_retention SELECT a.ed,a.qt,o.ed,o.frag,'explicit-section/v1'
FROM amendment a,amendment o WHERE a.edition='2' AND o.locator='4.2';
SELECT pg_temp.reject($q$INSERT INTO rv.l_clause_retention SELECT a.ed,a.qt,o.ed,o.frag,'explicit-section/v1'
    FROM amendment a,amendment o WHERE a.edition='2' AND o.locator='4.1'$q$, '23503');
INSERT INTO bv.set_publication(set_id,edition_hk,capture_id,artifact_sha,role)
SELECT DISTINCT md5('amendment')::uuid,ed,cap,sha,'original' FROM amendment
UNION ALL SELECT md5('amendment')::uuid,ed,cap,sha,'original' FROM samples WHERE doc='R47';
INSERT INTO bv.analysis_run(run_id,set_id,analysis_date,known_at,rule_version,extractor_version,normalizer_version)
VALUES (md5('partial')::uuid,md5('amendment')::uuid,'2028-09-01',now(),'r','e','n');
INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,parser_version,
                         metadata_capture,metadata_sha,metadata_role,membership)
SELECT md5('partial')::uuid,1,ed,cap,sha,'original','txt/v1',cap,sha,'original','selected' FROM amendment WHERE edition='2';
INSERT INTO bv.run_quote SELECT md5('partial')::uuid,1,sha,'txt/v1',frag,qt FROM amendment WHERE edition='2';
INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,parser_version,metadata_capture,metadata_sha,
                         metadata_role,membership,retained_fragment,amending_input_no,amendment_quote)
SELECT md5('partial')::uuid,2,o.ed,o.cap,o.sha,'original','txt/v1',o.cap,o.sha,'original','retained_clause',o.frag,1,a.qt
FROM amendment o, amendment a WHERE o.locator='4.2' AND a.edition='2';
INSERT INTO bv.run_quote SELECT md5('partial')::uuid,2,sha,'txt/v1',frag,qt FROM amendment WHERE locator='4.2';
INSERT INTO bv.claim(run_id,claim_id,input_no,quote_hk,statement_no,subject,attribute)
SELECT md5('partial')::uuid,'retained',2,qt,1,'Каскад','интервал' FROM amendment WHERE locator='4.2';
INSERT INTO bv.finding(run_id,case_id,claim_a,verdict,finding_type,severity,rule_id,reason,needs_expert,confidence_label)
VALUES (md5('partial')::uuid,'retained-test','retained','needs_expert','revision','review','trace_retained','Проверка цепочки цитирования.',true,'low');
SELECT pg_temp.reject($q$INSERT INTO bv.run_quote SELECT md5('partial')::uuid,2,sha,'txt/v1',frag,qt
    FROM amendment WHERE locator='4.1'$q$, '23503');
SET CONSTRAINTS ALL IMMEDIATE;
UPDATE bv.analysis_run SET sealed_at=clock_timestamp() WHERE run_id=md5('partial')::uuid;
SELECT pg_temp.expect(count(*)=2 AND bool_or(edition_key='1' AND source_filename='vypusk.txt' AND quote LIKE '4.2.%')
    AND bool_or(edition_key='2' AND quote LIKE '%сохранить пункт 4.2%'),'old clause and approving amendment keep their own originals')
FROM mart.quotes WHERE run_id=md5('partial')::uuid;
SELECT pg_temp.expect(count(*)=2 AND bool_or(basis_role='amendment' AND edition_key='2'),
    'finding on a retained clause automatically cites the approving amendment') FROM mart.finding_evidence WHERE case_id='retained-test';

INSERT INTO bv.analysis_run(run_id,set_id,analysis_date,known_at,rule_version,extractor_version,normalizer_version)
VALUES (md5('wrong-amendment')::uuid,md5('amendment')::uuid,'2028-09-01',now(),'r','e','n');
INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,parser_version,
                         metadata_capture,metadata_sha,metadata_role,membership)
SELECT md5('wrong-amendment')::uuid,1,ed,cap,sha,'original','txt/v1',cap,sha,'original','selected' FROM samples WHERE doc='R47';
INSERT INTO bv.run_quote SELECT md5('wrong-amendment')::uuid,1,sha,'txt/v1',frag,qt FROM samples WHERE doc='R47';
INSERT INTO bv.run_input(run_id,input_no,edition_hk,capture_id,artifact_sha,role,parser_version,metadata_capture,metadata_sha,
                         metadata_role,membership,retained_fragment,amending_input_no,amendment_quote)
SELECT md5('wrong-amendment')::uuid,2,o.ed,o.cap,o.sha,'original','txt/v1',o.cap,o.sha,'original','retained_clause',o.frag,1,r.qt
FROM amendment o,samples r WHERE o.locator='4.2' AND r.doc='R47';
SELECT pg_temp.reject($q$UPDATE bv.analysis_run SET sealed_at=clock_timestamp() WHERE run_id=md5('wrong-amendment')::uuid$q$,'23514');

INSERT INTO rv.s_edition(edition_hk,capture_id,evidence_sha,evidence_role,title,issued_on,load_dts)
SELECT decode(:'history_ed','hex'),cap,pdf_sha,'original',pdf,DATE '2026-03-01',stored FROM captures;

SELECT pg_temp.expect(array_agg(title ORDER BY valid_from) = ARRAY['A','B','A']
    AND count(DISTINCT hashdiff)=2 AND count(DISTINCT version_hk)=3
    AND count(*) FILTER (WHERE is_current AND valid_to IS NULL)=1,
    'SCD2 consecutive equal hashes coalesce and A-B-A has three version keys')
FROM rv.s_edition_scd2 WHERE edition_hk=decode(:'history_ed','hex') AND evidence_role='original';
SELECT pg_temp.expect(count(*)=1 AND min(title)='Same official number',
    'SCD2 card metadata stays in its own stream across byte changes')
FROM rv.s_edition_scd2 WHERE edition_hk=decode(:'history_ed','hex') AND evidence_role='card';
SELECT pg_temp.expect(count(*)=1 AND min(title)='B' AND min(valid_from)='2026-03-04 00:00Z' AND min(valid_to)='2026-03-07 00:00Z',
    'SCD2 half-open interval selects exactly one version at the boundary')
FROM rv.edition_scd2_at('2026-03-08 00:00Z') WHERE edition_hk=decode(:'history_ed','hex') AND evidence_role='original'
  AND tstzrange(valid_from,valid_to,'[)') @> timestamptz '2026-03-04 00:00Z';
SELECT pg_temp.expect(count(*)=1 AND min(title)='A' AND bool_and(is_current),
    'SCD2 earlier knowledge excludes a correction loaded after the cutoff')
FROM rv.edition_scd2_at('2026-03-05 00:00Z') WHERE edition_hk=decode(:'history_ed','hex') AND evidence_role='original';

SELECT pg_temp.expect(array_agg(artifact_sha::bytea ORDER BY valid_from) =
                          ARRAY[sha256('A'::bytea), sha256('B'::bytea), sha256('A'::bytea)]
    AND array_agg(replaced_by_artifact_sha::bytea ORDER BY valid_from) IS NOT DISTINCT FROM
                          ARRAY[sha256('B'::bytea), sha256('A'::bytea), NULL]
    AND count(DISTINCT version_hk)=3
    AND count(*) FILTER (WHERE is_current AND valid_to IS NULL)=1,
    'artifact SCD2 merges repeated bytes and records the next original in A-B-A')
FROM rv.s_edition_artifact_scd2 WHERE edition_hk=decode(:'history_ed','hex') AND artifact_role='original';
SELECT pg_temp.expect(count(*)=3 AND count(*) FILTER (WHERE is_current AND replaced_by_artifact_sha IS NULL)=1,
    'card bytes have independent SCD2 history even with constant metadata')
FROM rv.s_edition_artifact_scd2 WHERE edition_hk=decode(:'history_ed','hex') AND artifact_role='card';
SELECT pg_temp.expect(count(*)=1 AND bool_and(is_current AND replaced_by_artifact_sha IS NULL),
    'artifact SCD2 earlier cutoff does not expose a late replacement')
FROM rv.edition_artifact_scd2_at('2026-03-05 00:00Z')
WHERE edition_hk=decode(:'history_ed','hex') AND artifact_role='original';

INSERT INTO rv.capture(capture_id,record_source,source_event_key,source_reference,observed_at,load_dts)
SELECT md5('simultaneous')::uuid,'test','another-witness','SAMPLE',observed,stored FROM captures WHERE event_no=3;
INSERT INTO rv.l_capture_artifact(capture_id,artifact_sha,role,source_filename,s3_bucket,s3_key,media_type,language_code)
SELECT md5('simultaneous')::uuid,pdf_sha,'original','s.pdf','fixture',encode(pdf_sha,'hex'),'application/pdf','en'
FROM captures WHERE event_no=1;
INSERT INTO rv.l_edition_artifact SELECT decode(:'history_ed','hex'),md5('simultaneous')::uuid,pdf_sha,'original','2026-03-06 00:00Z'
FROM captures WHERE event_no=1;
INSERT INTO rv.s_edition(edition_hk,capture_id,evidence_sha,evidence_role,title,issued_on,load_dts)
SELECT decode(:'history_ed','hex'),md5('simultaneous')::uuid,pdf_sha,'original','A',DATE '2026-03-01','2026-03-06 00:00Z'
FROM captures WHERE event_no=1;
SELECT pg_temp.expect(count(*)=1 AND bool_and(cardinality(candidate_hashes)=2 AND hashdiff IS NULL AND title IS NULL),
    'SCD2 tied observations with different hashes expose one ambiguous interval')
FROM rv.edition_scd2_at('2026-03-08 00:00Z') WHERE edition_hk=decode(:'history_ed','hex') AND evidence_role='original'
  AND tstzrange(valid_from,valid_to,'[)') @> timestamptz '2026-03-04 00:00Z';

SELECT pg_temp.expect(count(*)=1 AND bool_and(cardinality(candidate_shas)=2
    AND artifact_sha IS NULL AND replaced_by_artifact_sha IS NULL),
    'artifact SCD2 exposes ambiguous bytes without naming a replacement')
FROM rv.edition_artifact_scd2_at('2026-03-08 00:00Z')
WHERE edition_hk=decode(:'history_ed','hex') AND artifact_role='original'
  AND tstzrange(valid_from,valid_to,'[)') @> timestamptz '2026-03-04 00:00Z';

ROLLBACK;
