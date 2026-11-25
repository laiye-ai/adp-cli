"""Verify account-bounded scheduling and task ownership with deterministic gates."""

from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
import threading
import unittest
from unittest.mock import Mock, patch

from adp_cli.cli import create_parser
from adp_cli.client import ApiError
from adp_cli.operations import _document_batch, _parallel, execute
from adp_cli.discovery import catalogue


class BatchConcurrencyTest(unittest.TestCase):
    def client(self, limit=2):
        client = Mock(lang="en")
        client.get_concurrency_limit.return_value = limit
        client.connect.return_value = "cn"
        client.doc.side_effect = lambda path: "/document" + path
        return client

    def run_batch(self, sources, submit, *, limit=2, wait=False, timeout=5):
        client = self.client(limit)
        args = Namespace(wait_timeout=timeout, timeout=None)
        return _document_batch(sources, submit, args, client, wait=wait)

    def test_account_and_input_count_bound_actual_parallel_workers(self):
        for account, expected in ((1, 1), (2, 2), (5, 3)):
            with self.subTest(account=account):
                client = self.client(account)
                lock = threading.Lock()
                release = threading.Event()
                reached = threading.Event()
                active = peak = 0

                def operation(value):
                    nonlocal active, peak
                    with lock:
                        active += 1
                        peak = max(peak, active)
                        if active == expected:
                            reached.set()
                    if not release.wait(3):
                        raise AssertionError("scheduler did not release a worker")
                    with lock:
                        active -= 1
                    return value

                with ThreadPoolExecutor(max_workers=1) as controller:
                    future = controller.submit(_parallel, [0, 1, 2], operation, client)
                    try:
                        self.assertTrue(reached.wait(3), "expected workers were not scheduled")
                        self.assertEqual(peak, expected)
                    finally:
                        release.set()
                    self.assertEqual(future.result(timeout=3), [0, 1, 2])
                client.get_concurrency_limit.assert_called_once_with()

    def test_single_file_never_fetches_account_quota(self):
        client = self.client()
        client.get_concurrency_limit.side_effect = AssertionError("unneeded quota lookup")
        result = _parallel(["one"], lambda value: value, client)
        self.assertEqual(result, ["one"])
        client.get_concurrency_limit.assert_not_called()

    def test_async_slot_is_held_until_original_task_finishes(self):
        release_first = threading.Event()
        first_two_waiting = threading.Event()
        third_submitted = threading.Event()
        lock = threading.Lock()
        submissions = []
        waiting = set()

        def submit(source):
            with lock:
                submissions.append(source)
            if source == "third":
                third_submitted.set()
            return {"status": "pending", "task_ref": {"kind": "parse", "id": source}}

        def await_task(client, reference, deadline, latest=None):
            with lock:
                waiting.add(reference["id"])
                if {"first", "second"} <= waiting:
                    first_two_waiting.set()
            if reference["id"] in {"first", "second"}:
                if not release_first.wait(3):
                    raise AssertionError("task wait never released")
            return {"status": "succeeded", "task_ref": reference, "data": {"task_id": reference["id"]}}

        with patch("adp_cli.operations._await_task", side_effect=await_task), ThreadPoolExecutor(max_workers=1) as controller:
            future = controller.submit(self.run_batch, ["first", "second", "third"], submit, wait=True)
            try:
                self.assertTrue(first_two_waiting.wait(3), "async slots never began waiting")
                self.assertFalse(third_submitted.is_set(), "queued file was submitted before a slot completed")
                self.assertEqual(set(submissions), {"first", "second"})
            finally:
                release_first.set()
            result = future.result(timeout=3)
        self.assertTrue(third_submitted.is_set())
        self.assertEqual(submissions.count("first"), 1)
        self.assertEqual(submissions.count("second"), 1)
        self.assertEqual(submissions.count("third"), 1)
        self.assertEqual([item["task_ref"]["id"] for item in result["files"]], ["first", "second", "third"])
        self.assertEqual(result["status"], "succeeded")

    def test_each_async_document_gets_budget_after_its_submission(self):
        clock = [10.0]
        budgets = []

        def submit(source):
            clock[0] += 2
            return {"status": "pending", "task_ref": {"kind": "extract", "id": source}}

        def await_task(client, reference, deadline, latest=None):
            budgets.append((reference["id"], deadline - clock[0]))
            clock[0] += 7
            return {"status": "pending", "task_ref": reference, "wait_status": "timeout"}

        with patch("adp_cli.operations.time.monotonic", side_effect=lambda: clock[0]), \
                patch("adp_cli.operations._await_task", side_effect=await_task):
            result = self.run_batch(["a", "b", "c"], submit, limit=1, wait=True, timeout=5)
        self.assertEqual(budgets, [("a", 5), ("b", 5), ("c", 5)])
        self.assertEqual([item["task_ref"]["id"] for item in result["files"]], ["a", "b", "c"])
        self.assertTrue(all(item["wait_status"] == "timeout" for item in result["files"]))

    def test_no_wait_submits_all_inputs_without_polling(self):
        submit = Mock(side_effect=lambda source: {"status": "pending", "task_ref": {"kind": "parse", "id": source}})
        with patch("adp_cli.operations._await_task", side_effect=AssertionError("unexpected polling")):
            result = self.run_batch(["a", "b", "c", "d"], submit, wait=False)
        self.assertEqual(submit.call_count, 4)
        self.assertEqual(result["status"], "pending")
        self.assertEqual([item["task_ref"]["id"] for item in result["files"]], ["a", "b", "c", "d"])

    def test_async_pause_timeout_and_query_error_release_slot_without_resubmission(self):
        outcomes = (
            {"wait_status": "paused"},
            {"wait_status": "timeout"},
            {"wait_status": "query_failed", "query_error": {"code": "NETWORK_ERROR", "message": "query unavailable"}},
        )
        for outcome in outcomes:
            with self.subTest(outcome=outcome):
                events = []

                def submit(source):
                    events.append(("submit", source))
                    return {"status": "pending", "task_ref": {"kind": "extract", "id": source}}

                def await_task(client, reference, deadline, latest=None):
                    identifier = reference["id"]
                    events.append(("wait", identifier))
                    return {"status": "pending" if identifier == "a" else "succeeded", "task_ref": reference,
                            **(outcome if identifier == "a" else {})}

                with patch("adp_cli.operations._await_task", side_effect=await_task):
                    result = self.run_batch(["a", "b"], submit, limit=1, wait=True)
                self.assertEqual(events, [("submit", "a"), ("wait", "a"), ("submit", "b"), ("wait", "b")])
                self.assertEqual(result["files"][0]["task_ref"], {"kind": "extract", "id": "a"})
                self.assertEqual(result["files"][0]["wait_status"], outcome["wait_status"])
                if "query_error" in outcome:
                    self.assertEqual(result["files"][0]["query_error"], outcome["query_error"])
                self.assertEqual(result["files"][1]["status"], "succeeded")

    def test_query_watch_budgets_start_when_each_original_task_is_scheduled(self):
        clock = [10.0]
        received = []
        client = self.client(limit=1)

        def await_task(client, reference, deadline, latest=None):
            received.append((reference.copy(), deadline - clock[0]))
            clock[0] += 7
            return {"status": "pending", "task_ref": reference, "wait_status": "timeout"}

        args = create_parser("cn", "en").parse_args(["extract", "query", "a", "b", "c", "--watch", "--timeout", "5"])
        with patch("adp_cli.operations.time.monotonic", side_effect=lambda: clock[0]), \
                patch("adp_cli.operations._await_task", side_effect=await_task):
            result = execute(args, client)
        self.assertEqual(received, [({"kind": "extract", "id": identifier}, 5) for identifier in ("a", "b", "c")])
        self.assertEqual([item["task_ref"]["id"] for item in result["files"]], ["a", "b", "c"])
        client.request.assert_not_called()

    def test_one_submission_failure_keeps_other_results_and_order(self):
        def submit(source):
            if source == "bad":
                raise ApiError("REQUEST_TIMEOUT", "uncertain", acceptance_unknown=True)
            return {"status": "succeeded", "data": {"name": source}}

        result = self.run_batch(["a", "bad", "c"], submit)
        self.assertEqual(result["status"], "partial_success")
        self.assertEqual([item["index"] for item in result["files"]], [0, 1, 2])
        self.assertEqual([item["status"] for item in result["files"]], ["succeeded", "failed", "succeeded"])
        self.assertTrue(result["files"][1]["error"]["acceptance_unknown"])

    def test_concurrency_is_automatic_without_a_public_parameter(self):
        parser = create_parser("cn", "en")
        args = parser.parse_args(["parse", "https://example.test/a.pdf"])
        self.assertFalse(hasattr(args, "concurrency"))
        self.assertNotIn("--concurrency", parser._subparsers._group_actions[0].choices["parse"].format_help())
        for command, definition in catalogue(parser, "cn")["commands"].items():
            for entry in [definition, *definition.get("subcommands", {}).values()]:
                self.assertFalse(any("--concurrency" in option.get("flags", []) for option in entry["options"]), command)
        for argv in (("parse", "https://example.test/a.pdf"), ("extract", "query", "task-1")):
            with self.subTest(argv=argv), self.assertRaises(ApiError):
                parser.parse_args([*argv, "--concurrency", "1"])

    def test_workflow_keeps_one_run_and_its_existing_upload_parallelism(self):
        client = self.client(limit=1)
        client.workflow.side_effect = lambda path: "/workflow" + path
        client.request.return_value = {"data": {"run_id": "run-1", "status": "succeeded"},
                                       "usage": {"credits_consumed": 0}}
        urls = [f"https://example.test/{number}.pdf" for number in range(3)]
        args = Namespace(command="workflow", operation="run", template="finance_payable", inputs=urls)
        with patch("adp_cli.operations._file_info", side_effect=lambda source, *a, **kw: {"url": source}), \
                patch("adp_cli.operations.ThreadPoolExecutor", wraps=ThreadPoolExecutor) as executor:
            result = execute(args, client)
        executor.assert_called_once_with(max_workers=3)
        client.get_concurrency_limit.assert_not_called()
        client.request.assert_called_once()
        self.assertEqual(client.request.call_args.args[2]["files"], [{"url": url} for url in urls])
        self.assertEqual(result["task_ref"], {"kind": "workflow", "id": "run-1"})

    def test_workflow_is_not_registered_or_discoverable(self):
        for language in ("zh", "en"):
            parser = create_parser("cn", language)
            self.assertNotIn("workflow", parser._subparsers._group_actions[0].choices)
            self.assertNotIn("workflow", parser.format_help())
            self.assertNotIn("workflow", catalogue(parser, "cn")["commands"])
            with self.assertRaises(ApiError):
                parser.parse_args(["workflow", "run", "finance_payable", "https://example.test/invoice.pdf"])
