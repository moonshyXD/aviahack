from io import BytesIO
from unittest import TestCase
from unittest.mock import patch
from urllib.error import URLError

from service.domain import IndexUnavailable
from service.elastic import Elasticsearch


class SearchReadsTest(TestCase):
    def setUp(self):
        self.index = Elasticsearch("http://search:9200")

    def test_timeout_repeats_identical_read_once(self):
        result = BytesIO(b'{"hits":{"hits":[]},"_shards":{"failed":0}}')
        with patch("service.elastic.urlopen", side_effect=[TimeoutError(), result]) as read:
            self.assertEqual(self.index.hits("run", {"_source": False, "docvalue_fields": ["doc_id"]}), [])
        first, retry = read.call_args_list
        self.assertEqual(first.args[0].data, retry.args[0].data)
        self.assertEqual(first.args[0].full_url, retry.args[0].full_url)
        self.assertEqual((first.kwargs["timeout"], retry.kwargs["timeout"]), (10, 30))
        self.assertIn(b'"_source": false', retry.args[0].data)

    def test_persistent_timeout_still_reports_unavailable(self):
        with patch("service.elastic.urlopen", side_effect=URLError(TimeoutError())) as read:
            with self.assertRaises(IndexUnavailable):
                self.index.hits("run", {})
        self.assertEqual(read.call_count, 2)

    def test_timeout_during_index_creation_is_not_replayed(self):
        with patch("service.elastic.urlopen", side_effect=TimeoutError()) as send:
            with self.assertRaises(IndexUnavailable):
                self.index.write("run", [], vector="bge-m3")
        send.assert_called_once()
