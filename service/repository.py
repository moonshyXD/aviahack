from contextlib import contextmanager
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


def required(row, message):
    if row is None:
        raise Missing(message)
    return row


def decision_event(row):
    content = row.pop("content")
    return {**row, **content}


class Postgres:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def connection(self):
        return psycopg.connect(self.dsn, connect_timeout=4, row_factory=dict_row)

    def initialize(self):
        with self.connection() as conn:
            conn.execute(Path(__file__).with_name("schema.sql").read_text())

    def _operation(self, conn, key, fingerprint):
        row = conn.execute(f"SELECT {RUN_SUMMARY}, fingerprint FROM runs WHERE operation_id=%s",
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
                                  FROM runs r JOIN sets s ON s.id=r.set_id WHERE r.id=%s""", (run_id,)).fetchone()
            return required(row, "Прогон не найден.")

    def sources(self, run_id):
        with self.connection() as conn:
            rows = conn.execute("""SELECT name, content FROM run_files JOIN originals USING (sha256)
                                   WHERE run_id=%s ORDER BY name""", (run_id,))
            return tuple(Source(row["name"], bytes(row["content"])) for row in rows)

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
            content = decision_content(command, row["report"]["findings"], last)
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
            run_id = uuid4()
            head = conn.execute("""UPDATE sets SET head=%s WHERE id=%s
                                   AND head IS NOT DISTINCT FROM %s RETURNING id""",
                                (run_id, set_id, job.base_run_id)).fetchone()
            if head is None:
                raise Conflict("Комплект уже изменился. Обновите список редакций.")
            conn.execute("""INSERT INTO runs
                (id,set_id,parent_id,operation_id,fingerprint,analysis_date,report,materials)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (run_id, set_id, job.base_run_id, key,
                    fingerprint, job.analysis_date, Jsonb(result.report), Jsonb(result.materials)))
            for source in files:
                digest = source.digest
                conn.execute("""INSERT INTO originals VALUES (%s,%s)
                                ON CONFLICT (sha256) DO NOTHING""", (digest, source.data))
                doc_id, version = result.versions[source.name]
                conn.execute("""INSERT INTO run_files (run_id,name,doc_id,version,sha256)
                                VALUES (%s,%s,%s,%s,%s)""",
                             (run_id, source.name, doc_id, version, digest))
            for event in result.report.get("alerts", []):
                finding = event["after"] or event["before"]
                sources = finding["evidence"]
                evidence = next((e for e in sources if e["role"] == "target_instruction"), sources[0] if sources else {})
                conn.execute("""INSERT INTO alerts
                         (id,recipient,run_id,case_id,reason,source_file,section_id)
                         VALUES (%s,'editor',%s,%s,%s,%s,%s)""", (uuid4(), run_id,
                         event["case_id"], event["reason"], evidence.get("source_file", ""),
                         evidence.get("section_id", event["case_id"])))
            return dict(run_id=run_id, created=True)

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
                r.analysis_date,r.index_status FROM sets s JOIN runs r ON s.head=r.id
                ORDER BY s.created_at DESC,s.id""").fetchall()

    def files(self, run_id):
        with self.connection() as conn:
            rows = conn.execute("""SELECT name, doc_id, version, sha256, octet_length(content) AS size
                FROM run_files JOIN originals USING (sha256) WHERE run_id=%s ORDER BY name""",
                                (run_id,)).fetchall()
            return required(rows or None, "Прогон не найден.")

    def source(self, run_id, name):
        with self.connection() as conn:
            row = conn.execute("""SELECT content FROM run_files JOIN originals USING (sha256)
                                  WHERE run_id=%s AND name=%s""", (run_id, name)).fetchone()
            return Source(name, bytes(required(row, "Файл не найден.")["content"]))

    def alerts(self):
        with self.connection() as conn:
            return conn.execute(ALERTS + " ORDER BY a.created_at DESC, a.id").fetchall()

    def mark_read(self, alert_id):
        with self.connection() as conn:
            conn.execute("""UPDATE alerts SET read_at=COALESCE(read_at,now())
                            WHERE id=%s AND recipient='editor'""", (alert_id,))
            return required(conn.execute(ALERTS + " AND a.id=%s", (alert_id,)).fetchone(),
                            "Уведомление не найдено.")
