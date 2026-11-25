"""Account concurrency is optional metadata, never a cross-account default."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from adp_cli.client import ApiError, Client
from adp_cli.concurrency import AccountConcurrencyCache, CACHE_SECONDS, MAX_CONCURRENCY


class AccountConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.env = {"HOME": str(self.home), "USERPROFILE": str(self.home), "ADP_API_KEY": "isolated-test-key"}

    def client(self, *, key="isolated-test-key", origin="https://example.test", tenant="laiye"):
        return Client(base_url=origin, tenant=tenant, environ={**self.env, "ADP_API_KEY": key})

    def cache_path(self, client):
        scope = AccountConcurrencyCache.scope(client._key, client.base_url, client.tenant)
        return self.home / ".adp" / "cli-v2-concurrency" / (scope + ".json")

    def write_cache(self, client, limit, saved_at, **extra):
        path = self.cache_path(client)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"scope": path.stem, "concurrency": limit, "saved_at": saved_at, **extra}),
                        encoding="utf-8")
        return path

    def test_flat_and_wrapped_payment_responses(self):
        for index, response in enumerate(({"concurrency": 7}, {"code": "success", "data": {"concurrency": 7}})):
            with self.subTest(response=response):
                client = self.client(key="response-key-" + str(index))
                with patch.object(client, "request", return_value=response) as request:
                    self.assertEqual(client.get_concurrency_limit(), 7)
                    self.assertEqual(client.get_concurrency_limit(), 7)
                    request.assert_called_once_with("GET", "/open/agentic_doc_processor/laiye/v1/user/payment", timeout=5)

    def test_fresh_disk_cache_avoids_request_in_new_client(self):
        client = self.client()
        with patch.object(client, "request", return_value={"concurrency": 4}):
            self.assertEqual(client.get_concurrency_limit(), 4)
        with patch.object(Client, "request", side_effect=AssertionError("unexpected HTTP request")):
            self.assertEqual(self.client().get_concurrency_limit(), 4)
        content = self.cache_path(client).read_text(encoding="utf-8")
        self.assertNotIn("isolated-test-key", content)
        self.assertNotIn("example.test", content)

    def test_expired_cache_refreshes_and_replaces_record_atomically(self):
        client = self.client()
        path = self.write_cache(client, 2, time.time() - CACHE_SECONDS - 1)
        with patch.object(client, "request", return_value={"concurrency": 8}) as request:
            self.assertEqual(client.get_concurrency_limit(), 8)
            self.assertEqual(request.call_count, 1)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["concurrency"], 8)
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_expired_matching_cache_is_retained_when_refresh_fails(self):
        client = self.client()
        self.write_cache(client, 6, time.time() - CACHE_SECONDS - 1)
        with patch.object(client, "request", side_effect=ApiError("NETWORK_ERROR", "not available")) as request:
            self.assertEqual(client.get_concurrency_limit(), 6)
            self.assertEqual(client.get_concurrency_limit(), 6)
            self.assertEqual(request.call_count, 1)

    def test_no_cache_and_fetch_error_fall_back_to_one(self):
        client = self.client()
        with patch.object(client, "request", side_effect=ApiError("ACCESS_DENIED", "metadata unavailable")):
            self.assertEqual(client.get_concurrency_limit(), 1)
        self.assertFalse(self.cache_path(client).exists())

    def test_invalid_response_values_never_become_limits(self):
        values = (None, True, False, 0, -1, 3.0, 2.5, "7", MAX_CONCURRENCY + 1, 10 ** 100)
        for index, value in enumerate(values):
            client = self.client(key="invalid-response-" + str(index))
            with self.subTest(value=value), patch.object(client, "request", return_value={"concurrency": value}):
                self.assertEqual(client.get_concurrency_limit(), 1)
                self.assertFalse(self.cache_path(client).exists())

    def test_error_envelopes_do_not_leak_a_limit(self):
        responses = ([], None, {"code": "failed", "concurrency": 12},
                     {"code": "failed", "data": {"concurrency": 12}},
                     {"code": "success", "data": []})
        for index, response in enumerate(responses):
            client = self.client(key="error-envelope-" + str(index))
            with self.subTest(response=response), patch.object(client, "request", return_value=response):
                self.assertEqual(client.get_concurrency_limit(), 1)

    def test_invalid_cache_records_are_ignored(self):
        now = time.time()
        values = ((True, now), (0, now), (2.0, now), (MAX_CONCURRENCY + 1, now),
                  (4, True), (4, float("nan")), (4, float("inf")), (4, now + 60), (4, -1))
        for index, (limit, saved_at) in enumerate(values):
            client = self.client(key="bad-cache-" + str(index))
            self.write_cache(client, limit, saved_at)
            with self.subTest(limit=limit, saved_at=saved_at), patch.object(client, "request", return_value={}):
                self.assertEqual(client.get_concurrency_limit(), 1)

    def test_corrupt_oversized_or_foreign_cache_records_are_ignored(self):
        client = self.client()
        path = self.cache_path(client)
        path.parent.mkdir(parents=True)
        for text in ("not JSON", "[]", "x" * 5000,
                     json.dumps({"scope": "other", "concurrency": 99, "saved_at": time.time()})):
            path.write_text(text, encoding="utf-8")
            client = self.client()
            with self.subTest(text=text[:25]), patch.object(client, "request", return_value={}):
                self.assertEqual(client.get_concurrency_limit(), 1)

    def test_cache_isolated_by_key_service_and_tenant(self):
        original = self.client()
        with patch.object(original, "request", return_value={"concurrency": 9}):
            self.assertEqual(original.get_concurrency_limit(), 9)
        for override in ({"key": "another-key"}, {"origin": "https://another.example.test"}, {"tenant": "another"}):
            client = self.client(**override)
            with self.subTest(override=override), patch.object(client, "request", return_value={}) as request:
                self.assertEqual(client.get_concurrency_limit(), 1)
                self.assertEqual(request.call_count, 1)
        with patch.object(Client, "request", side_effect=AssertionError("unexpected HTTP request")):
            self.assertEqual(self.client().get_concurrency_limit(), 9)

    def test_threaded_callers_share_one_metadata_request(self):
        client = self.client()
        with patch.object(client, "request", return_value={"concurrency": 5}) as request:
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(list(pool.map(lambda _: client.get_concurrency_limit(), range(16))), [5] * 16)
            self.assertEqual(request.call_count, 1)

    def test_cache_write_failure_does_not_block_business(self):
        client = self.client()
        with patch.object(client, "request", return_value={"concurrency": 11}), \
                patch("adp_cli.concurrency.tempfile.NamedTemporaryFile", side_effect=OSError("not writable")):
            self.assertEqual(client.get_concurrency_limit(), 11)

    def test_constructing_client_and_reading_config_do_not_fetch_metadata(self):
        with patch.object(Client, "request", side_effect=AssertionError("unexpected HTTP request")):
            client = self.client()
            self.assertTrue(client.config_summary()["configured"])
            self.assertFalse(self.cache_path(client).exists())

    def test_credential_validation_happens_before_reading_quota(self):
        client = Client(base_url="https://example.test", environ={"USERPROFILE": str(self.home)})
        with patch.object(client, "request", side_effect=AssertionError("unexpected HTTP request")), self.assertRaises(ApiError):
            client.get_concurrency_limit()


if __name__ == "__main__":
    unittest.main()
