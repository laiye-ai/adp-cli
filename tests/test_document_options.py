import unittest
from argparse import Namespace
from unittest.mock import Mock, patch

from adp_cli.cli import create_parser
from adp_cli.catalog import PARSE_APP_ID
from adp_cli.client import ApiError
from adp_cli.operations import _wait_seconds, execute


class DocumentOptionsTest(unittest.TestCase):
    url = "https://example.test/doc.pdf"

    def setUp(self):
        self.parser = create_parser("cn", "en")
        self.client = Mock(lang="en")
        self.client.connect.return_value = "cn"
        self.client.get_concurrency_limit.return_value = 3
        self.client.doc.side_effect = lambda path: path
        self.client.request.side_effect = self.response

    def response(self, method, path, *args, **kwargs):
        if method == "GET" and path.endswith("/app-catalog/detail"):
            return {"data": {"app_id": kwargs["params"]["app_id"], "source": "preset", "engine_type": "extract"}}
        return {"data": {"status": 4, "task_id": "task", "doc_recognize_result": [], "extraction_result": []}}

    def run_doc(self, *command):
        args = self.parser.parse_args(command)
        return execute(args, self.client)

    def payload(self):
        return self.client.request.call_args.args[2]

    def test_parse_modes_match_mcp_and_reject_removed_modes(self):
        cases = [((), "fast_vlm"), (("--remove-header-footer",), "agentic_v2")]
        for mode in ("agentic", "agentic_v2", "thai_ocr"):
            cases.append((("--mode", mode), mode))
        for flags, mode in cases:
            with self.subTest(flags=flags):
                self.run_doc("parse", self.url, *flags)
                config = self.payload()["model_params"]["recognize_config"]
                self.assertEqual(config["recognize_mode"], mode)
                self.assertEqual(config["enable_highlight"], 0)
                self.assertIs(type(config["enable_highlight"]), int)
                self.assertIs(config["enable_stamp_recognition"], False)
                self.assertIs(config["remove_header_footer"], "--remove-header-footer" in flags)
        for mode in ("standard", "advance"):
            with self.subTest(mode=mode), self.assertRaises(ApiError):
                self.parser.parse_args(("parse", self.url, "--mode", mode))

    def test_parse_options_match_openapi_types_and_nesting(self):
        self.run_doc("parse", self.url, "--pages", "1,3-4", "--remove-header-footer",
                     "--highlight=false", "--recognize-stamps", "--timeout", "11")
        self.assertEqual(self.payload()["model_params"], {
            "pages": [1, 3, 4],
            "recognize_config": {"recognize_mode": "agentic_v2", "enable_highlight": 0,
                                 "remove_header_footer": True, "enable_stamp_recognition": True, "enable_pdf_parse": False},
        })
        self.assertIs(type(self.payload()["model_params"]["recognize_config"]["enable_highlight"]), int)
        self.assertEqual(self.client.request.call_args.kwargs["timeout"], 11)
        self.assertTrue(self.client.request.call_args.args[1].endswith("/recognize"))

    def test_incompatible_parse_options_never_upload_or_submit(self):
        for flags in [("--mode", "fast_vlm", "--remove-header-footer"), ("--mode", "thai_ocr", "--highlight"),
                      ("--mode", "thai_ocr", "--remove-header-footer"), ("--pages", "2-1")]:
            with self.subTest(flags=flags), self.assertRaises(ApiError) as failure:
                self.run_doc("parse", "input.pdf", *flags)
            self.assertEqual(failure.exception.code, "INVALID_ARGUMENT")
        self.client.connect.assert_not_called()
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()

    def test_extraction_three_state_options_and_pages(self):
        self.run_doc("extract", self.url, "--app", "overseas-invoice", "--pages", "2,4",
                     "--multi-ticket", "--translate-field-values=false", "--highlight", "--confidence=false")
        body = self.payload()
        self.assertEqual(body["model_params"], {"pages": [2, 4]})
        self.assertIs(body["enable_multi_ticket"], True)
        self.assertIs(body["enable_field_value_translation"], False)
        self.assertIs(body["enable_highlight"], True)
        self.assertIs(body["enable_confidence"], False)
        self.assertNotIn("with_rec_result", body)
        self.assertNotIn("enable_invoice_verify", body)
        self.run_doc("extract", self.url, "--app", "purchase-order", "--with-recognition-result")
        self.assertIs(self.payload()["with_rec_result"], True)
        self.run_doc("extract", self.url, "--app", "domestic-bills", "--no-verify-invoice")
        self.assertIs(self.payload()["enable_invoice_verify"], False)
        self.run_doc("extract", self.url, "--app", "domestic-bills")
        self.assertNotIn("enable_invoice_verify", self.payload())

    def test_one_off_input_errors_identify_option_in_english(self):
        for flag, value, needle in [
            ("--fields", "[]", "1–20"), ("--fields", "broken", "Invalid JSON"),
            ("--fields", '[{"name":" a "},{"name":"A"}]', "unique"),
            ("--fields", '[{"x":"bad"}]', "name"), ("--pages", "1", "--pages"),
            ("--fields-file", "no-such-fields-file.json", "File not found"),
        ]:
            with self.subTest(flag=flag), self.assertRaises(ApiError) as failure:
                if flag == "--pages":
                    self.run_doc("extract", "input.pdf", "--fields", '[{"name":"total"}]', flag, value)
                else:
                    self.run_doc("extract", "input.pdf", flag, value)
            self.assertIn(needle, str(failure.exception))
        for flag in ("--no-confidence", "--no-wait", "--async", "--no-verify-invoice", "--no-multi-ticket"):
            with self.subTest(flag=flag), self.assertRaises(ApiError) as failure:
                self.run_doc("extract", "input.pdf", "--fields", '[{"name":"total"}]', flag)
            self.assertIn("--app", str(failure.exception))
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()

    def test_incompatible_preset_options_fail_before_upload(self):
        for app, flags in [("id-card", ("--pages", "1-6")), ("domestic-bills", ("--pages", "1")),
                           ("purchase-order", ("--no-verify-invoice",)), ("id-card", ("--confidence",)),
                           ("purchase-order", ("--multi-ticket",)),
                           ("id-card", ("--translate-field-values",)), ("overseas-invoice", ("--with-recognition-result",))]:
            with self.subTest(app=app, flags=flags), self.assertRaises(ApiError) as failure:
                self.run_doc("extract", "input.pdf", "--app", app, *flags)
            self.assertEqual(failure.exception.code, "INVALID_ARGUMENT")
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()

    def test_account_invoice_ids_use_capability_for_scoped_flags(self):
        for capability, flag, key, enabled in [
            (1423, "--no-multi-ticket", "enable_multi_ticket", False),
            (1424, "--multi-ticket", "enable_multi_ticket", True),
            (1410, "--verify-invoice", "enable_invoice_verify", True),
        ]:
            with self.subTest(capability=capability):
                self.client.request.reset_mock()
                self.client.request.side_effect = [
                    {"data": {"app_id": "account-app", "engine_type": "extract", "ai_function": capability}},
                    {"data": {"status": 4, "extraction_result": []}}, {"data": {"status": 4, "extraction_result": []}},
                ]
                self.run_doc("extract", self.url, self.url + "2", "--app", "account-app", flag)
                read, first, second = self.client.request.call_args_list
                self.assertEqual(read.args, ("GET", "/v1/app-catalog/detail"))
                self.assertEqual(read.kwargs, {"params": {"app_id": "account-app"}})
                for sent in (first, second):
                    self.assertEqual(sent.args[2]["app_id"], "account-app")
                    self.assertIs(sent.args[2][key], enabled)

        for detail, code in (({"app_id": "account-app", "engine_type": "extract", "ai_function": 1425}, "INVALID_ARGUMENT"),
                             ({"app_id": "other", "engine_type": "extract", "ai_function": 1410}, "INVALID_RESPONSE")):
            self.client.request.reset_mock()
            self.client.request.side_effect = [{"data": detail}]
            with self.assertRaises(ApiError) as failure:
                self.run_doc("extract", "input.pdf", "--app", "account-app", "--no-verify-invoice")
            self.assertEqual(failure.exception.code, code)
            self.assertEqual(self.client.request.call_count, 1)
            self.client.upload.assert_not_called()

    def test_reuse_task_requires_32_hex_id_and_no_new_input(self):
        task_id = "ab" * 16
        for flags in [("--parse-task-id", "invalid"), ("input.pdf", "--parse-task-id", task_id)]:
            with self.subTest(flags=flags), self.assertRaises(ApiError):
                self.run_doc("extract", "--app", "custom", *flags)
        with self.assertRaises(ApiError):
            self.run_doc("extract", "--app", "purchase-order", "--parse-task-id", task_id)
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()
        self.run_doc("extract", "--app", "custom", "--parse-task-id", task_id)
        self.assertEqual(self.payload()["file_url"], "jobid://" + task_id)

    def test_classification_preserves_original_pages(self):
        self.client.request.return_value = {"data": {"status": "success"}}
        self.client.request.side_effect = None
        self.run_doc("classify", self.url, "--app", "classifier", "--pages", "3,5")
        self.assertEqual(self.payload()["model_params"], {"pages": [3, 5]})
        self.assertTrue(self.client.request.call_args.args[1].endswith("/classify"))

    def test_markdown_and_classification_format_checks_per_file(self):
        entries = self.run_doc("extract", "document.md", "--app", "custom", "--pages", "2")["files"]
        self.assertIn("page 1", entries[0]["error"]["message"])
        entries = self.run_doc("classify", "book.xlsx", "--app", "classifier")["files"]
        self.assertIn("PDF", entries[0]["error"]["message"])
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()

    def test_dedicated_poll_budget_wins_over_legacy_timeout(self):
        self.assertEqual(_wait_seconds(Namespace(wait_timeout=2, timeout=30)), 2)
        self.assertEqual(_wait_seconds(Namespace(timeout=30)), 30)
        self.assertEqual(_wait_seconds(Namespace()), 900)
        self.client.request.return_value = {"data": {"task_id": "async-task", "status": 0}}
        self.client.request.side_effect = None
        with patch("adp_cli.operations.time.monotonic", return_value=10), patch("adp_cli.operations._await_task", return_value={"status": "pending"}) as poll:
            self.run_doc("parse", self.url, "--async", "--timeout", "30", "--wait-timeout", "2")
        self.assertEqual(poll.call_args.args[2], 12)
        self.assertTrue(self.client.request.call_args.args[1].endswith("/create/task"))
        self.assertEqual(self.client.request.call_count, 1)
