import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from service.hybrid import add_vectors, passage_key, passage_text


class PublishedPassagesTest(TestCase):
    def test_only_identical_published_text_uses_precomputed_vector(self):
        corpus = {"collection": "corpus", "source_file": "AD.pdf", "text": "Effective within 12 months."}
        uploaded = {**corpus, "collection": "upload"}
        changed = {**corpus, "text": "Effective within 6 months."}
        recorded = [1.0] + [0.0] * 1023
        fresh = [0.0, 1.0] + [0.0] * 1022
        with TemporaryDirectory() as work:
            cache = Path(work) / "sections.json"
            cache.write_text(json.dumps({passage_key(passage_text(corpus)): recorded}))
            with patch.dict(os.environ, CORPUS_PASSAGE_CACHE=str(cache)), patch(
                    "service.hybrid.passage_vector", return_value=fresh) as model:
                add_vectors([corpus, uploaded, changed], "bge-m3")
            self.assertEqual(model.call_count, 2)
            self.assertEqual(corpus["embedding"], recorded)
            self.assertEqual(uploaded["embedding"], fresh)
            self.assertEqual(changed["embedding"], fresh)

    def test_unreadable_cache_still_calls_live_model(self):
        with TemporaryDirectory() as work:
            cache = Path(work) / "sections.json"
            cache.write_text("{")
            row = {"collection": "corpus", "source_file": "AD.pdf", "text": "New section"}
            with patch.dict(os.environ, CORPUS_PASSAGE_CACHE=str(cache)), patch(
                    "service.hybrid.passage_vector") as model:
                add_vectors([row], "bge-m3")
            model.assert_called_once_with("AD.pdf\nNew section", "bge-m3")
