"""Verify the MCP document contract through the public CLI parser and dispatcher."""

import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, Mock, patch

from adp_cli.catalog import PARSE_APP_ID
from adp_cli.cli import create_parser
from adp_cli.client import ApiError, Client
from adp_cli.discovery import catalogue
from adp_cli.operations import _usage, execute


class MCPAlignmentTest(unittest.TestCase):
    url = "https://example.test/document.pdf"
    fields = '[{"name":"Total","prompt":"Return the printed total including tax"}]'

    def setUp(self):
        self.parser = create_parser("cn", "en")
        self.client = Mock(lang="en")
        self.client.connect.return_value = "cn"
        self.client.get_concurrency_limit.return_value = 3
        self.client.doc.side_effect = lambda path: path
        self.client.task_failure.return_value = None
        self.client.request.side_effect = self.respond

    def respond(self, method, path, *args, **kwargs):
        if method == "GET" and path.endswith("/app-catalog/detail"):
            return {"data": {"app_id": kwargs["params"]["app_id"], "source": "preset", "engine_type": "extract"}}
        return {"data": {"status": 4, "doc_recognize_result": [], "extraction_result": []}}

    def invoke(self, *argv):
        return execute(self.parser.parse_args(argv), self.client)

    def business_calls(self):
        return [call for call in self.client.request.call_args_list if call.args[0] == "POST"]

    def test_native_sync_defaults_use_cli_budget_and_have_bounded_override(self):
        for argv in (("parse", self.url), ("extract", self.url, "--app", "custom-app")):
            with self.subTest(argv=argv):
                self.client.request.reset_mock()
                result = self.invoke(*argv)
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(self.business_calls()[0].kwargs["timeout"], 300)
                self.assertEqual(len(self.business_calls()), 1)
                self.client.request.reset_mock()
                self.invoke(*argv, "--timeout", "900")
                self.assertEqual(self.business_calls()[0].kwargs["timeout"], 900)
        for value in ("0", "901", "-1"):
            self.client.request.reset_mock()
            with self.subTest(value=value), self.assertRaises(ApiError):
                self.invoke("parse", self.url, "--timeout", value)
            self.client.upload.assert_not_called()
            self.client.request.assert_not_called()

    def test_one_off_fields_keep_direct_api_transport_default(self):
        result = self.invoke("extract", self.url, "--fields", self.fields)
        self.assertEqual(result["status"], "succeeded")
        call = self.business_calls()[0]
        self.assertTrue(call.args[1].endswith("/direct-fast"))
        self.assertIsNone(call.kwargs.get("timeout"))
        self.assertEqual(call.args[2], {"file": {"url": self.url}, "fields": json.loads(self.fields)})
        self.assertEqual(self.client.request.call_count, 1)

    def test_cli_parsing_coordinates_are_opt_in_without_changing_extraction_defaults(self):
        for flags, expected in (((), 0), (("--highlight",), 1), (("--highlight=false",), 0), (("--no-highlight",), 0)):
            with self.subTest(flags=flags):
                self.invoke("parse", self.url, *flags)
                value = self.business_calls()[-1].args[2]["model_params"]["recognize_config"]["enable_highlight"]
                self.assertIs(type(value), int)
                self.assertEqual(value, expected)
        catalog = catalogue(self.parser, "cn")["commands"]
        parse_option = next(option for option in catalog["parse"]["options"] if option["name"] == "highlight")
        extract_option = next(option for option in catalog["extract"]["options"] if option["name"] == "highlight")
        self.assertIs(parse_option["default"], False)
        self.assertNotIn("default", extract_option)
        self.invoke("extract", self.url, "--app", "custom-app")
        self.assertNotIn("enable_highlight", self.business_calls()[-1].args[2])

    def test_default_direct_transport_budget_is_300_seconds(self):
        client = Client(region="cn", environ={"ADP_API_KEY": "isolated-test-key", "USERPROFILE": str(Path.home())})
        response = MagicMock()
        response.__enter__.return_value = response
        response.getcode.return_value = 200
        response.headers = {}
        response.read.return_value = b'{"code":"success","data":{"extraction_result":[]}}'
        opener = Mock()
        opener.open.return_value = response
        with patch("adp_cli.client.build_opener", return_value=opener):
            client._request_at(client.base_url, client.doc("/v1/app/doc/extract/direct-fast"), "POST", b"{}")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 300)

    def test_discovery_explains_timeout_boundaries_and_conditional_defaults(self):
        parsing = catalogue(self.parser, "cn", ("parse", "local"))["command"]
        timeout = next(option for option in parsing["options"] if option["name"] == "timeout")
        self.assertNotIn("default", timeout)
        self.assertNotIn("maximum", timeout)
        self.assertEqual(timeout["minimum"], 1)
        self.assertIn("300", timeout["description"])
        self.assertIn("900", timeout["description"])
        extracting = catalogue(self.parser, "cn", ("extract", "local"))["command"]
        timeout = next(option for option in extracting["options"] if option["name"] == "timeout")
        self.assertNotIn("default", timeout)
        self.assertNotIn("maximum", timeout)
        self.assertEqual(timeout["minimum"], 1)
        self.assertIn("900", timeout["description"])
        self.assertIn("300", timeout["description"])

    def test_fields_follow_mcp_property_types_before_upload(self):
        for fields in ([{"name": "Total", "prompt": 1}],
                       [{"name": "Total", "unrecognized": "value"}]):
            with self.subTest(fields=fields), self.assertRaises(ApiError):
                self.invoke("extract", "input.pdf", "--fields", json.dumps(fields))
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()
        # Both MCP runtimes merge the input rules, which permit an explicit null prompt.
        self.invoke("extract", self.url, "--fields", '[{"name":"Total","prompt":null}]')
        self.assertIsNone(self.business_calls()[0].args[2]["fields"][0]["prompt"])

    def test_one_off_multiple_urls_use_direct_file_objects_without_upload(self):
        urls = ("https://example.test/one.pdf", "https://example.test/two.pdf")
        result = self.invoke("extract", "url", *urls, "--fields", self.fields)
        self.assertEqual(result["status"], "succeeded")
        calls = self.business_calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual({call.args[2]["file"]["url"] for call in calls}, set(urls))
        for call in calls:
            self.assertTrue(call.args[1].endswith("/direct-fast"))
            self.assertEqual(set(call.args[2]["file"]), {"url"})
            self.assertEqual(call.args[2]["fields"], json.loads(self.fields))
        self.client.upload.assert_not_called()

    def test_fields_reject_application_only_options_before_any_request(self):
        for extra in (("--file-name", "invoice.pdf"), ("--pages", "1"), ("--no-wait",),
                      ("--async",), ("--no-highlight",), ("--no-confidence",),
                      ("--no-multi-ticket",), ("--no-verify-invoice",),
                      ("--with-recognition-result",), ("--no-translate-field-values",)):
            with self.subTest(extra=extra), self.assertRaises(ApiError):
                self.invoke("extract", self.url, "--fields", self.fields, *extra)
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()

    def test_file_name_override_is_sent_for_parse_and_app_extraction(self):
        for argv in (("parse", self.url), ("extract", self.url, "--app", "custom-app")):
            with self.subTest(argv=argv):
                self.client.request.reset_mock()
                self.invoke(*argv, "--file-name", "renamed.pdf")
                self.assertEqual(self.business_calls()[0].args[2]["file_name"], "renamed.pdf")

    def test_parse_cannot_switch_to_an_unrelated_application(self):
        with self.assertRaises(ApiError):
            self.invoke("parse", self.url, "--app-id", "different-app")
        self.client.upload.assert_not_called()
        self.client.request.assert_not_called()
        self.invoke("parse", self.url, "--app-id", PARSE_APP_ID)
        self.assertEqual(self.business_calls()[0].args[2]["app_id"], PARSE_APP_ID)

    def test_preset_availability_is_checked_once_before_a_batch(self):
        self.invoke("extract", self.url, self.url + "?copy=2", "--app", "domestic-bills")
        calls = self.client.request.call_args_list
        self.assertEqual([call.args[0] for call in calls], ["GET", "POST", "POST"])
        self.assertTrue(calls[0].args[1].endswith("/app-catalog/detail"))
        for call in calls[1:]:
            self.assertNotIn("model_params", call.args[2])

    def test_inaccessible_or_wrong_preset_never_uploads_or_submits(self):
        for detail in (
            {"app_id": "ootb_v9x2y5z8a1b4c7d0e3f6h9j1k4m7", "source": "custom", "engine_type": "extract"},
            {"app_id": "ootb_v9x2y5z8a1b4c7d0e3f6h9j1k4m7", "source": "preset", "engine_type": "parse"},
            {"app_id": "some-other-preset", "source": "preset", "engine_type": "extract"},
        ):
            self.client.request.reset_mock()
            self.client.request.side_effect = None
            self.client.request.return_value = {"data": detail}
            with self.subTest(detail=detail), self.assertRaises(ApiError):
                self.invoke("extract", "local.pdf", "--app", "domestic-bills")
            self.assertEqual(self.client.request.call_count, 1)
            self.assertEqual(self.client.request.call_args.args[0], "GET")
            self.client.upload.assert_not_called()

    def test_missing_or_wrong_sync_results_are_not_reported_as_success_or_replayed(self):
        for kind, key, flags in (("parse", "doc_recognize_result", ()), ("extract", "extraction_result", ("--app", "custom-app"))):
            for value in (None, {}, "missing"):
                self.client.request.reset_mock()
                self.client.request.side_effect = None
                data = {"status": 4}
                if value != "missing":
                    data[key] = value
                self.client.request.return_value = {"data": data}
                with self.subTest(kind=kind, value=value):
                    result = self.invoke(kind, self.url, *flags)
                    item = result["files"][0]
                    self.assertEqual(item["status"], "failed")
                    self.assertTrue(item["error"]["acceptance_unknown"])
                    self.assertFalse(item["error"]["retryable"])
                    self.assertEqual(len(self.business_calls()), 1)

    def test_sync_empty_result_lists_are_valid_completed_results(self):
        for kind, flags in (("parse", ()), ("extract", ("--app", "custom-app"))):
            with self.subTest(kind=kind):
                result = self.invoke(kind, self.url, *flags)
                self.assertEqual(result["status"], "succeeded")

    def test_failed_app_extraction_keeps_public_reason_and_removes_diagnostic_fields(self):
        reason = "  Upstream rejected the request content.  "
        self.client.request.side_effect = None
        self.client.request.return_value = {"tips": reason, "data": {"status": 5, "response_type": "extract",
                                                                  "message": "internal diagnostic", "error": {"stack": "hidden"},
                                                                  "extraction_result": []}}
        result = self.invoke("extract", self.url, "--app", "custom-app")
        item = result["files"][0]
        self.assertEqual(item["error"]["message"], reason)
        self.assertNotIn("message", item["data"])
        self.assertNotIn("error", item["data"])
        self.assertEqual(item["data"]["extraction_result"], [])
        self.assertEqual(len(self.business_calls()), 1)

    def test_failed_async_receipt_keeps_reference_without_exposing_diagnostics(self):
        self.client.request.side_effect = None
        self.client.request.return_value = {
            "tips": "Submission acknowledgement only",
            "data": {"task_id": "existing", "status": 5, "response_type": "extract",
                     "message": "internal diagnostic", "error": "internal error"},
        }
        result = self.invoke("extract", self.url, "--app", "custom-app", "--no-wait")
        item = result["files"][0]
        self.assertEqual(item["status"], "failed")
        self.assertEqual(item["task_ref"], {"kind": "extract", "id": "existing"})
        self.assertNotIn("message", item["data"])
        self.assertNotIn("error", item["data"])
        self.assertNotEqual(item["error"]["message"], "Submission acknowledgement only")
        self.assertEqual(self.client.request.call_count, 1)

    def test_usage_preserves_zero_and_only_public_nonnegative_values(self):
        result = _usage({"usage": {"credits_consumed": 0, "num_pages": 0,
                                   "billing_breakdown": {"extraction": 0, "recognition": -1, "internal": 200},
                                   "internal": "private"}, "recorded_credits": 0})
        self.assertEqual(result, {"usage_status": "available", "recorded_credits": 0,
                                  "usage": {"credits_consumed": 0, "num_pages": 0, "billing_breakdown": {"extraction": 0}}})
        for amount in (-1, float("nan"), float("inf"), True, "0"):
            with self.subTest(amount=amount):
                invalid = _usage({"usage": {"credits_consumed": amount}, "recorded_credits": amount})
                self.assertEqual(invalid, {"usage_status": "unavailable"})
