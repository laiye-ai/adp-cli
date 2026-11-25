import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

from adp_cli.client import ApiError, Client


ROOT = Path(__file__).resolve().parents[1]


class SavedConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.env = {name: value for name, value in os.environ.items()
                    if not name.upper().startswith("ADP_") and name != "API_SOURCE"}
        self.env.update(HOME=self.tmp.name, USERPROFILE=self.tmp.name, ADP_PYTHON=sys.executable)
        self.node = shutil.which("node")
        if not self.node:
            self.skipTest("Node.js is required by the launcher")
        self.config_path = self.directory / ".adp" / "config.json"

    def invoke(self, *args, stdin=None):
        result = subprocess.run([self.node, str(ROOT / "bin" / "adp.cjs"), *args, "--json"],
                                cwd=self.directory, env=self.env, input=stdin, text=True,
                                encoding="utf-8", capture_output=True, timeout=12)
        self.assertTrue(result.stdout, result.stderr)
        return result.returncode, json.loads(result.stdout)

    def write_profile(self, fields):
        return subprocess.run([self.node, str(ROOT / "bin" / "adp.cjs"), "--profile-write"],
                              cwd=self.directory, env=self.env, input=json.dumps(fields), text=True,
                              encoding="utf-8", capture_output=True, timeout=12)

    def stored(self):
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def mock_service(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append((self.path, self.headers))
                encoded = json.dumps({"code": "success", "data": {
                    "list": [], "range": {"offset": 0, "size": 20, "total": 0}}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}", requests

    def test_saved_connection_and_language_reach_next_business_process(self):
        origin, requests = self.mock_service()
        key = "isolated-profile-key"
        code, output = self.invoke("config", "set", "--api-base-url", origin, "--region", "cn",
                                   "--tenant", "test-tenant", "--lang", "en", "--api-key-stdin", stdin=key + "\n")
        self.assertEqual(code, 0, output)
        self.assertEqual(requests, [])
        stored = self.stored()
        self.assertEqual((stored["api_base_url"], stored["region"], stored["tenant_name"], stored["lang"]),
                         (origin, "cn", "test-tenant", "en"))
        self.assertNotIn(key, self.config_path.read_text(encoding="utf-8"))
        self.assertNotIn(key, json.dumps(output))

        code, config = self.invoke("config", "get")
        self.assertEqual(code, 0, config)
        self.assertEqual((config["api_base_url"], config["region"], config["tenant"], config["lang"]),
                         (origin, "cn", "test-tenant", "en"))
        code, output = self.invoke("apps", "list", "--type", "extract", "--source", "preset")
        self.assertEqual(code, 0, output)
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0][0].startswith("/open/agentic_doc_processor/test-tenant/v1/app-catalog?"))
        self.assertEqual(requests[0][1]["Accept-Language"], "en")
        self.assertEqual(requests[0][1]["X-API-KEY"], key)

    def test_language_only_save_preserves_encrypted_key_and_connection(self):
        fields = {"api_key": "isolated-profile-key", "api_base_url": "https://example.test",
                  "region": "global", "tenant_name": "custom", "utm_source": "test-source", "lang": "en"}
        self.assertEqual(self.write_profile(fields).returncode, 0)
        previous = self.stored()
        code, output = self.invoke("config", "set", "--lang", "zh")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.stored(), {**previous, "lang": "zh"})
        code, config = self.invoke("config", "get")
        self.assertEqual(code, 0, config)
        self.assertEqual((config["lang"], config["region"], config["tenant"]), ("zh", "global", "custom"))

    def test_legacy_profile_retains_key_and_public_region_inference(self):
        self.assertEqual(self.write_profile({"api_key": "old-key", "api_base_url": "https://adp-global.laiye.com",
                                            "tenant_name": "laiye"}).returncode, 0)
        code, config = self.invoke("config", "get")
        self.assertEqual(code, 0, config)
        self.assertEqual((config["region"], config["lang"], config["configured"]), ("global", "zh", True))

    def test_explicit_settings_can_replace_invalid_environment_defaults(self):
        self.env.update(ADP_REGION="bad-region", ADP_API_BASE_URL="invalid-service-url",
                        ADP_TENANT_NAME="invalid tenant")
        code, output = self.invoke("config", "set", "--region", "cn", "--api-base-url", "https://example.test",
                                   "--tenant", "valid-tenant", "--lang", "en", "--api-key-stdin", stdin="test-key\n")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.stored()["api_base_url"], "https://example.test")
        self.assertEqual((self.stored()["tenant_name"], self.stored()["region"], self.stored()["lang"]),
                         ("valid-tenant", "cn", "en"))

    def test_node_does_not_accept_injected_profile_environment(self):
        self.assertEqual(self.write_profile({"api_base_url": "https://example.test", "region": "cn", "lang": "zh"})
                         .returncode, 0)
        self.env.update(ADP_CLI_PROFILE_LANG="en", ADP_CLI_PROFILE_REGION="global")
        code, config = self.invoke("config", "get")
        self.assertEqual(code, 0, config)
        self.assertEqual((config["lang"], config["region"]), ("zh", "cn"))

    def test_invalid_saved_metadata_prevents_credential_use(self):
        origin, requests = self.mock_service()
        for name, value in (("lang", "fr"), ("region", "unknown")):
            with self.subTest(name=name):
                self.assertEqual(self.write_profile({"api_key": "isolated-profile-key", "api_base_url": origin})
                                 .returncode, 0)
                original = self.stored()
                self.config_path.write_text(json.dumps({**original, name: value}), encoding="utf-8")
                code, output = self.invoke("apps", "list")
                self.assertEqual(code, 4, output)
                self.assertEqual(output["error"]["code"], "CLI_CREDENTIALS_UNAVAILABLE")
                self.assertEqual(requests, [])
                self.config_path.write_text(json.dumps(original), encoding="utf-8")

    def test_node_rejects_invalid_metadata_updates_before_writing(self):
        for fields in ({"lang": "fr"}, {"lang": 2}, {"region": "unknown"}, {"region": []}):
            with self.subTest(fields=fields):
                self.assertNotEqual(self.write_profile(fields).returncode, 0)
                self.assertFalse(self.config_path.exists())

    def test_changing_target_clears_a_custom_targets_saved_region(self):
        self.assertEqual(self.write_profile({"api_base_url": "https://old.example.test", "region": "cn", "lang": "en"})
                         .returncode, 0)
        client = Client(base_url="https://new.example.test", environ={**self.env,
                        "ADP_CLI_PROFILE_BASE_URL": "https://old.example.test", "ADP_CLI_PROFILE_REGION": "cn"})
        client.save_profile(base_url="https://new.example.test")
        self.assertNotIn("region", self.stored())
        self.assertEqual(self.stored()["lang"], "en")

    def test_language_precedence_keeps_environment_locale_support(self):
        profile = {"ADP_CLI_PROFILE_LANG": "zh"}
        cases = (({}, "zh"), (profile, "zh"), ({**profile, "ADP_ACCEPT_LANGUAGE": "en-US"}, "en-US"),
                 ({**profile, "ADP_ACCEPT_LANGUAGE": "en-US", "ADP_LANG": "en"}, "en"))
        for env, expected in cases:
            with self.subTest(env=env):
                self.assertEqual(Client(environ=env).lang, expected)
        self.assertEqual(Client(lang="zh", environ={"ADP_LANG": "en"}).lang, "zh")
        with self.assertRaises(ApiError):
            Client(lang="fr", environ={})

    def test_profile_region_never_leaks_across_credential_or_target(self):
        profile = {**self.env, "ADP_CLI_PROFILE_API_KEY": "saved-key", "ADP_CLI_PROFILE_BASE_URL": "https://example.test",
                   "ADP_CLI_PROFILE_TENANT": "custom", "ADP_CLI_PROFILE_REGION": "cn"}
        self.assertEqual(Client(environ=profile).region, "cn")
        client = Client(base_url="https://different.example.test", environ=profile)
        self.assertIsNone(client.region)
        with self.assertRaises(ApiError) as failed:
            client.connect()
        self.assertEqual(failed.exception.code, "CLI_CREDENTIAL_TARGET_MISMATCH")
        client = Client(environ={**profile, "ADP_API_KEY": "other-key"})
        self.assertEqual((client.base_url, client.region, client.tenant), (None, None, "laiye"))


if __name__ == "__main__":
    unittest.main()
