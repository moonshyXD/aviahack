import unittest
from unittest.mock import Mock

from corpus_mcp.production import VARIANT, VECTOR_FIELD
from corpus_mcp.ranking import Retrieval


class PublishedSearchTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Mock(alias="aviation-corpus-fragments")
        self.catalog.members.return_value = {"a": {"id": "a"}, "b": {"id": "b"}}
        self.search = Retrieval(self.catalog)
        self.search.dense_encoder = Mock()

    def test_default_fuses_scoped_branches_on_the_same_generation(self):
        self.search.dense_encoder.encode.return_value = [Mock(tolist=lambda: [0.1] * 1024)]
        self.catalog.query.side_effect = [
            [{"_id": "a"}],
            [{"_id": "a", "_score": 2}, {"_id": "b", "_score": 1}],
            [{"_id": "b", "_score": 0.9}],
        ]
        rows = self.search.search("published", "interval", 2, document="2026-0185")
        self.assertEqual(rows, [{"id": "b"}, {"id": "a"}])
        self.search.dense_encoder.encode.assert_called_once_with(["interval"])
        self.assertEqual([call.args[0] for call in self.catalog.query.call_args_list], ["published"] * 3)
        _, lexical, vector = [call.args[1] for call in self.catalog.query.call_args_list]
        self.assertEqual(lexical["query"]["bool"]["filter"], vector["knn"]["filter"])
        self.assertEqual(vector["knn"]["filter"], [
            {"term": {"latest_observed": True}}, {"term": {"doc_id": "2026-0185"}}])
        self.assertEqual((vector["knn"]["field"], vector["knn"]["k"], vector["knn"]["num_candidates"]),
                         (VECTOR_FIELD, 20, 256))

    def test_old_snapshot_can_still_be_searched_and_an_exact_address_skips_the_encoder(self):
        self.catalog.query.side_effect = [[], [{"_id": "a"}], [{"_id": "b"}]]
        self.assertEqual(self.search.search("old", "interval", 10), [{"id": "a"}])
        self.assertEqual(self.search.search("old", "2025-0205R3 page 4", 10), [{"id": "b"}])
        with self.assertRaisesRegex(ValueError, "no BGE-M3"):
            self.search.search("old", "interval", 10, variant=VARIANT)
        self.search.dense_encoder.encode.assert_not_called()

    def test_pinned_archive_can_return_an_earlier_observation(self):
        self.catalog.query.return_value = [{"_id": "archived"}]
        result = self.search.search_ids("pinned", "2025-0205 page 4", 10, latest_only=False)
        self.assertEqual(result, ["archived"])
        filters = self.catalog.query.call_args.args[1]["query"]["bool"]["filter"]
        self.assertEqual(filters, [{"term": {"doc_id": "2025-0205"}}, {"term": {"locator_key": "page:4"}}])
