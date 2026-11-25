"""Discovery and recovery must describe exactly what the public entry point accepts."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from adp_cli.cli import main
from adp_cli.client import Client


class CommandContractTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.env = patch.dict(os.environ, {"ADP_REGION": "cn", "ADP_LANG": "en", "USERPROFILE": home.name}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def invoke(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_catalog_is_offline_and_describes_visible_nested_commands(self):
        with patch.object(Client, "connect", side_effect=AssertionError("unexpected network")):
            for region in ("global", "cn"):
                with patch.dict(os.environ, {"ADP_REGION": region}):
                    code, out, err = self.invoke("schema", "--json")
                self.assertEqual((code, err), (0, ""))
                catalog = json.loads(out)
                self.assertEqual(catalog["region"], region)
                commands = catalog["commands"]
                self.assertEqual("verify-invoice" in commands, region == "cn")
                extract = commands["extract"]
                flags = {flag for opt in extract["options"] for flag in opt["flags"]}
                self.assertEqual("--verify-invoice" in flags, region == "cn")
                self.assertNotIn("--app-id", flags)
                self.assertIn(["--app", "--fields", "--fields-file"], extract["mutually_exclusive"])
                self.assertFalse({"tasks", "task", "query", "commands"}.intersection(commands))
                self.assertEqual(set(commands["parse"]["subcommands"]), {"local", "url", "base64", "query", "cancel"})
                self.assertEqual(set(commands["apps"]["subcommands"]), {"list", "get", "create", "update", "delete"})
                self.assertTrue(all(o["description"] for o in extract["options"]))

    def test_scoped_catalog_matches_group_and_reports_unknown_paths(self):
        code, out, _ = self.invoke("schema", "apps", "create", "--json")
        self.assertEqual(code, 0)
        cmd = json.loads(out)["command"]
        self.assertEqual(cmd["name"], "create")
        self.assertTrue(cmd["examples"][0].startswith("adp apps create "))
        self.assertTrue(next(opt for opt in cmd["options"] if opt["name"] == "config")["required"])
        self.assertEqual(self.invoke("schema", "apps", "missing", "--json")[0], 2)

    def test_skills_show_explains_topic_and_options_without_credentials(self):
        with patch.object(Client, "connect", side_effect=AssertionError("unexpected network")):
            code, out, err = self.invoke("skills", "show", "extract")
            self.assertEqual((code, err), (0, ""))
            self.assertIn("--fields-file", out)
            self.assertIn("--multi-ticket", out)
            self.assertIn("overseas-invoice", out)

    def test_connection_environment_does_not_gate_offline_skill_directory(self):
        with patch.dict(os.environ, {"ADP_API_BASE_URL": "http://127.0.0.1:1", "ADP_REGION": "cn", "ADP_TENANT_NAME": "sample"}), patch.object(Client, "connect", side_effect=AssertionError("unexpected network")):
            code, out, err = self.invoke("skills")
            self.assertEqual((code, err), (0, ""))
            self.assertIn("README.md", out)

    def test_tasks_reuse_original_reference_and_keep_public_failure_verbatim(self):
        tips = "  upstream: Unexpected item type in content.  "
        envelope = {"code": "success", "tips": tips, "data": {"task_id": "task-17", "response_type": "extract", "status": 5}}
        with patch.object(Client, "connect", return_value="cn"), patch.object(Client, "request", return_value=envelope) as request:
            for extra in ([], ["--watch"]):
                code, out, err = self.invoke("extract", "query", "task-17", *extra, "--json")
                self.assertEqual((code, err), (1, ""))
                item = json.loads(out)["files"][0]
                self.assertEqual(item["error"]["message"], tips)
                self.assertEqual(item["task_ref"], {"kind": "extract", "id": "task-17"})
                self.assertEqual(request.call_count, 1)
                method, path = request.call_args.args
                self.assertEqual(method, "GET")
                self.assertTrue(path.endswith("/query/task/task-17"))
                request.reset_mock()

    def test_older_deployment_missing_apps_route_has_an_actionable_error(self):
        from io import BytesIO
        from urllib.error import HTTPError
        from unittest.mock import Mock
        missing = HTTPError("https://example.org", 404, "Not Found", {}, BytesIO(b'{"detail":"Not Found"}'))
        opener = Mock()
        opener.open.side_effect = missing
        with patch.object(Client, "connect", return_value="cn"), patch("adp_cli.client.build_opener", return_value=opener):
            code, out, _ = self.invoke("apps", "list", "--json")
            self.assertEqual(code, 3)
            self.assertIn("/v1/app-catalog", json.loads(out)["error"]["message"])
            self.assertIn("tenant", out)
            self.assertEqual(opener.open.call_count, 1)

    def test_business_rejection_preserves_public_reason_without_rewriting(self):
        client = Client(region="cn")
        for body, expected in (
            ({"code": "server_error", "message": "处理页码超出原文件范围"}, "处理页码超出原文件范围"),
            ({"code": "failed", "tips": "  User-visible reason.  ", "message": "failed"}, "  User-visible reason.  "),
            ({"code": "failed", "tips": " ", "data": {"error": "internal"}}, "ADP returned a business error."),
        ):
            error = client._response_error(200, body, "POST", client.base_url, None)
            self.assertEqual(error.message, expected)
            self.assertFalse(error.retryable)

    def test_only_terminal_extract_result_uses_public_tips(self):
        with patch.object(Client, "connect", return_value="cn"), patch.object(Client, "request") as request:
            for kind, discriminator in (("parse", "extract"), ("extract", None)):
                request.return_value = {"code": "success", "tips": "UNRELATED",
                                        "data": {"task_id": "t", "response_type": discriminator, "status": 5}}
                code, out, _ = self.invoke(kind, "query", "t", "--json")
                self.assertEqual(code, 1)
                self.assertNotIn("UNRELATED", out)

    def test_cancel_specific_task_once_and_refuse_workflow_without_request(self):
        with patch.object(Client, "connect", return_value="cn"), patch.object(Client, "request") as request:
            request.return_value = {"data": {"task_id": "t", "status": "cancelled", "cancelled": True, "already_cancelled": False}}
            code, out, _ = self.invoke("parse", "cancel", "t", "--json")
            self.assertEqual(code, 0, out)
            self.assertTrue(request.call_args.args[1].endswith("/cancel/task/t"))
            self.assertEqual(request.call_count, 1)
            code, _, _ = self.invoke("workflow", "cancel", "r", "--json")
            self.assertNotEqual(code, 0)
            self.assertEqual(request.call_count, 1)

    def test_webhook_list_alias_and_paged_logs(self):
        with patch.object(Client, "request", return_value={"data": {}}) as request:
            for action in ("list", "get-config"):
                code, out, _ = self.invoke("webhook", action, "--app-id", "sample", "--json")
                self.assertEqual(code, 0, out)
                self.assertTrue(request.call_args.args[1].endswith("/webhook/list?app_id=sample"))
                self.assertEqual(request.call_args.args[0], "GET")
            code, _, _ = self.invoke("webhook", "log", "--page", "2", "--page-size", "8", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(request.call_args.args[2], {"page": 2, "page_size": 8})
            request.reset_mock()
            self.assertEqual(self.invoke("webhook", "log", "--page-size", "101", "--json")[0], 2)
            request.assert_not_called()

    def test_v1_shorthand_and_global_options_keep_the_same_processing_route(self):
        from adp_cli.cli import create_parser
        parser = create_parser("cn", "en")
        for argv in (
            ["parse", "https://example.org/doc.pdf", "--mode", "fast_vlm"],
            ["parse", "local", "https://example.org/doc.pdf", "--mode", "fast_vlm"],
            ["parse", "--mode", "fast_vlm", "local", "https://example.org/doc.pdf"],
        ):
            with self.subTest(argv=argv):
                args = parser.parse_args(argv)
                self.assertEqual(args.command, "parse")
                self.assertEqual(args.operation, "local")
                self.assertEqual(args.mode, "fast_vlm")
                self.assertEqual(args.inputs, ["https://example.org/doc.pdf"])
                self.assertFalse(args.legacy_url_input)
        self.assertTrue(parser.parse_args(["parse", "url", "urls.txt"]).legacy_url_input)

    def test_webhook_events_reads_supported_events_without_creating_subscription(self):
        with patch.object(Client, "request", return_value={"data": {"events": []}}) as request:
            code, out, _ = self.invoke("webhook", "events", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["data"], {"events": []})
            self.assertEqual(request.call_args.args[0], "GET")
            self.assertTrue(request.call_args.args[1].endswith("/v1/webhook/events"))
            self.assertEqual(request.call_count, 1)

    def test_version_and_help_work_with_broken_connection_configuration(self):
        with patch.dict(os.environ, {"ADP_REGION": "invalid", "ADP_API_BASE_URL": "bad-address"}), patch.object(Client, "connect", side_effect=AssertionError("unexpected network")):
            code, out, err = self.invoke("version")
            self.assertEqual((code, err), (0, ""))
            self.assertTrue(out.startswith("adp "))
            code, out, err = self.invoke("version", "--json")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out)["schema_version"], "1.0.0")
            code, out, err = self.invoke("help", "parse", "query")
            self.assertEqual((code, err), (0, ""))
            self.assertIn("--watch", out)
            code, out, err = self.invoke("schema", "parse", "query")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out)["command"]["name"], "query")
            with self.assertRaises(SystemExit) as exited:
                self.invoke("--version")
            self.assertEqual(exited.exception.code, 0)

    def test_old_top_level_beta_commands_are_rejected_before_network(self):
        with patch.object(Client, "connect", side_effect=AssertionError("unexpected authentication")), \
                patch.object(Client, "request", side_effect=AssertionError("unexpected network")):
            for name in ("task", "query", "tasks", "commands", "workflow"):
                code, out, err = self.invoke(name, "--json")
                self.assertEqual((code, err), (2, ""))
                self.assertEqual(json.loads(out)["error"]["code"], "INVALID_ARGUMENT")

    def test_unknown_submission_is_not_replayed(self):
        from adp_cli.client import ApiError
        timeout = ApiError("REQUEST_TIMEOUT", "timed out", acceptance_unknown=True)
        with patch.object(Client, "connect", return_value="cn"), patch.object(Client, "request", side_effect=timeout) as request:
            code, out, err = self.invoke("parse", "https://example.org/invoice.pdf", "--json")
            self.assertNotEqual(code, 0)
            self.assertEqual(err, "")
            self.assertTrue(json.loads(out)["files"][0]["error"]["acceptance_unknown"])
            self.assertEqual(request.call_count, 1)
            self.assertEqual(request.call_args.args[0], "POST")
