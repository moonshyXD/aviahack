"""Run the actual DAG with isolated Airflow metadata and one unavailable required publisher PDF."""

from contextlib import ExitStack
from functools import partial
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit
from datetime import datetime, timezone

from airflow.models.taskinstance import TaskInstance
from airflow.utils.session import create_session
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select

from dags.collect_source_documents import dag
from ingestion.easa import BASE
from ingestion.easa_ids import PROJECT_DOCUMENT, STARTER
from ingestion.domain import Observation, SourceEvent


class FixtureStore:
    def __init__(self, root):
        self.root = root
        self.documents = {}

    def prepare_legacy(self):
        pass

    def originals(self, observation):
        return self.documents[observation.file_key]

    def collect(self, run_id, identity, fetch):
        document = fetch()
        self.documents[document.file.key] = document
        path = self.root / document.file.key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(document.file.data)
        (self.root / (document.number or "catalog")).write_text(document.file.key)
        return SourceEvent(identity, Observation.from_document(document), datetime.now(timezone.utc))


def fixture_download(session, url, limit, *, missing):
    path = urlsplit(url).path
    if path.startswith("/search/"):
        assert path.endswith("/page-2/"), path
        return url, (
            b'<!doctype html><table class="ad-list"><tr><td><a class="easa_cd" href="/ad/2026-0215">'
            b'2026-0215</a></td><td><li class="model">ATR 72-600</li></td></tr></table>'
        )
    if path.startswith("/ad/"):
        number = path.rsplit("/", 1)[-1]
        filename = "EASA_AD_" + number.replace("-", "_") + ".pdf"
        card = f"""<!doctype html><div id="toolbar-title"><h2>{number}: Fixture title</h2></div>
            <table class="table-detail"><tr><td>Number</td><td>{number}</td></tr></table>
            <a href="{BASE}/blob/{filename}/AD_{number}_1">Directive PDF</a>"""
        return url, card.encode()
    if not path.startswith("/blob/"):
        raise AssertionError(f"Unexpected publisher path: {path}")
    number = path.rsplit("/", 1)[-1].split("_")[1]
    if number == missing:
        raise ConnectionError("simulated failure fetching a publisher PDF")
    stream = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({"/Title": number})
    writer.write(stream)
    return url, stream.getvalue()


def verify(missing: str) -> None:
    with TemporaryDirectory() as directory, ExitStack() as patches:
        root = Path(directory)
        incoming = root / "manual"
        incoming.mkdir()
        if missing == "manual":
            (incoming / "bad.pdf").write_bytes(b"invalid PDF")

        store = FixtureStore(root)
        patches.enter_context(patch("ingestion.easa.download", side_effect=partial(fixture_download, missing=missing)))
        patches.enter_context(patch("ingestion.runtime.archive", return_value=store))
        patches.enter_context(patch("ingestion.runtime.inbox", return_value=incoming))
        db = patches.enter_context(patch("ingestion.runtime.update_vault"))
        if missing == "postgres":
            db.side_effect = ConnectionError("simulated database outage")
        search = patches.enter_context(patch("ingestion.runtime.update_search"))
        for task in dag.tasks:
            if hasattr(task, "partial_kwargs"):
                task.partial_kwargs["retries"] = 0
            else:
                task.retries = 0
        run = dag.test(run_conf={"catalog_page": 2})
        assert run.state == "failed", run.state
        with create_session() as session:
            rows = session.execute(
                select(TaskInstance.task_id, TaskInstance.map_index, TaskInstance.state)
                .where(TaskInstance.dag_id == dag.dag_id, TaskInstance.run_id == run.run_id)
            ).all()
        states = {(task_id, index): state for task_id, index, state in rows}
        for index, number in enumerate(STARTER):
            assert states["required_easa", index] == ("failed" if number == missing else "success"), states
            assert (root / number).exists() == (number != missing)
            if number != missing:
                file = root / (root / number).read_text()
                assert PdfReader(file).metadata.title == number
        is_required = missing in STARTER
        assert states["required_documents_saved", -1] == ("upstream_failed" if is_required else "success"), states
        assert states["additional_sources_saved", -1] == ("upstream_failed" if missing in (PROJECT_DOCUMENT, "manual") else "success"), states
        assert states["known_easa", -1] == ("failed" if missing == PROJECT_DOCUMENT else "success"), states
        assert states["catalog_easa", 0] == "success", states
        assert states["prepare_legacy", -1] == "success", states
        assert states["update_postgres", -1] == ("failed" if missing == "postgres" else "upstream_failed"), states
        assert states["update_elasticsearch", -1] == "upstream_failed", states
        if missing == "postgres":
            db.assert_called_once()
        else:
            db.assert_not_called()
        search.assert_not_called()
        assert (root / PROJECT_DOCUMENT).is_file() == (missing != PROJECT_DOCUMENT)
        assert (root / "2026-0215").is_file()
        assert (root / "catalog").is_file()
        print(f"Verified downstream task states after failure: {missing}")


if __name__ == "__main__":
    verify(STARTER[1])
    verify(PROJECT_DOCUMENT)
    verify("manual")
    verify("postgres")
