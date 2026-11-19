import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]


def request_path(request):
    return urlsplit(request[1]).path


class MockADP(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def handle_request(self):
        payload = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.requests.append((self.command, self.path, self.headers, payload))
        status, body = self.server.respond(self.command, urlsplit(self.path).path, payload)
        encoded = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class CLITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.env = {name: value for name, value in os.environ.items()
                    if not name.startswith("ADP_") and name != "API_SOURCE"}
        self.env.update(HOME=self.tmp.name, USERPROFILE=self.tmp.name,
                        ADP_CLI_PYTHON=os.sys.executable)
        self.node = shutil.which("node")
        if not self.node:
            self.skipTest("Node.js is required by the launcher")

    def invoke(self, *args, stdin=None, json_mode=True):
        if json_mode:
            args += ("--json",)
        response = subprocess.run(
            [self.node, str(ROOT / "bin" / "adp.cjs"), *args],
            cwd=self.directory, env=self.env, input=stdin, text=True,
            encoding="utf-8", capture_output=True, timeout=12,
        )
        if json_mode:
            return response.returncode, json.loads(response.stdout)
        return response.returncode, response.stdout

    def serve(self, respond):
        server = ThreadingHTTPServer(("127.0.0.1", 0), MockADP)
        server.respond = respond
        server.requests = []
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.env["ADP_API_BASE_URL"] = f"http://127.0.0.1:{server.server_port}"
        self.env["ADP_API_KEY"] = "isolated-test-key"
        return server.requests

    def assert_request_source(self, requests, utm_source):
        for method, target, headers, _ in requests:
            with self.subTest(method=method, path=target):
                self.assertEqual(parse_qs(urlsplit(target).query).get("utm_source"), [utm_source])
                self.assertEqual(headers["X-Api-Source"], utm_source)

    def test_skills_prints_absolute_directory_and_guide_tree(self):
        self.env["ADP_REGION"] = "invalid-region"
        code, output = self.invoke("skills", json_mode=False)
        self.assertEqual(code, 0)
        guide_dir = ROOT / "skills" / "adp-cli"
        lines = output.splitlines()
        self.assertEqual(lines[0], str(guide_dir))
        self.assertIn("├── README.md", lines)
        self.assertIn("└── references/", lines)
        for reference in (guide_dir / "references").glob("*.md"):
            self.assertTrue(any(line.endswith(f"── {reference.name}") for line in lines), reference.name)
        self.assertEqual(lines[-1], "先打开 README.md，再按任务读取 references/ 中的参考文档。")
        self.assertFalse((guide_dir / "SKILL.md").exists())
        self.assertTrue((guide_dir / "README.md").read_text(encoding="utf-8").startswith("# "))

    def test_skills_rejects_json_and_topics(self):
        for argv in (("skills", "--json"), ("--json", "skills"), ("skills", "extract")):
            with self.subTest(argv=argv):
                code, output = self.invoke(*argv, json_mode=False)
                self.assertEqual(code, 2)
                self.assertEqual(output, "")

    def test_region_filters_help(self):
        _, china_help = self.invoke("--region", "cn", "--help", json_mode=False)
        self.assertIn("verify-invoice", china_help)
        _, help_text = self.invoke("--region", "global", "--help", json_mode=False)
        self.assertNotIn("verify-invoice", help_text)
        self.assertNotIn("app-id", help_text)
        self.assertNotIn("upload", help_text)
        _, extract_help = self.invoke("extract", "--region", "global", "--help", json_mode=False)
        self.assertIn("--fields JSON", extract_help)
        self.assertIn("--fields-file", extract_help)
        self.assertNotIn("--verify-invoice", extract_help)
        self.assertNotIn("--disable-collaboration", extract_help)
        _, china_extract_help = self.invoke("extract", "--region", "cn", "--help", json_mode=False)
        self.assertIn("--verify-invoice", china_extract_help)

    def test_global_verify_is_rejected_before_file_or_network(self):
        code, output = self.invoke("verify-invoice", "--input", "missing.json", "--region", "global")
        self.assertEqual(code, 2)
        self.assertEqual(output["error"]["code"], "UNSUPPORTED_REGION")

    def test_verify_help_describes_the_supported_types_and_result_contract(self):
        code, output = self.invoke("verify-invoice", "--region", "cn", "--help", json_mode=False)
        self.assertEqual(code, 0)
        for name in ("vat_special_invoice", "vat_electronic_special_invoice", "vat_common_invoice",
                     "vat_electronic_invoice", "vat_roll_invoice", "vat_electronic_special_invoice_new",
                     "vat_electronic_invoice_new", "motor_vehicle_sale_invoice", "used_car_purchase_invoice",
                     "electronic_air_transport", "electronic_train_ticket"):
            self.assertIn(name, output)
        for field in ("fpNumber", "fpDate", "fpCode", "fpAmount", "fpNoTaxAmount", "fpCRC", "instance_id"):
            self.assertIn(field, output)
        for status in ("consistent", "inconsistent", "not_found", "unverifiable", "unsupported", "unknown"):
            self.assertIn(status, output)
        self.assertIn("usage_status=unavailable", output)
        self.assertIn("不自动重新提交", output)

    def test_verify_enforces_all_eleven_invoice_type_requirements_before_post(self):
        requests = self.serve(lambda method, path, body: (200, {
            "code": "success", "data": {"result": {"fpVerification": "查验成功发票一致"}},
        }))
        details = self.directory / "invoice-details.json"
        matrix = (
            ("vat_special_invoice", ("fpCode", "fpNoTaxAmount")),
            ("vat_electronic_special_invoice", ("fpCode", "fpNoTaxAmount")),
            ("vat_common_invoice", ("fpCode", "fpCRC")),
            ("vat_electronic_invoice", ("fpCode", "fpCRC")),
            ("vat_roll_invoice", ("fpCode", "fpCRC")),
            ("vat_electronic_special_invoice_new", ("fpAmount",)),
            ("vat_electronic_invoice_new", ("fpAmount",)),
            ("motor_vehicle_sale_invoice", ("fpCode", "fpNoTaxAmount")),
            ("used_car_purchase_invoice", ("fpCode", "fpAmount")),
            ("electronic_air_transport", ("fpAmount",)),
            ("electronic_train_ticket", ("fpAmount",)),
        )
        values = {"fpCode": "000001", "fpNoTaxAmount": "90.001", "fpAmount": "100.001", "fpCRC": "000123456789"}
        for kind, fields in matrix:
            body = {"type_key": kind, "fpNumber": "0000123", "fpDate": "2026/06/01",
                    **{field: values[field] for field in fields}}
            for field in ("fpNumber", "fpDate", *fields):
                with self.subTest(kind=kind, missing=field):
                    before = len(requests)
                    incomplete = dict(body)
                    incomplete.pop(field)
                    details.write_text(json.dumps(incomplete), encoding="utf-8")
                    code, output = self.invoke("verify-invoice", "--input", str(details), "--region", "cn",
                                               "--api-base-url", self.env["ADP_API_BASE_URL"])
                    self.assertEqual(code, 2, output)
                    self.assertEqual(output["error"]["code"], "INVALID_ARGUMENT")
                    self.assertEqual(len(requests), before)
            details.write_text(json.dumps(body), encoding="utf-8")
            code, output = self.invoke("verify-invoice", "--input", str(details), "--region", "cn",
                                       "--api-base-url", self.env["ADP_API_BASE_URL"])
            self.assertEqual(code, 0, output)
            self.assertEqual(json.loads(requests[-1][3]), body)
            self.assertEqual(requests[-1][0], "POST")
            self.assertTrue(request_path(requests[-1]).endswith("/v1/app/invoice/verify"))
        self.assertEqual(len(requests), 11)

    def test_verify_preserves_all_verdicts_usage_and_raw_data_without_retrying(self):
        invoice = {"fpNumber": "0000123", "fpDate": "2026-06-01", "fpAmount": "100.00"}
        current = {}
        requests = self.serve(lambda method, path, body: (200, current["response"]))
        details = self.directory / "invoice-details.json"
        details.write_text(json.dumps(invoice), encoding="utf-8")
        usage = {"credits_consumed": 0.5, "billing_breakdown": {"invoice_verification": 0.5}}
        zero_usage = {"credits_consumed": 0, "billing_breakdown": {"invoice_verification": 0}}
        cases = (
            (" 查验成功发票一致 ", "consistent", None, {"usage": usage}),
            ("查验成功发票不一致", "inconsistent", None, {"recorded_credits": 0}),
            ("发票不存在", "not_found", None, {"usage": zero_usage}),
            ("查验成功发票一致", "consistent", None, {}),
            ("未能查验", "unverifiable", "INVOICE_UNVERIFIABLE", {"usage": usage}),
            ("不支持查验", "unsupported", "INVOICE_VERIFICATION_UNSUPPORTED", {}),
            ("未发布的新状态", "unknown", "INVOICE_VERIFICATION_UNKNOWN", {"usage": usage}),
            ("", "unknown", "INVOICE_VERIFICATION_UNKNOWN", {}),
            (None, "unknown", "INVOICE_VERIFICATION_UNKNOWN", {}),
        )
        for verdict, expected, error_code, recorded in cases:
            with self.subTest(verdict=verdict, recorded=recorded):
                data = {"result": {"fpVerification": verdict, "fpIsVoided": "已作废", "extra": "preserved"},
                        "metadata": {"billable_pages": 1, "trace_id": "fixture-trace"}}
                current["response"] = {"code": "success", "data": data, **recorded}
                before = len(requests)
                code, output = self.invoke("verify-invoice", "--input", str(details), "--region", "cn",
                                           "--api-base-url", self.env["ADP_API_BASE_URL"], "--export", "verification.json")
                self.assertEqual(code, 1 if error_code else 0, output)
                self.assertEqual(output["status"], "failed" if error_code else "succeeded")
                self.assertEqual(output["verification_status"], expected)
                self.assertEqual(output["data"], data)
                self.assertEqual(json.loads((self.directory / "verification.json").read_text(encoding="utf-8")), output)
                if error_code:
                    self.assertEqual(output["error"]["code"], error_code)
                    self.assertFalse(output["error"]["retryable"])
                self.assertEqual(output["usage_status"], "available" if recorded else "unavailable")
                if "usage" in recorded:
                    self.assertEqual(output["usage"], recorded["usage"])
                else:
                    self.assertNotIn("usage", output)
                if "recorded_credits" in recorded:
                    self.assertEqual(output["recorded_credits"], 0)
                else:
                    self.assertNotIn("recorded_credits", output)
                self.assertEqual(len(requests), before + 1)
                self.assertEqual(requests[-1][0], "POST")
                self.assertEqual(json.loads(requests[-1][3]), invoice)

    def test_verify_http_and_missing_data_failures_keep_unknown_usage_and_do_not_retry(self):
        current = {}
        requests = self.serve(lambda method, path, body: current["response"])
        for response, expected in (
            ((503, {"code": "server_error"}), "ADP_API_ERROR"),
            ((200, {"code": "success", "data": None}), "INVALID_RESPONSE"),
        ):
            with self.subTest(response=response):
                current["response"] = response
                before = len(requests)
                code, output = self.invoke("verify-invoice", "--input", "-", "--region", "cn",
                                           "--api-base-url", self.env["ADP_API_BASE_URL"],
                                           stdin=json.dumps({"fpNumber": "0001", "fpDate": "2026-06-01", "fpAmount": "100.00"}))
                self.assertEqual(code, 1, output)
                self.assertEqual(output["error"]["code"], expected)
                self.assertTrue(output["error"]["acceptance_unknown"])
                self.assertFalse(output["error"]["retryable"])
                self.assertEqual(output["usage_status"], "unavailable")
                self.assertNotIn("usage", output)
                self.assertEqual(len(requests), before + 1)
                self.assertEqual(requests[-1][0], "POST")

    def test_verify_transport_failure_preserves_acceptance_flags_after_one_post_attempt(self):
        from adp_cli.client import Client
        from adp_cli.operations import _verify_invoice

        details = self.directory / "invoice-details.json"
        details.write_text(json.dumps({"fpNumber": "0001", "fpDate": "2026-06-01", "fpAmount": "100.00"}), encoding="utf-8")
        client = Client(base_url="http://127.0.0.1:9", region="cn", environ={"ADP_API_KEY": "isolated-test-key"})
        with patch("adp_cli.client.build_opener") as opener:
            opener.return_value.open.side_effect = URLError("disconnected")
            output = _verify_invoice(SimpleNamespace(input=str(details)), client)
        self.assertEqual(output["status"], "failed")
        self.assertEqual(output["usage_status"], "unavailable")
        self.assertEqual(output["error"]["code"], "NETWORK_ERROR")
        self.assertTrue(output["error"]["acceptance_unknown"])
        self.assertFalse(output["error"]["retryable"])
        self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertEqual(opener.return_value.open.call_args.args[0].get_method(), "POST")

    def test_invalid_command_has_one_json_error(self):
        code, output = self.invoke("bad-command")
        self.assertEqual(code, 2)
        self.assertEqual(output["error"]["type"], "INVALID_ARGUMENT")

    def test_missing_key_points_to_selected_region(self):
        code, output = self.invoke("doctor", "--region", "global")
        self.assertEqual(code, 4)
        self.assertEqual(output["error"]["code"], "MISSING_API_KEY")
        action_url = urlsplit(output["error"]["action_url"])
        self.assertEqual(action_url.hostname, "adp-global.laiye.com")
        self.assertEqual(parse_qs(action_url.query), {"from": ["getkey"], "utm_source": ["cli_v2"]})

    def test_config_roundtrip_masks_key(self):
        key = "temp-config-test-value"
        code, output = self.invoke("config", "set", "--region", "global", "--api-key-stdin", stdin=key + "\n")
        self.assertEqual(code, 0, output)
        self.assertNotIn(key, json.dumps(output))
        self.assertNotIn(key, (self.directory / ".adp" / "config.json").read_text(encoding="utf-8"))
        code, config = self.invoke("config", "get")
        self.assertEqual(code, 0)
        self.assertEqual(config["region"], "global")
        self.assertEqual(config["api_key_masked"], "********")
        self.assertEqual(self.invoke("config", "clear")[0], 0)
        self.assertIsNone(self.invoke("config", "get")[1]["region"])

    def test_utm_source_persists_and_reaches_all_openapi_requests(self):
        source = "skill-marketplace"
        code, saved = self.invoke("config", "set", "--utm-source", source)
        self.assertEqual(code, 0, saved)
        profile = self.directory / ".adp" / "config.json"
        stored = json.loads(profile.read_text(encoding="utf-8"))
        self.assertEqual(stored["utm_source"], source)
        code, saved = self.invoke("config", "set", "--region", "global", "--api-key-stdin",
                                  stdin="isolated-test-key\n")
        self.assertEqual(code, 0, saved)
        stored = json.loads(profile.read_text(encoding="utf-8"))
        self.assertEqual(stored["utm_source"], source)
        code, config = self.invoke("config", "get")
        self.assertEqual(code, 0, config)
        self.assertEqual(config["utm_source"], source)
        self.assertTrue(config["configured"])

        def respond(method, path, body):
            if path.endswith("/files/upload"):
                return 200, {"code": "success", "data": {"download_url": "https://example.test/one.pdf"}}
            if path.endswith("/app/run"):
                return 200, {"code": "success", "data": {"run_id": "run-1", "status": "succeeded"}}
            if path.endswith("/app/run/query/task/run-1"):
                return 200, {"code": "success", "data": {"run_id": "run-1", "status": "succeeded"}}
            if path.endswith("/webhook/list"):
                return 200, {"code": "success", "data": {}}
            return 404, {"code": "unexpected"}

        requests = self.serve(respond)
        (self.directory / "one.pdf").write_bytes(b"%PDF-1.4\n")
        code, workflow = self.invoke("workflow", "finance_payable", "one.pdf")
        self.assertEqual(code, 0, workflow)
        self.assertEqual([request[0] for request in requests], ["POST", "POST", "GET"])
        self.assert_request_source(requests, source)

        requests.clear()
        self.env["ADP_UTM_SOURCE"] = "partner-skill"
        code, config = self.invoke("config", "get")
        self.assertEqual(code, 0, config)
        self.assertEqual(config["utm_source"], "partner-skill")
        code, webhook = self.invoke("webhook", "get-config", "--app-id", "fixture-app")
        self.assertEqual(code, 0, webhook)
        self.assertEqual(len(requests), 1)
        self.assertEqual(parse_qs(urlsplit(requests[0][1]).query)["app_id"], ["fixture-app"])
        self.assert_request_source(requests, "partner-skill")

    @unittest.skipUnless(os.name == "nt", "Windows Python launcher")
    def test_windows_python_fallback_runs_the_cli_once(self):
        preload = self.directory / "launcher.cjs"
        preload.write_text('''
const child = require("node:child_process");
const fs = require("node:fs");
const original = child.spawnSync;
const trace = [];
const mode = process.env.ADP_LAUNCH_TEST_CASE;
child.spawnSync = (program, args, options) => {
  const probing = args.includes("-S");
  trace.push([program, probing ? "probe" : "run"]);
  if (program === "py") {
    if (mode === "cli-103" && probing) return { status: 0 };
    return { status: 103 };
  }
  if (mode === "store-alias" && program === "python") return { status: 9009 };
  return original(process.env.ADP_LAUNCH_TEST_PYTHON, args, options);
};
process.on("exit", () => fs.writeFileSync(process.env.ADP_LAUNCH_TEST_TRACE, JSON.stringify(trace)));
''', encoding="utf-8")
        trace = self.directory / "trace.json"
        for mode, exit_code, expected in (
            ("missing-py", 0, [["py", "probe"], ["python", "probe"], ["python", "run"]]),
            ("store-alias", 0, [["py", "probe"], ["python", "probe"], ["python3", "probe"], ["python3", "run"]]),
            ("cli-103", 103, [["py", "probe"], ["py", "run"]]),
        ):
            with self.subTest(mode=mode):
                env = {**self.env, "ADP_LAUNCH_TEST_CASE": mode,
                       "ADP_LAUNCH_TEST_PYTHON": os.sys.executable, "ADP_LAUNCH_TEST_TRACE": str(trace)}
                result = subprocess.run(
                    [self.node, "--require", str(preload), str(ROOT / "bin" / "adp.cjs"), "version", "--json"],
                    cwd=self.directory, env=env, encoding="utf-8", capture_output=True, timeout=12,
                )
                self.assertEqual(result.returncode, exit_code, result.stderr)
                self.assertEqual(json.loads(trace.read_text(encoding="utf-8")), expected)
                if exit_code == 0:
                    self.assertTrue(json.loads(result.stdout)["version"].startswith("2."))

    def test_local_extract_and_query_preserve_task_and_usage(self):
        def respond(method, path, payload):
            if path.endswith("/files/upload"):
                return 200, {"code": "success", "data": {
                    "download_url": "https://example.com/tmp/invoice.pdf", "file_name": "invoice.pdf",
                    "content_type": "application/pdf",
                }}
            if path.endswith("/app/doc/extract/create/task"):
                return 200, {"code": "success", "data": {"task_id": "extract-1"}}
            if path.endswith("/app/doc/extract/query/task/extract-1"):
                return 200, {"code": "success", "data": {
                    "task_id": "extract-1", "status": 4, "extraction_result": [{"text": "123"}],
                    "usage": {"num_pages": 1, "credits_consumed": 0.8, "billing_breakdown": {"extraction": 0.8}},
                }}
            return 404, {"code": "unexpected"}

        requests = self.serve(respond)
        (self.directory / "invoice.pdf").write_bytes(b"%PDF-1.4\n")
        code, submitted = self.invoke("extract", "invoice.pdf", "--app", "overseas-invoice",
                                      "--no-wait", "--export", "tasks.json")
        self.assertEqual(code, 0, submitted)
        self.assertEqual(submitted["files"][0]["task_ref"], {"id": "extract-1", "kind": "extract"})
        self.assertEqual(len(requests), 2)
        self.assertIn(b'sharing_scope', requests[0][3])
        self.assertEqual(requests[0][2]["X-API-KEY"], self.env["ADP_API_KEY"])
        self.assertEqual(json.loads(requests[1][3])["app_id"], "ootb_r3s6t9u2v5w8x1y4z7a0b3c6d9e2")
        self.assertEqual(json.loads(requests[1][3])["model_params"], {"disable_collaboration": True})
        code, final = self.invoke("query", "--file", "tasks.json", "--watch")
        self.assertEqual(code, 0, final)
        self.assertEqual(final["files"][0]["status"], "succeeded")
        self.assertEqual(final["files"][0]["usage"]["credits_consumed"], 0.8)
        self.assertEqual([record[0] for record in requests], ["POST", "POST", "GET"])
        self.assert_request_source(requests, "cli_v2")

    def test_domestic_extract_disables_collaboration_by_default(self):
        requests = self.serve(lambda method, path, body: (200, {"code": "success", "data": {"task_id": "extract-1"}}))
        code, output = self.invoke("extract", "https://example.com/invoice.pdf", "--app", "domestic-bills",
                                   "--api-base-url", self.env["ADP_API_BASE_URL"], "--region", "cn",
                                   "--no-wait")
        self.assertEqual(code, 0, output)
        self.assertEqual(len(requests), 1)
        self.assertEqual(json.loads(requests[0][3])["model_params"], {"disable_collaboration": True})

    def test_legacy_url_list_submits_urls_without_uploading_the_list(self):
        requests = self.serve(lambda method, path, body: (200, {"code": "success", "data": {"task_id": "task-1"}}))
        urls = ["https://example.test/a.pdf", "https://example.test/b.pdf"]
        (self.directory / "urls.txt").write_text("\n".join(urls), encoding="utf-8")
        code, output = self.invoke("extract", "url", "urls.txt", "--app-id", "fixture-app", "--async", "--no-wait")
        self.assertEqual(code, 0, output)
        self.assertEqual([item["input"] for item in output["files"]], urls)
        self.assertEqual(len(requests), 2)
        self.assertTrue(all(request_path(request).endswith("/extract/create/task") for request in requests))
        self.assertCountEqual([json.loads(body)["file_url"] for _, _, _, body in requests], urls)

    def test_empty_legacy_url_list_is_rejected_before_submission(self):
        requests = self.serve(lambda method, path, body: (200, {"code": "success"}))
        (self.directory / "urls.txt").write_text("# empty list\n", encoding="utf-8")
        code, output = self.invoke("extract", "url", "urls.txt", "--app-id", "fixture-app", "--async", "--no-wait")
        self.assertEqual(code, 2, output)
        self.assertEqual(requests, [])

    def test_file_in_positional_and_input_list_is_submitted_once(self):
        def respond(method, path, payload):
            if path.endswith("/files/upload"):
                return 200, {"code": "success", "data": {"download_url": "https://example.test/one.pdf"}}
            return 200, {"code": "success", "data": {"task_id": "task-1"}}

        requests = self.serve(respond)
        file = self.directory / "one.pdf"
        file.write_bytes(b"%PDF-1.4\n")
        (self.directory / "duplicate-path.txt").write_text(f"one.pdf\n{file.as_uri()}\n", encoding="utf-8")
        code, output = self.invoke("extract", "one.pdf", "--input-list", "duplicate-path.txt",
                                   "--app", "domestic-bills", "--region", "cn", "--api-base-url",
                                   self.env["ADP_API_BASE_URL"], "--no-wait", "--concurrency", "1")
        self.assertEqual(code, 0, output)
        self.assertEqual([item["input"] for item in output["files"]], ["one.pdf"])
        self.assertEqual(len(requests), 2)
        self.assertTrue(request_path(requests[0]).endswith("/files/upload"))
        self.assertTrue(request_path(requests[1]).endswith("/extract/create/task"))

    def test_chargeable_submission_is_not_retried_on_503(self):
        requests = self.serve(lambda method, path, body: (503, {"code": "server_error"}))
        code, output = self.invoke("extract", "https://example.com/invoice.pdf",
                                   "--app", "overseas-invoice", "--retry", "2")
        self.assertEqual(code, 1, output)
        self.assertTrue(output["files"][0]["error"]["acceptance_unknown"])
        self.assertEqual([record[0] for record in requests], ["POST"])

    def test_watch_reports_query_errors_and_retains_original_reference(self):
        outcomes = [401, 503]

        def respond(method, path, body):
            return outcomes[0], {"code": "server_error"}

        requests = self.serve(respond)
        for http, expected_exit, expected_requests in ((401, 4, 1), (503, 1, 4)):
            with self.subTest(http=http):
                outcomes[0] = http
                requests.clear()
                code, result = self.invoke("query", "extract", "task-1", "--watch", "--wait-timeout", "10")
                item = result["files"][0]
                self.assertEqual(code, expected_exit, result)
                self.assertEqual(item["status"], "pending")
                self.assertEqual(item["wait_status"], "query_failed")
                self.assertEqual(item["query_error"]["http_status"], http)
                self.assertEqual(item["task_ref"], {"kind": "extract", "id": "task-1"})
                self.assertEqual([record[0] for record in requests], ["GET"] * expected_requests)

    def test_query_missing_task_maps_business_error_to_resource_exit(self):
        self.serve(lambda method, path, body: (200, {"code": "server_error", "error": {"code": "TASK_NOT_AVAILABLE"}}))
        for extra in ((), ("--watch",)):
            with self.subTest(watch=bool(extra)):
                code, result = self.invoke("query", "classify", "task-1", *extra)
                self.assertEqual(code, 3, result)
                item = result["files"][0]
                self.assertEqual(item["task_ref"], {"kind": "classify", "id": "task-1"})
                error = item.get("query_error") or item["error"]
                self.assertEqual(error["code"], "TASK_NOT_AVAILABLE")

    def test_watch_timeout_after_successful_pending_query_keeps_exit_zero(self):
        requests = self.serve(lambda method, path, body: (200, {"code": "success", "data": {"task_id": "task-1", "status": 2}}))
        code, result = self.invoke("query", "extract", "task-1", "--watch", "--wait-timeout", "1")
        self.assertEqual(code, 0, result)
        item = result["files"][0]
        self.assertEqual(item["wait_status"], "timeout")
        self.assertEqual(item["task_ref"], {"kind": "extract", "id": "task-1"})
        self.assertNotIn("query_error", item)
        self.assertEqual([record[0] for record in requests], ["GET"])

    def test_task_queries_identifiers_and_retains_query_compatibility(self):
        def respond(method, path, body):
            kind = "workflow" if "/app/run/" in path else "parse"
            key = "run_id" if kind == "workflow" else "task_id"
            return 200, {"code": "success", "data": {key: "task-1", "status": "succeeded" if kind == "workflow" else 4},
                         "usage": {"credits_consumed": 0.5}}

        requests = self.serve(respond)
        manifest = self.directory / "tasks.json"
        manifest.write_text(json.dumps({"files": [{"task_ref": {"kind": "parse", "id": "task-1"}}]}))
        cases = (
            ("task", "parse", "task-1"),
            ("task", "--task-id", "task-1", "--task-type", "parse"),
            ("task", "--task-ref", '{"kind":"parse","id":"task-1"}'),
            ("task", "--file", str(manifest)),
            ("query", "parse", "task-1"),
            ("task", "--run-id", "task-1"),
        )
        for argv in cases:
            with self.subTest(argv=argv):
                code, result = self.invoke(*argv)
                self.assertEqual(code, 0, result)
                item = result["files"][0]
                self.assertEqual(item["status"], "succeeded")
                self.assertEqual(item["usage"]["credits_consumed"], 0.5)
                self.assertEqual(item["task_ref"]["kind"], "workflow" if "--run-id" in argv else "parse")
        self.assertEqual([request[0] for request in requests], ["GET"] * len(cases))

    def test_task_rejects_ambiguous_or_invalid_identifiers_before_requests(self):
        requests = self.serve(lambda *_: (500, {}))
        for argv in (
            (), ("--task-id", "task-1"), ("--task-type", "parse"),
            ("parse", "task-1", "--run-id", "run-1"),
            ("--task-ref", '{"kind":"parse","id":"task-1"}', "--task-id", "task-1", "--task-type", "parse"),
            ("--task-ref", '{}'), ("--task-ref", 'null'),
            ("--run-id", "../run-1"),
            ("parse", "task-1", "--action", "cancel", "--watch"),
        ):
            with self.subTest(argv=argv):
                code, result = self.invoke("task", *argv)
                self.assertEqual(code, 2, result)
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(requests, [])

    def test_task_cancels_document_tasks_and_recognizes_cancelled_queries(self):
        def respond(method, path, body):
            if method == "POST":
                return 200, {"code": "success", "data": {
                    "task_id": "task-1", "status": "cancelled", "cancelled": True, "already_cancelled": False,
                }}
            return 200, {"code": "success", "data": {
                "task_id": "task-1", "status": "cancelled" if "/classify/" in path else 6,
            }}

        requests = self.serve(respond)
        for kind, route in (("parse", "recognize"), ("extract", "extract"), ("classify", "classify")):
            with self.subTest(kind=kind):
                code, result = self.invoke("task", kind, "task-1", "--action", "cancel")
                self.assertEqual(code, 0, result)
                item = result["files"][0]
                self.assertEqual(item["task_ref"], {"kind": kind, "id": "task-1"})
                self.assertTrue(item["data"]["cancelled"])
                self.assertEqual(item["status"], "succeeded")
                self.assertNotIn("usage", item)
                self.assertTrue(request_path(requests[-1]).endswith(f"/doc/{route}/cancel/task/task-1"))
                self.assertEqual(requests[-1][3], b"")
                for command in ("task", "query"):
                    code, queried = self.invoke(command, kind, "task-1")
                    self.assertEqual(code, 0, queried)
                    self.assertEqual(queried["files"][0]["status"], "cancelled")
                    self.assertNotIn("error", queried["files"][0])

    def test_task_cancellation_retains_actual_state_and_does_not_retry_unknown_acceptance(self):
        outcome = {"value": "running"}

        def respond(method, path, body):
            state = outcome["value"]
            if state == "http-error":
                return 503, {"code": "server_error"}
            data = {"task_id": "task-1", "status": state,
                    "cancelled": state == "cancelled", "already_cancelled": state == "cancelled"}
            if state == "malformed":
                data.update(status="cancelled", cancelled=1)
            return 200, {"code": "success", "data": data}

        requests = self.serve(respond)
        for state, expected_exit in (("running", 5), ("succeeded", 5), ("failed", 5),
                                     ("cancelled", 0), ("malformed", 1), ("http-error", 1)):
            with self.subTest(state=state):
                outcome["value"] = state
                requests.clear()
                code, result = self.invoke("task", "extract", "task-1", "--action", "cancel")
                self.assertEqual(code, expected_exit, result)
                item = result["files"][0]
                self.assertEqual(len(requests), 1)
                self.assertEqual(requests[0][0], "POST")
                if state in ("malformed", "http-error"):
                    self.assertTrue(item["error"]["acceptance_unknown"])
                    self.assertFalse(item["error"]["retryable"])
                elif state == "cancelled":
                    self.assertTrue(item["data"]["already_cancelled"])
                else:
                    self.assertEqual(item["data"]["status"], state)
                    self.assertEqual(item["error"]["code"], "TASK_NOT_CANCELLABLE")
                if state != "cancelled":
                    self.assertEqual(item["next_steps"][0]["arguments"], ["extract", "task-1"])

    def test_task_workflow_cancellation_is_rejected_without_authentication_or_requests(self):
        requests = self.serve(lambda *_: (500, {}))
        self.env.pop("ADP_API_KEY")
        code, result = self.invoke("task", "--run-id", "run-1", "--action", "cancel")
        self.assertEqual(code, 2, result)
        self.assertEqual(result["files"][0]["error"]["code"], "TASK_CANCELLATION_UNSUPPORTED")
        self.assertEqual(requests, [])

    def test_task_queries_of_completed_and_cancelled_tasks_exit_zero_without_losing_states(self):
        def respond(method, path, body):
            task_id = path.rsplit("/", 1)[-1]
            return 200, {"code": "success", "data": {"task_id": task_id, "status": 6 if task_id == "cancelled-1" else 4}}

        requests = self.serve(respond)
        manifest = self.directory / "mixed.json"
        manifest.write_text(json.dumps([
            {"kind": "parse", "id": "cancelled-1"}, {"kind": "extract", "id": "done-1"},
        ]))
        for command in ("task", "query"):
            code, result = self.invoke(command, "--file", str(manifest))
            self.assertEqual(code, 0, result)
            self.assertEqual([item["status"] for item in result["files"]], ["cancelled", "succeeded"])
        self.assertEqual([request[0] for request in requests], ["GET"] * 4)

    def test_cancelled_processing_result_still_exits_nonzero(self):
        self.serve(lambda *_: (200, {"code": "success", "data": {"run_id": "run-1", "status": "cancelled"}}))
        code, result = self.invoke("workflow", "finance_payable", "https://example.com/invoice.pdf")
        self.assertNotEqual(code, 0, result)
        self.assertEqual(result["status"], "cancelled")

    def test_document_commands_default_to_native_sync(self):
        cases = {
            "recognize": (4, "doc_recognize_result", 0.5, "recognition"),
            "extract": (4, "extraction_result", 0.8, "extraction"),
            "classify": ("success", "classify_result", 0.5, "split_classification"),
        }

        def respond(method, path, body):
            status, result_key, credits, category = cases[path.rsplit("/", 1)[-1]]
            return 200, {"code": "success", "data": {"status": status, "task_id": "", result_key: [{"text": "value"}]},
                         "usage": {"credits_consumed": credits, "num_pages": 1, "billing_breakdown": {category: credits}}}

        requests = self.serve(respond)
        for command, route, flags in (
            ("parse", "recognize", ()),
            ("extract", "extract", ("--app", "domestic-bills", "--region", "cn", "--api-base-url", self.env["ADP_API_BASE_URL"])),
            ("classify", "classify", ("--app", "classifier-1")),
        ):
            with self.subTest(command=command):
                requests.clear()
                code, output = self.invoke(command, "https://example.test/one.pdf", *flags)
                self.assertEqual(code, 0, output)
                item = output["files"][0]
                status, result_key, credits, category = cases[route]
                self.assertEqual(item["status"], "succeeded")
                self.assertEqual(item["data"][result_key], [{"text": "value"}])
                self.assertNotIn("task_ref", item)
                self.assertEqual(item["usage"], {"credits_consumed": credits, "num_pages": 1, "billing_breakdown": {category: credits}})
                self.assertEqual(len(requests), 1)
                self.assertEqual(requests[0][0], "POST")
                self.assertTrue(request_path(requests[0]).endswith(f"/app/doc/{route}"))
                if command == "extract":
                    self.assertTrue(json.loads(requests[0][3])["model_params"]["disable_collaboration"])

    def test_explicit_async_submits_then_polls_original_task(self):
        def respond(method, path, body):
            if method == "POST":
                return 200, {"code": "success", "data": {"task_id": "extract-1"}}
            return 200, {"code": "success", "data": {"task_id": "extract-1", "status": 4}}

        requests = self.serve(respond)
        code, result = self.invoke("extract", "https://example.test/one.pdf", "--app", "fixture-app", "--async")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["files"][0]["task_ref"], {"kind": "extract", "id": "extract-1"})
        self.assertEqual([req[0] for req in requests], ["POST", "GET"])
        self.assertTrue(request_path(requests[0]).endswith("/extract/create/task"))
        self.assertTrue(request_path(requests[1]).endswith("/extract/query/task/extract-1"))

    def test_sync_workflow_resumes_usage_by_the_same_run_id(self):
        query_http = [200]

        def respond(method, path, body):
            if method == "POST":
                return 200, {"code": "success", "data": {"run_id": "run-1", "status": "succeeded", "outputs": {"value": 1}}}
            if query_http[0] != 200:
                return 503, {"code": "server_error"}
            return 200, {"code": "success", "data": {"run_id": "run-1", "status": "succeeded"},
                         "usage": {"credits_consumed": 2.5, "billing_breakdown": {"extraction": 2.5}}}

        requests = self.serve(respond)
        for http in (200, 503):
            with self.subTest(http=http):
                query_http[0] = http
                requests.clear()
                code, result = self.invoke("workflow", "finance_payable", "https://example.test/one.pdf", "https://example.test/two.pdf")
                self.assertEqual(code, 0, result)
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(result["task_ref"], {"kind": "workflow", "id": "run-1"})
                self.assertEqual(result["data"]["outputs"], {"value": 1})
                self.assertEqual(result["usage_status"], "available" if http == 200 else "unavailable")
                if http == 200:
                    self.assertEqual(result["usage"]["credits_consumed"], 2.5)
                self.assertEqual([req[0] for req in requests], ["POST", "GET"])
                self.assertTrue(request_path(requests[0]).endswith("/app/run"))
                self.assertTrue(request_path(requests[1]).endswith("/app/run/query/task/run-1"))
                self.assertEqual(len(json.loads(requests[0][3])["files"]), 2)

    def test_sync_business_failure_does_not_resubmit(self):
        requests = self.serve(lambda method, path, body: (200, {"code": "success", "data": {"status": 5, "task_id": ""}}))
        code, result = self.invoke("extract", "https://example.test/one.pdf", "--app", "fixture-app")
        self.assertEqual(code, 1, result)
        self.assertEqual(result["files"][0]["error"]["code"], "TASK_FAILED")
        self.assertEqual([record[0] for record in requests], ["POST"])
        self.assertTrue(request_path(requests[0]).endswith("/app/doc/extract"))

    def test_custom_fields_use_sync_direct_fast(self):
        def respond(method, path, payload):
            return 200, {"code": "success", "data": {"extraction_result": [{"name": "Total"}]},
                         "usage": {"num_pages": 1, "credits_consumed": 0}}

        requests = self.serve(respond)
        fields = [{"name": "价税合计", "prompt": '提取标为 "Total" 的金额'}, {"name": "Invoice No."}]
        fields_json = json.dumps(fields, ensure_ascii=False)
        file_url = "https://example.com/invoice.pdf"
        (self.directory / "fields.json").write_text(fields_json, encoding="utf-8")
        for flag, value in (("--fields-file", "fields.json"), ("--fields", fields_json)):
            with self.subTest(flag=flag):
                requests.clear()
                code, output = self.invoke("extract", file_url, flag, value)
                self.assertEqual(code, 0, output)
                self.assertEqual(output["files"][0]["usage"]["credits_consumed"], 0)
                self.assertNotIn("fields_used", output["files"][0])
                self.assertEqual(len(requests), 1)
                self.assertTrue(request_path(requests[0]).endswith("/app/doc/extract/direct-fast"))
                self.assertEqual(json.loads(requests[0][3]), {"file": {"url": file_url}, "fields": fields})

    def test_extract_recommends_fields_and_reuses_document_url(self):
        file_url = "https://example.test/invoice.pdf"
        recommended = [
            {"field_key": "total", "field_name": " Total ", "field_type": "number",
             "field_prompt": "Extract the total including tax", "format": None},
            {"field_name": "total", "field_prompt": "Duplicate field"},
            {"field_name": " "},
            *[{"field_name": f"Field {index}"} for index in range(1, 22)],
        ]
        expected_fields = [
            {"name": "Total", "prompt": "Extract the total including tax"},
            *[{"name": f"Field {index}"} for index in range(1, 20)],
        ]

        def respond(method, path, payload):
            if path.endswith("/files/upload"):
                return 200, {"code": "success", "data": {"download_url": file_url}}
            if path.endswith("/app-manage/field-config/generate"):
                return 200, {"code": "success", "data": {"extract_fields": recommended}}
            if path.endswith("/app/doc/extract/direct-fast"):
                return 200, {
                    "code": "success", "data": {"extraction_result": [{"name": "Total"}]},
                    "usage": {"num_pages": 1, "credits_consumed": 0.8},
                }
            return 404, {"code": "unexpected"}

        requests = self.serve(respond)
        (self.directory / "invoice.pdf").write_bytes(b"%PDF-1.4\n")
        for source, upload_count in ((file_url, 0), ("invoice.pdf", 1)):
            with self.subTest(source=source):
                requests.clear()
                code, result = self.invoke("extract", source)
                self.assertEqual(code, 0, result)
                item = result["files"][0]
                self.assertEqual(item["data"]["extraction_result"], [{"name": "Total"}])
                self.assertEqual(item["fields_used"], expected_fields)
                self.assertEqual(item["usage"]["credits_consumed"], 0.8)
                self.assertEqual([request[0] for request in requests], ["POST"] * (upload_count + 2))
                self.assert_request_source(requests, "cli_v2")
                if upload_count:
                    self.assertTrue(request_path(requests[0]).endswith("/files/upload"))
                recommend, extract = requests[upload_count:]
                self.assertTrue(request_path(recommend).endswith("/app-manage/field-config/generate"))
                self.assertTrue(request_path(extract).endswith("/app/doc/extract/direct-fast"))
                self.assertEqual(json.loads(recommend[3]), {"file_url": file_url})
                self.assertEqual(json.loads(extract[3]), {"file": {"url": file_url}, "fields": expected_fields})

    def test_extract_stops_when_field_recommendation_fails(self):
        envelopes = {
            "business_error": {"code": "server_error", "message": "Recommendation failed"},
            "no_fields": {"code": "success", "data": {"extract_fields": []}},
        }
        requests = self.serve(lambda method, path, payload: (200, envelope))
        for outcome, envelope in envelopes.items():
            with self.subTest(outcome=outcome):
                requests.clear()
                code, result = self.invoke("extract", "https://example.test/invoice.pdf")
                self.assertNotEqual(code, 0, result)
                self.assertEqual(result["files"][0]["status"], "failed")
                self.assertEqual(len(requests), 1)
                self.assertTrue(request_path(requests[0]).endswith("/app-manage/field-config/generate"))

    def test_invalid_inline_fields_fail_before_request(self):
        requests = self.serve(lambda method, path, body: (500, {}))
        valid = '[{"name":"Total"}]'
        for arguments in (("--fields", "[{name:Total}]"), ("--fields", "[]"),
                          ("--fields", valid, "--fields-file", "fields.json"),
                          ("--fields", valid, "--app", "domestic-bills"),
                          ("--fields", valid, "--no-wait")):
            with self.subTest(arguments=arguments):
                code, output = self.invoke("extract", "https://example.com/invoice.pdf", *arguments)
                self.assertEqual(code, 2, output)
                self.assertEqual(output["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(requests, [])


if __name__ == "__main__":
    unittest.main()
