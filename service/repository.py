from contextlib import contextmanager
import json
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .domain import Analysis, Conflict, Missing, Source, Submission
from .decisions import Decision, decision_content


RUN_SUMMARY = """id AS run_id, set_id, index_status, index_error,
                 COALESCE(report->'warnings','[]'::jsonb) AS warnings, report->'coverage' AS coverage"""

ALERTS = """SELECT a.*, r.set_id FROM alerts a JOIN runs r ON r.id=a.run_id
            WHERE recipient='editor'"""

EASA_ORIGINALS = json.loads(Path(__file__).with_name("easa_originals.json").read_text(encoding="utf-8"))


def file_metadata(digest, source_url=None, observed_at=None, corpus_title=None):
    if corpus_title is not None:
        return dict(provenance_kind="corpus", title=corpus_title, source_url=source_url, observed_at=observed_at)
    if digest in EASA_ORIGINALS:
        return dict(provenance_kind="corpus", **EASA_ORIGINALS[digest])
    return dict(provenance_kind="user" if source_url or observed_at else "unknown",
                title=None, source_url=source_url, observed_at=observed_at)


def required(row, message):
    if row is None:
        raise Missing(message)
    return row


def decision_event(row):
    content = row.pop("content")
    return {**row, **content}


class SnapshotSlot:
    def __init__(self, conn, fingerprint):
        self.conn = conn
        self.fingerprint = fingerprint

    def current(self):
        return self.conn.execute("SELECT index_id,ready,probe_error FROM search_snapshots WHERE fingerprint=%s",
                                 (self.fingerprint,)).fetchone()

    def reserve(self, generation):
        self.conn.execute("""INSERT INTO search_snapshots (fingerprint,index_id,ready) VALUES (%s,%s,false)
                             ON CONFLICT (fingerprint) DO UPDATE SET index_id=EXCLUDED.index_id, ready=false, probe_error=NULL""",
                          (self.fingerprint, generation))

    def record_probe(self, generation, error):
        self.conn.execute("""UPDATE search_snapshots SET probe_error=%s
                             WHERE fingerprint=%s AND index_id=%s AND ready""",
                          (error, self.fingerprint, generation))

    def publish(self, generation):
        row = self.conn.execute("""UPDATE search_snapshots SET ready=true
                                  WHERE fingerprint=%s AND index_id=%s AND NOT ready RETURNING index_id""",
                                (self.fingerprint, generation)).fetchone()
        if row is None:
            raise Conflict("У поискового снимка уже другой владелец сборки.")


class Postgres:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def connection(self):
        return psycopg.connect(self.dsn, connect_timeout=4, row_factory=dict_row)

    def initialize(self):
        with self.connection() as conn:
            conn.execute(Path(__file__).with_name("schema.sql").read_text())

    @contextmanager
    def snapshot_lock(self, fingerprint):
        # Session lock spans ES work; autocommit makes each ownership transition durable.
        # Closing our dedicated connection also releases the lock on cancellation or process death.
        with self.connection() as conn:
            conn.autocommit = True
            conn.execute("SELECT pg_advisory_lock(hashtextextended(%s,1))", (fingerprint,))
            yield SnapshotSlot(conn, fingerprint)

    def snapshot_generation(self, fingerprint):
        with self.connection() as conn:
            row = conn.execute("SELECT index_id FROM search_snapshots WHERE fingerprint=%s AND ready AND probe_error IS NULL",
                               (fingerprint,)).fetchone()
            return row["index_id"] if row else None

    def _operation(self, conn, key, fingerprint):
        row = conn.execute(f"SELECT {RUN_SUMMARY}, fingerprint FROM run_overviews WHERE operation_id=%s",
                           (key,)).fetchone()
        if row and row.pop("fingerprint") != fingerprint:
            raise Conflict("Этот operation_id уже использован для другого запроса.")
        return row

    def operation(self, key: UUID, fingerprint: str):
        with self.connection() as conn:
            return self._operation(conn, key, fingerprint)

    def run(self, run_id):
        with self.connection() as conn:
            row = conn.execute("""SELECT r.id AS run_id, r.set_id,r.parent_id AS parent_run_id,
                                         r.analysis_date,r.report,r.index_status,r.index_error,s.head,s.name AS set_name
                                  FROM run_overviews r JOIN sets s ON s.id=r.set_id WHERE r.id=%s""", (run_id,)).fetchone()
            return required(row, "Прогон не найден.")

    def sources(self, run_id):
        with self.connection() as conn:
            rows = conn.execute("""SELECT name, content, provenance->>'source_url' AS source_url,
                                          provenance->>'observed_at' AS observed_at,
                                          CASE WHEN provenance->>'provenance_kind'='corpus' THEN provenance->>'title' END AS corpus_title
                                   FROM run_files JOIN originals USING (sha256)
                                   WHERE run_id=%s ORDER BY name""", (run_id,))
            return tuple(Source(row["name"], bytes(row["content"]), row["source_url"], row["observed_at"], row["corpus_title"])
                         for row in rows)

    def analysis_state(self, run_id):
        with self.connection() as conn:
            row = conn.execute("SELECT analysis_state FROM runs WHERE id=%s", (run_id,)).fetchone()
            return required(row, "Прогон не найден.")["analysis_state"]

    def decisions(self, run_id):
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM editor_decisions WHERE run_id=%s ORDER BY seq", (run_id,))
            return [decision_event(row) for row in rows]

    def record_decision(self, run_id, command: Decision):
        with self.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (str(command.operation_id),))
            replay = conn.execute("SELECT * FROM editor_decisions WHERE id=%s", (command.operation_id,)).fetchone()
            if replay:
                event = decision_event(replay)
                if (event["run_id"] != run_id or event["case_id"] != command.case_id
                        or event["action"] != command.action or event["previous_id"] != command.previous_id
                        or (command.action == "modified" and event["after_text"] != command.wording)):
                    raise Conflict("Этот идентификатор уже использован для другого решения.")
                return event, False
            row = conn.execute("""SELECT r.report,s.head FROM runs r JOIN sets s ON s.id=r.set_id
                                  WHERE r.id=%s FOR UPDATE OF s""", (run_id,)).fetchone()
            required(row, "Прогон не найден.")
            if row["head"] != run_id:
                raise Conflict("Опубликована новая редакция. Решения по прежней доступны для просмотра.")
            last = conn.execute("""SELECT id,content->>'after_text' AS after_text FROM editor_decisions
                                   WHERE run_id=%s AND case_id=%s ORDER BY seq DESC LIMIT 1""",
                                (run_id, command.case_id)).fetchone()
            if (last["id"] if last else None) != command.previous_id:
                raise Conflict("По этому пункту уже сохранено другое решение. Перечитайте журнал.")
            accepted_wording = None
            if last and command.action == "accepted":
                wording = conn.execute("""SELECT action, content->>'after_text' AS text FROM editor_decisions
                                          WHERE run_id=%s AND case_id=%s AND action <> 'referred'
                                          ORDER BY seq DESC LIMIT 1""", (run_id, command.case_id)).fetchone()
                if wording and wording["action"] != "rejected":
                    accepted_wording = wording["text"]
            content = decision_content(command, row["report"]["findings"], last, accepted_wording)
            saved = conn.execute("""INSERT INTO editor_decisions(id,run_id,case_id,action,previous_id,content)
                                    VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
                                 (command.operation_id, run_id, command.case_id, command.action,
                                  command.previous_id, Jsonb(content))).fetchone()
            return decision_event(saved), True

    def publish(self, job: Submission, set_id: UUID, files: tuple[Source, ...], result: Analysis):
        key = job.operation_id
        fingerprint = job.fingerprint()
        with self.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(key),))
            replay = self._operation(conn, key, fingerprint)
            if replay:
                return dict(replay, created=False)

            if job.base_run_id is None:
                conn.execute("INSERT INTO sets (id,name) VALUES (%s,%s)", (set_id, job.name))
            retrieval = result.report.get("retrieval", {})
            prepared = bool(retrieval.get("indexed"))
            run_id = uuid4()
            head = conn.execute("""UPDATE sets SET head=%s WHERE id=%s
                                   AND head IS NOT DISTINCT FROM %s RETURNING id""",
                                (run_id, set_id, job.base_run_id)).fetchone()
            if head is None:
                raise Conflict("Комплект уже изменился. Обновите список редакций.")
            conn.execute("""INSERT INTO runs
                (id,set_id,parent_id,operation_id,fingerprint,analysis_date,report,materials,index_status,analysis_state)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (run_id, set_id, job.base_run_id, key,
                    fingerprint, job.analysis_date, Jsonb(result.report), Jsonb(result.materials),
                    "ready" if prepared else "pending", result.state))
            scope = result.report.get("comparison", {})
            upload_names = set(scope.get("uploads", ()))
            corpus_refs = {r["key"]: r for r in scope.get("corpus_files", ())}
            for source in files:
                digest = source.digest
                conn.execute("""INSERT INTO originals VALUES (%s,%s)
                                ON CONFLICT (sha256) DO NOTHING""", (digest, source.data))
                doc_id, version = result.versions[source.name]
                metadata = file_metadata(digest, source.source_url, source.observed_at, source.corpus_title)
                if source.storage_key:
                    metadata["storage_key"] = source.storage_key
                if scope:
                    metadata["collection"] = "upload" if source.name in upload_names else "corpus"
                    if source.name in corpus_refs:
                        metadata["original_name"] = corpus_refs[source.name]["name"]
                conn.execute("""INSERT INTO run_files (run_id,name,doc_id,version,sha256,provenance)
                                VALUES (%s,%s,%s,%s,%s,%s)""",
                             (run_id, source.name, doc_id, version, digest, Jsonb(metadata)))
            for event in result.report.get("alerts", []):
                finding = event["after"] or event["before"]
                sources = finding["evidence"]
                evidence = next((e for e in sources if e["role"] == "target_instruction"), sources[0] if sources else {})
                conn.execute("""INSERT INTO alerts
                         (id,recipient,run_id,case_id,reason,source_file,section_id)
                         VALUES (%s,'editor',%s,%s,%s,%s,%s)""", (uuid4(), run_id,
                         event["case_id"], event["reason"], evidence.get("source_file", ""),
                         evidence.get("section_id", event["case_id"])))
            return dict(run_id=run_id, created=True, prepared=prepared)

    @contextmanager
    def index_job(self, run_id):
        with self.connection() as conn:
            row = conn.execute("SELECT materials FROM runs WHERE id=%s FOR UPDATE",
                               (run_id,)).fetchone()
            required(row, "Прогон не найден.")

            def finish(error):
                return conn.execute(f"""UPDATE runs SET index_status=%s, index_error=%s
                                        WHERE id=%s RETURNING {RUN_SUMMARY}""",
                                    ("pending" if error else "ready", error, run_id)).fetchone()

            yield row["materials"], finish

    def sets(self):
        with self.connection() as conn:
            return conn.execute("""SELECT s.id AS set_id,s.name,r.id AS run_id,
                r.analysis_date,r.index_status FROM sets s JOIN run_overviews r ON s.head=r.id
                ORDER BY s.created_at DESC,s.id""").fetchall()

    def files(self, run_id):
        with self.connection() as conn:
            rows = conn.execute("""SELECT name, doc_id, version, sha256, provenance, octet_length(content) AS size
                FROM run_files JOIN originals USING (sha256) WHERE run_id=%s ORDER BY name""",
                                (run_id,)).fetchall()
            required(rows or None, "Прогон не найден.")
            for row in rows:
                row.update(row.pop("provenance") or file_metadata(row["sha256"]))
            return rows

    def source(self, run_id, name):
        with self.connection() as conn:
            row = conn.execute("""SELECT content, sha256, provenance
                                  FROM run_files JOIN originals USING (sha256)
                                  WHERE run_id=%s AND name=%s""", (run_id, name)).fetchone()
            required(row, "Файл не найден.")
            meta = row["provenance"] or {}
            storage_key = meta.get("storage_key")
            if not storage_key and meta.get("provenance_kind") == "corpus":
                storage_key = "originals/sha256/" + row["sha256"] + Path(name).suffix.lower()
            return Source(name, bytes(row["content"]), storage_key=storage_key)

    def alerts(self):
        with self.connection() as conn:
            return conn.execute(ALERTS + " ORDER BY a.created_at DESC, a.id").fetchall()

    def mark_read(self, alert_id):
        with self.connection() as conn:
            conn.execute("""UPDATE alerts SET read_at=COALESCE(read_at,now())
                            WHERE id=%s AND recipient='editor'""", (alert_id,))
            return required(conn.execute(ALERTS + " AND a.id=%s", (alert_id,)).fetchone(),
                            "Уведомление не найдено.")
