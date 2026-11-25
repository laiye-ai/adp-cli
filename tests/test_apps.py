import argparse
import io
import json
import unittest
from unittest.mock import Mock, patch

from adp_cli import apps
from adp_cli.client import ApiError, Client


FIELD = {"field_key": "total", "field_name": "含税总额", "field_type": "number",
         "format": {"mode": "preset", "preset": "decimal", "decimal_places": 2}}
CATEGORY = {"category_key": "invoice", "type_name": "发票", "description": "按原始页分类"}


class ApplicationCommands(unittest.TestCase):
    def setUp(self):
        self.client = Client(base_url="http://127.0.0.1:8000", tenant="tenant-test", environ={})
        self.client.request = Mock()
        self.parser = argparse.ArgumentParser()
        commands = self.parser.add_subparsers(dest="command")
        apps.register(lambda name, desc: commands.add_parser(name, description=desc),
                      argparse.ArgumentParser(add_help=False))

    def invoke(self, *argv, config=None, data=None):
        self.client.request.return_value = {"data": data}
        with patch("sys.stdin", io.StringIO(json.dumps(config, ensure_ascii=False))):
            return apps.execute(self.parser.parse_args(("apps", *argv)), self.client)

    def test_default_list_is_documents_only_and_uses_current_tenant(self):
        listing = {"list": [], "range": {"offset": 0, "size": 20, "total": 0}}
        self.assertEqual(self.invoke("list", data=listing), {"status": "succeeded", "data": listing})
        self.client.request.assert_called_once_with("GET", "/open/agentic_doc_processor/tenant-test/v1/app-catalog",
            params={"engine_type": "document", "source": "all", "offset": 0, "limit": 20, "with_output_schema": "false"})

    def test_filter_and_detail_receive_all_requested_settings(self):
        self.invoke("list", "--type", "extract", "--source", "preset", "--document-type", "发票", "--name", "海外",
                    "--offset", "10", "--limit", "40", "--with-output-schema", data={"list": [], "range": {}})
        self.assertEqual(self.client.request.call_args.kwargs["params"],
                         {"engine_type": "extract", "source": "preset", "document_type": "发票", "app_name": "海外",
                          "offset": 10, "limit": 40, "with_output_schema": "true"})
        self.invoke("get", "my-id", "--config-version", "saved-v1", data={"app_id": "my-id"})
        self.client.request.assert_called_with("GET", self.client.doc("/v1/app-catalog/detail"),
                                               params={"app_id": "my-id", "config_version": "saved-v1"})

    def test_create_extraction_preserves_typed_configuration_and_false_options(self):
        cfg = {"extract_fields": [FIELD], "enable_field_value_translation": False, "enable_highlight": True}
        receipt = {"app_name": "Invoice", "app_id": "my-id", "config_version": "initial"}
        self.assertEqual(self.invoke("create", "--type", "extract", "--name", " Invoice ", "--description", "收据",
                                     "--config", "-", "--timeout", "120", config=cfg, data=receipt)["data"], receipt)
        self.client.request.assert_called_once_with("POST", self.client.doc("/v1/app-manage/create"),
            {**cfg, "app_name": "Invoice", "description": "收据", "ai_function": 1425}, timeout=120)

    def test_create_classifier_has_distinct_payload(self):
        receipt = {"app_name": "Classify", "app_id": "new-id", "config_version": "v1", "ai_function": 1426,
                   "classify_types": [CATEGORY]}
        self.invoke("create", "--type", "classify", "--name", "Classify", "--config", "-", config=[CATEGORY], data=receipt)
        self.client.request.assert_called_once_with("POST", self.client.doc("/v1/app-manage/create"),
            {"ai_function": 1426, "app_name": "Classify", "classify_types": [CATEGORY]}, timeout=300)

    def test_create_defaults_to_extraction(self):
        receipt = {"app_name": "Invoice", "app_id": "new-id", "config_version": "initial", "ai_function": 1425}
        self.invoke("create", "--name", "Invoice", "--config", "-", config=[FIELD], data=receipt)
        self.client.request.assert_called_once_with("POST", self.client.doc("/v1/app-manage/create"),
            {"app_name": "Invoice", "ai_function": 1425, "extract_fields": [FIELD]}, timeout=300)

    def test_reference_version_requires_fields_before_http(self):
        for change in (("--name", "New name"), ("--description", "New description")):
            with self.subTest(change=change), self.assertRaises(ApiError) as failure:
                self.invoke("update", "a", *change, "--config-version", "v1")
            self.assertEqual(failure.exception.code, "INVALID_ARGUMENT")
            self.assertIn("--config", failure.exception.message)
        for version in ("", "   "):
            with self.subTest(version=version), self.assertRaises(ApiError):
                self.invoke("update", "a", "--config", "-", "--config-version", version, config=[FIELD])
        self.client.request.assert_not_called()

    def test_update_supports_legacy_keyless_fields_and_metadata_only(self):
        fields = [{"field_name": "Lines", "field_type": "table", "sub_fields": [{"field_name": "商品"}]}, FIELD]
        self.invoke("update", "a", "--config", "-", "--config-version", "base", config=fields, data={"app_id": "a"})
        self.client.request.assert_called_with("POST", self.client.doc("/v1/app-catalog/extraction/update"),
                                               {"app_id": "a", "config_version": "base", "extract_fields": fields})
        self.invoke("update", "a", "--description", "", data={"app_id": "a", "config_version": None})
        self.client.request.assert_called_with("POST", self.client.doc("/v1/app-catalog/extraction/update"),
                                               {"app_id": "a", "description": ""})

    def test_delete_uses_editable_extraction_boundary_and_keeps_failure_message(self):
        self.invoke("delete", "a", data={"success": True})
        self.client.request.assert_called_once_with("POST", self.client.doc("/v1/app-catalog/extraction/delete"), {"app_id": "a"})
        with self.assertRaises(ApiError) as failed:
            self.invoke("delete", "a", data={"success": False, "message": "归属校验失败"})
        self.assertEqual((failed.exception.code, failed.exception.message), ("DELETE_FAILED", "归属校验失败"))

    def test_invalid_parameters_and_incompatible_configs_never_submit(self):
        create = ("create", "--type", "extract", "--name", "Example", "--config", "-")
        classify = ("create", "--type", "classify", "--name", "Example", "--config", "-")
        table = {"field_name": "Rows", "field_key": "rows", "field_type": "table",
                 "sub_fields": [{"field_key": "TOTAL", "field_name": "文本"}]}
        cases = (
            (("list", "--offset", "-1"), None, "--offset"),
            (("list", "--limit", "1001"), None, "--limit"),
            (("list", "--type", "parse", "--document-type", "发票"), None, "--document-type"),
            (("update", "a", "--config-version", "v1"), None, "--config-version"),
            (create, [FIELD, table], "sub_fields[0].field_key"),
            (create, [{"field_name": "缺少类型"}], ".field_type"),
            (create, {"extract_fields": [FIELD], "ai_function": 1406}, "ai_function"),
            (create, {"extract_fields": [FIELD], "enable_highlight": 1}, "enable_highlight"),
            (create, [dict(FIELD, format={"mode": "preset", "preset": "datetime"})], "format.preset"),
            (create, [dict(FIELD, format={"mode": "custom", "instruction": ""})], "format.instruction"),
            (create, [], "extract_fields"),
            (classify, [CATEGORY, dict(CATEGORY, category_key="invoice2")], "type_name"),
            (classify, [dict(CATEGORY, category_key="0-invalid")], "category_key"),
            (classify, {"extract_fields": [FIELD]}, "extract_fields"),
            (("update", "a", "--config", "-"), {"extract_fields": [FIELD], "enable_highlight": True}, "enable_highlight"),
        )
        for argv, config, error_path in cases:
            with self.subTest(argv=argv, error_path=error_path), self.assertRaises(ApiError) as failure:
                self.invoke(*argv, config=config)
            self.assertEqual(failure.exception.code, "INVALID_ARGUMENT")
            self.assertIn(error_path, failure.exception.message)
        self.client.request.assert_not_called()

    def test_language_applies_to_nested_fields_and_json_input(self):
        for lang, format_hint, json_hint in (("en", "provide the desired custom format", "Invalid JSON at line"),
                                             ("zh", "请说明需要的自定义格式", "JSON 格式有误")):
            with self.subTest(lang=lang):
                self.client.lang = lang
                argv = ("create", "--type", "extract", "--name", "合同", "--config", "-")
                with self.assertRaises(ApiError) as field_error:
                    self.invoke(*argv, config=[dict(FIELD, format={"mode": "custom"})])
                self.assertIn("extract_fields[0].format.instruction", field_error.exception.message)
                self.assertIn(format_hint, field_error.exception.message)
                with patch("sys.stdin", io.StringIO("{")), self.assertRaises(ApiError) as json_error:
                    apps.execute(self.parser.parse_args(("apps", *argv)), self.client)
                self.assertIn(json_hint, json_error.exception.message)
        self.client.request.assert_not_called()

    def test_unverifiable_write_receipts_never_repeat_the_operation(self):
        cases = [(("get", "a"), {"app_id": "other"}, False),
                 (("list",), {"list": []}, False),
                 (("delete", "a"), {}, True),
                 (("update", "a", "--name", "N"), {"app_id": "other"}, True),
                 (("create", "--type", "extract", "--name", "N", "--config", "-"), {"app_id": "b"}, True)]
        for argv, receipt, write in cases:
            with self.subTest(argv=argv), self.assertRaises(ApiError) as failure:
                self.invoke(*argv, data=receipt, config=[FIELD])
            self.assertEqual(failure.exception.code, "INVALID_RESPONSE")
            self.assertEqual(failure.exception.acceptance_unknown, write)
        self.assertEqual(self.client.request.call_count, len(cases))
