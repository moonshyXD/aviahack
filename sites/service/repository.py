from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .domain import Analysis, Conflict, Missing, Source, Submission


RUN_SUMMARY = """id AS run_id, set_id, index_status, index_error,
                 COALESCE(report->'warnings','[]'::jsonb) AS warnings, report->'coverage' AS coverage"""

ALERTS = """SELECT a.*, r.set_id FROM alerts a JOIN runs r ON r.id=a.run_id
            WHERE recipient='editor'"""


def required(row, message):
    if row is None:
        raise Missing(message)
    return row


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
                                         r.analysis_date,r.report,r.index_status,r.index_error,s.head
                                  FROM runs r JOIN sets s ON s.id=r.set_id WHERE r.id=%s""", (run_id,)).fetchone()
            return required(row, "Прогон не найден.")

    def sources(self, run_id):
        with self.connection() as conn:
            rows = conn.execute("""SELECT name, content FROM run_files JOIN originals USING (sha256)
                                   WHERE run_id=%s ORDER BY name""", (run_id,))
            return tuple(Source(row["name"], bytes(row["content"])) for row in rows)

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
                evidence = next((e for e in finding["evidence"] if e["role"] == "target_instruction"), {})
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
