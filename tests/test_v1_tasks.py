"""Exercise task recovery through business command groups and legacy manifests."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from adp_cli.cli import create_parser
from adp_cli.client import ApiError
from adp_cli.discovery import catalogue
from adp_cli.operations import execute


class V1TaskContractTest(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.client = Mock(lang="en")
        self.client.connect.return_value = "cn"
        self.client.get_concurrency_limit.return_value = 1
        self.client.doc.side_effect = lambda path: "/document" + path
        self.client.workflow.side_effect = lambda path: "/workflow" + path
        self.client.task_failure.return_value = None
        self.client.request.side_effect = self.response

    def response(self, method, path, *args, **kwargs):
        identifier = path.rsplit("/", 1)[-1]
        if "/cancel/task/" in path:
            return {"data": {"task_id": identifier, "status": "cancelled", "cancelled": True,
                             "already_cancelled": False}}
        if "/query/task/" in path:
            workflow = path.startswith("/workflow")
            state = "succeeded" if workflow else "success" if "/classify/" in path else 4
            return {"data": {"run_id" if workflow else "task_id": identifier, "status": state}}
        if path.endswith("/create/task"):
            return {"data": {"task_id": "created", "status": 0}}
        return {"data": {"status": 4, "doc_recognize_result": [], "extraction_result": []}}

    def run_command(self, *argv):
        args = create_parser("cn", "en").parse_args(argv)
        return execute(args, self.client)

    def manifest(self, value):
        target = self.directory / "tasks.json"
        target.write_text(json.dumps(value), encoding="utf-8")
        return str(target)

    def test_query_each_kind_uses_its_own_get_endpoint(self):
        for kind, route in (("parse", "/document/v1/app/doc/recognize"),
                            ("extract", "/document/v1/app/doc/extract"),
                            ("classify", "/document/v1/app/doc/classify"),
                            ("workflow", "/workflow/v1/app/run")):
            with self.subTest(kind=kind):
                if kind == "workflow":
                    result = execute(SimpleNamespace(command=kind, operation="query", task_ids=["task-1", "task-2"]), self.client)
                else:
                    result = self.run_command(kind, "query", "task-1", "task-2")
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual([item["task_ref"] for item in result["files"]],
                                 [{"kind": kind, "id": "task-1"}, {"kind": kind, "id": "task-2"}])
                self.assertEqual([call.args[:2] for call in self.client.request.call_args_list],
                                 [("GET", route + "/query/task/task-1"), ("GET", route + "/query/task/task-2")])
                self.client.request.reset_mock()

    def test_v1_manifest_accepts_path_and_task_id_and_skips_failed_submission(self):
        file = self.manifest([{"path": "invoice.pdf", "task_id": "original-1"},
                              {"path": "bad.pdf", "error": "not submitted"},
                              {"path": "invoice2.pdf", "task_id": "original-2"}])
        result = self.run_command("extract", "query", "--file", file)
        self.assertEqual([item["task_ref"]["id"] for item in result["files"]], ["original-1", "original-2"])
        self.assertEqual(result["skipped_tasks"], 1)
        self.assertIn("Skipped 1", result["warnings"][0]["message"])
        self.assertEqual(self.client.request.call_count, 2)

    def test_untyped_id_manifest_inherits_business_kind(self):
        file = self.manifest(["a", "b"])
        result = self.run_command("parse", "query", "--file", file)
        self.assertEqual({item["task_ref"]["kind"] for item in result["files"]}, {"parse"})
        self.assertEqual(self.client.request.call_count, 2)

    def test_mixed_new_manifest_filters_foreign_kinds_before_any_request(self):
        file = self.manifest({"files": [
            {"task_ref": {"kind": "parse", "id": "a"}},
            {"task_ref": {"kind": "extract", "id": "b"}},
            {"status": "failed", "error": {"code": "NETWORK_ERROR"}},
        ]})
        result = self.run_command("parse", "query", "--file", file)
        self.assertEqual(result["skipped_tasks"], 2)
        self.assertEqual(self.client.request.call_count, 1)
        self.assertEqual(self.client.request.call_args.args[:2], ("GET", "/document/v1/app/doc/recognize/query/task/a"))
        self.assertEqual(result["files"][0]["task_ref"], {"kind": "parse", "id": "a"})

    def test_empty_or_foreign_manifest_cannot_be_misrouted(self):
        for content in ([], [{"kind": "extract", "id": "a"}], [{"path": "x", "error": "failed"}]):
            with self.subTest(content=content), self.assertRaises(ApiError) as failed:
                self.run_command("parse", "query", "--file", self.manifest(content))
            self.assertEqual(failed.exception.code, "INVALID_ARGUMENT")
        self.client.connect.assert_not_called()
        self.client.request.assert_not_called()

    def test_invalid_manifest_types_and_identifier_forms_fail_before_network(self):
        for content in ([{"task_ref": {"kind": None, "id": "a"}}],
                        [{"task_ref": {"kind": "", "id": "a"}}],
                        [{"kind": "unknown", "id": "a"}]):
            with self.subTest(content=content), self.assertRaises(ApiError):
                self.run_command("parse", "query", "--file", self.manifest(content))
        for argv in ((), ("a", "--file", self.manifest(["b"]))):
            with self.subTest(argv=argv), self.assertRaises(ApiError):
                self.run_command("parse", "query", *argv)
        self.client.connect.assert_not_called()
        self.client.request.assert_not_called()

    def test_explicit_task_ref_must_match_the_business_group(self):
        for reference in ({"kind": "extract", "id": "a"}, {"kind": "parse", "id": "a", "extra": 1},
                          {"kind": "parse", "id": "../a"}):
            with self.subTest(reference=reference), self.assertRaises(ApiError):
                self.run_command("parse", "query", "--task-ref", json.dumps(reference))
        self.client.connect.assert_not_called()
        result = self.run_command("parse", "query", "--task-ref", '{"kind":"parse","id":"a"}')
        self.assertEqual(result["files"][0]["task_ref"], {"kind": "parse", "id": "a"})

    def test_watch_polls_same_reference_and_respects_explicit_wait_budget(self):
        self.client.request.side_effect = [
            {"data": {"task_id": "a", "status": 2}},
            {"data": {"task_id": "a", "status": 4}},
        ]
        with patch("adp_cli.operations.time.sleep"):
            result = self.run_command("extract", "query", "a", "--watch", "--timeout", "9", "--wait-timeout", "3")
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(self.client.request.call_count, 2)
        for call in self.client.request.call_args_list:
            self.assertEqual(call.args[:2], ("GET", "/document/v1/app/doc/extract/query/task/a"))
            self.assertLessEqual(call.kwargs["timeout"], 3)

    def test_cancel_submits_once_and_recovery_command_names_the_business(self):
        self.client.request.return_value = {"data": {"task_id": "a", "status": "running", "cancelled": False,
                                                    "already_cancelled": False}}
        self.client.request.side_effect = None
        result = self.run_command("parse", "cancel", "a")
        item = result["files"][0]
        self.assertEqual(item["error"]["code"], "TASK_NOT_CANCELLABLE")
        self.assertEqual(item["next_steps"][0]["command"], "adp parse query")
        self.assertEqual(item["next_steps"][0]["arguments"], ["a"])
        self.assertEqual(self.client.request.call_count, 1)
        self.assertEqual(self.client.request.call_args.args[:2], ("POST", "/document/v1/app/doc/recognize/cancel/task/a"))

    def test_ambiguous_cancel_receipt_preserves_reference_and_is_not_retried(self):
        self.client.request.side_effect = ApiError("REQUEST_TIMEOUT", "timed out", acceptance_unknown=True)
        result = self.run_command("extract", "cancel", "a")
        item = result["files"][0]
        self.assertEqual(item["task_ref"], {"kind": "extract", "id": "a"})
        self.assertTrue(item["error"]["acceptance_unknown"])
        self.assertEqual(self.client.request.call_count, 1)

    def test_multiple_urls_are_one_request_per_input_with_preserved_names(self):
        urls = ("https://example.test/one.pdf", "https://example.test/two.pdf")
        result = self.run_command("parse", "url", *urls)
        self.assertEqual(result["status"], "succeeded")
        bodies = [call.args[2] for call in self.client.request.call_args_list]
        self.assertEqual([body["file_url"] for body in bodies], list(urls))
        self.assertEqual([body["file_name"] for body in bodies], ["one.pdf", "two.pdf"])
        self.assertEqual([entry["input"] for entry in result["files"]], list(urls))
        self.client.upload.assert_not_called()

    def test_multiple_urls_async_keep_each_task_reference_without_replaying(self):
        urls = ("https://example.test/one.pdf", "https://example.test/two.pdf")
        result = self.run_command("extract", "url", *urls, "--app-id", "custom", "--async", "--no-wait")
        self.assertEqual(result["status"], "pending")
        self.assertEqual([item["input"] for item in result["files"]], list(urls))
        self.assertEqual([item["task_ref"] for item in result["files"]], [{"kind": "extract", "id": "created"}] * 2)
        self.assertEqual(self.client.request.call_count, 2)
        self.assertTrue(all(call.args[1].endswith("/extract/create/task") for call in self.client.request.call_args_list))
        self.client.upload.assert_not_called()

    def test_base64_is_removed_without_changing_other_input_forms(self):
        for region in ("cn", "global"):
            for language in ("zh", "en"):
                parser = create_parser(region, language)
                commands = parser._subparsers._group_actions[0].choices
                for kind in ("parse", "extract", "classify"):
                    children = commands[kind]._subparsers._group_actions[0].choices
                    flags = {"--input-list": "inputs.txt"}
                    if kind == "extract":
                        flags["--parse-task-id"] = "a" * 32
                    app = ["--app", "custom-app"] if kind in {"extract", "classify"} else []
                    schema = catalogue(parser, region, (kind,))["command"]
                    self.assertNotIn("base64", children)
                    self.assertNotIn("base64", json.dumps(schema).lower())
                    self.assertNotIn("base64", commands[kind].format_help().lower())
                    for argv in ([kind, "base64", "YQ==", *app], [kind, "--base64", "YQ==", *app]):
                        with self.subTest(region=region, language=language, argv=argv), self.assertRaises(ApiError) as error:
                            execute(parser.parse_args(argv), self.client)
                        self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
                    with self.assertRaises(ApiError):
                        catalogue(parser, region, (kind, "base64"))
                    for flag, value in flags.items():
                        with self.subTest(region=region, language=language, kind=kind, flag=flag):
                            for form in ([], ["local"], ["url"]):
                                args = parser.parse_args([kind, *form, *app, flag, value])
                                self.assertEqual(args.operation, form[0] if form else "local")
                                self.assertEqual(getattr(args, flag[2:].replace("-", "_")), value)
        self.client.connect.assert_not_called()
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()
