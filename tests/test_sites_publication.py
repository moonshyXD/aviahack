import unittest
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from service.domain import Source
from service.usecases import Demo


class PublicationSwitch(unittest.TestCase):
    def test_reload_preserves_identity_and_new_publication_changes_input(self):
        class Corpus:
            index = "v1"

            def publication(self):
                return self.index

            def originals(self, publication):
                self.reads.append(publication)
                return (Source("manual.txt", publication.encode(), corpus_title="Документ"),)

        corpus = Corpus()
        corpus.reads = []
        agent = SimpleNamespace(extractor_version="parser-1")
        agent.version_for = lambda mode: agent.extractor_version + ("+model" if mode == "deepseek" else "")
        app = Demo(None, agent, None, corpus)
        jobs = []

        def submit(job):
            jobs.append(job)
            return {"run_id": uuid4()}, True

        app.submit = submit
        first = app.current_corpus()
        self.assertEqual(first, app.current_corpus())
        corpus.index = "v2"
        second = app.current_corpus()
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertNotEqual(jobs[0].operation_id, jobs[1].operation_id)
        self.assertEqual(jobs[1].analysis_date, date.today())
        self.assertEqual([job.files[0].data for job in jobs], [b"v1", b"v2"])
        self.assertEqual(corpus.reads, ["v1", "v2"])
        agent.extractor_version = "parser-2"
        refreshed = app.current_corpus()
        self.assertNotEqual(second["run_id"], refreshed["run_id"])
        self.assertNotEqual(jobs[1].operation_id, jobs[2].operation_id)
        remote = app.current_corpus("deepseek")
        self.assertNotEqual(refreshed["run_id"], remote["run_id"])
        self.assertEqual(jobs[-1].analysis_mode, "deepseek")
        self.assertEqual(refreshed, app.current_corpus("template"))
