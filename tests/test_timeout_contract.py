"""Expose one timeout flag while preserving distinct request and polling budgets."""

import argparse
import unittest
from unittest.mock import Mock, patch

from adp_cli.cli import create_parser
from adp_cli.client import ApiError
from adp_cli.discovery import catalogue
from adp_cli.operations import execute


def parsers(root):
    yield root
    for action in root._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                yield from parsers(child)


class TimeoutContractTest(unittest.TestCase):
    url = "https://example.test/document.pdf"

    def setUp(self):
        self.parser = create_parser("cn", "en")
        self.client = Mock(lang="en")
        self.client.connect.return_value = "cn"
        self.client.get_concurrency_limit.return_value = 2
        self.client.doc.side_effect = lambda path: "/document" + path
        self.client.workflow.side_effect = lambda path: "/workflow" + path
        self.client.task_failure.return_value = None
        self.client.request.side_effect = self.response

    def response(self, method, path, *args, **kwargs):
        workflow = path.startswith("/workflow")
        data = {"run_id" if workflow else "task_id": "original-task"}
        if path.endswith("/create/task"):
            data["status"] = "pending" if workflow else 1
        else:
            data.update(status="succeeded" if workflow else 4,
                        doc_recognize_result=[], extraction_result=[])
        return {"data": data, "usage": {"credits_consumed": 0}}

    def run_command(self, *argv):
        return execute(self.parser.parse_args(argv), self.client)

    def polled_budgets(self, argv):
        received = []

        def await_original(client, reference, deadline, latest=None):
            received.append((reference.copy(), deadline - 100.0))
            return {"status": "pending", "wait_status": "timeout", "task_ref": reference}

        with patch("adp_cli.operations.time.monotonic", return_value=100.0), \
                patch("adp_cli.operations._await_task", side_effect=await_original):
            result = execute(argv, self.client) if isinstance(argv, argparse.Namespace) else self.run_command(*argv)
        return result, received

    def test_synchronous_document_requests_default_to_300_seconds(self):
        for argv in (("parse", self.url), ("extract", self.url, "--app", "custom-app")):
            with self.subTest(argv=argv):
                self.client.request.reset_mock()
                result = self.run_command(*argv)
                self.assertEqual(result["status"], "succeeded")
                self.client.request.assert_called_once()
                self.assertEqual(self.client.request.call_args.kwargs["timeout"], 300)

    def test_each_async_business_defaults_to_900_seconds_and_keeps_original_reference(self):
        commands = (("parse", self.url), ("extract", self.url, "--app", "custom-app"),
                    ("classify", self.url, "--app", "classifier"))
        for command in commands:
            with self.subTest(command=command):
                self.client.request.reset_mock()
                result, received = self.polled_budgets([*command, "--async"])
                self.assertEqual(received, [({"kind": command[0], "id": "original-task"}, 900)])
                item = result["files"][0] if "files" in result else result
                self.assertEqual(item["task_ref"], received[0][0])
                self.assertEqual(item["wait_status"], "timeout")
                self.assertEqual(sum(call.args[0] == "POST" for call in self.client.request.call_args_list), 1)

    def test_internal_async_workflow_keeps_its_900_second_budget_and_original_reference(self):
        args = argparse.Namespace(command="workflow", template="finance_payable", inputs=[self.url], async_mode=True)
        result, received = self.polled_budgets(args)
        self.assertEqual(received, [({"kind": "workflow", "id": "original-task"}, 900)])
        self.assertEqual(result["task_ref"], received[0][0])
        self.assertEqual(result["wait_status"], "timeout")
        self.client.request.assert_called_once()
        self.assertEqual(self.client.request.call_args.args[0], "POST")

    def test_async_wait_may_exceed_synchronous_request_limit(self):
        for argv in (("parse", self.url, "--async"),
                     ("extract", self.url, "--app", "custom-app", "--async"),
                     ("parse", "query", "original-task", "--watch")):
            with self.subTest(argv=argv):
                _, received = self.polled_budgets([*argv, "--timeout", "1800"])
                self.assertEqual(received[0][1], 1800)

    def test_sync_invalid_timeout_rejects_before_upload_or_http(self):
        for command in (("parse", "missing.pdf"), ("extract", "missing.pdf", "--app", "custom-app"),
                        ("extract", "missing.pdf", "--fields", '[{"name":"Total"}]')):
            for seconds in ("0", "-1", "901"):
                with self.subTest(command=command, seconds=seconds), self.assertRaises(ApiError):
                    self.run_command(*command, "--timeout", seconds)
        self.client.connect.assert_not_called()
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()

    def test_watch_default_and_hidden_legacy_override_keep_original_task(self):
        for extra, expected in (([], 900), (["--timeout", "20"], 20),
                                (["--timeout", "20", "--wait-timeout", "3"], 3)):
            with self.subTest(extra=extra):
                result, received = self.polled_budgets(["extract", "query", "original-task", "--watch", *extra])
                self.assertEqual(received, [({"kind": "extract", "id": "original-task"}, expected)])
                self.assertEqual(result["files"][0]["task_ref"], received[0][0])
        self.client.request.assert_not_called()

    def test_no_wait_does_not_poll_even_with_a_timeout_value(self):
        with patch("adp_cli.operations._await_task", side_effect=AssertionError("unexpected result polling")):
            result = self.run_command("parse", self.url, "--no-wait", "--timeout", "1800")
        self.assertEqual(result["files"][0]["task_ref"], {"kind": "parse", "id": "original-task"})
        self.assertEqual(self.client.request.call_count, 1)

    def test_hidden_wait_alias_is_absent_from_all_help_and_schema(self):
        for language in ("en", "zh"):
            root = create_parser("cn", language)
            for parser in parsers(root):
                with self.subTest(language=language, command=parser.prog):
                    self.assertNotIn("--wait-timeout", parser.format_help())
                    visible = [action for action in parser._actions if action.help != argparse.SUPPRESS]
                    self.assertFalse(any("--wait-timeout" in action.option_strings for action in visible))
            catalog = catalogue(root, "cn")
            for kind in ("parse", "extract", "classify"):
                for name, command in catalog["commands"][kind]["subcommands"].items():
                    names = {option["name"] for option in command["options"]}
                    self.assertNotIn("wait-timeout", names)
                    if name != "cancel":
                        self.assertIn("timeout", names)
