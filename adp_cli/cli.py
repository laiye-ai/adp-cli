import argparse
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile

from . import catalog
from .client import ApiError, Client
from .operations import INVOICE_TYPES, INVOICE_TYPE_NAMES, execute
from .updater import check_update, maybe_check_update, perform_update, version_info


DOCUMENT_COMMANDS = {"parse", "extract", "classify"}
BUSINESS_COMMANDS = DOCUMENT_COMMANDS | {"verify-invoice", "workflow", "task", "query", "feedback"}
TASK_TYPES = ("parse", "extract", "classify", "workflow")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ApiError("INVALID_ARGUMENT", message, fix=f"See {self.prog} --help.")


def positive(value):
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("enter a positive integer") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("enter a positive integer")
    return number


def guide_tree(directory, indent=""):
    entries = sorted(directory.iterdir(), key=lambda entry: (entry.is_dir(), entry.name.casefold()))
    for index, entry in enumerate(entries):
        last = index == len(entries) - 1
        branch = "└── " if last else "├── "
        is_directory = entry.is_dir()
        suffix = "/" if is_directory else ""
        yield f"{indent}{branch}{entry.name}{suffix}"
        if is_directory and not entry.is_symlink():
            continuation = "    " if last else "│   "
            yield from guide_tree(entry, indent + continuation)


def common_flags(parser):
    options = {
        "--json": dict(action="store_true", help="Write one JSON response to stdout."),
        "--region": dict(choices=("cn", "global"), help="Select the public cloud region."),
        "--api-base-url": dict(help="Set the ADP service base URL."),
        "--tenant": dict(help="Set the document service tenant."),
        "--lang": dict(choices=("zh", "en"), help="Select the response language."),
        "--quiet": dict(action="store_true", help=argparse.SUPPRESS),
    }
    for name, kwargs in options.items():
        parser.add_argument(name, default=argparse.SUPPRESS, **kwargs)


def output_flags(parser):
    parser.add_argument("--export", metavar="FILE", help="Save the JSON response to this file.")


def wait_flags(parser):
    parser.add_argument("--async", dest="async_mode", action="store_true",
                        help="Submit an asynchronous task and wait for its result. The default is synchronous.")
    parser.add_argument("--no-wait", action="store_true", help="Submit asynchronously and return task references.")
    parser.add_argument("--wait-timeout", type=positive, default=catalog.DEFAULT_WAIT_SECONDS, metavar="SECONDS",
                        help="Maximum polling time for an asynchronous task (default 60 seconds).")
    parser.add_argument("--timeout", type=positive, metavar="SECONDS",
                        help="Synchronous request timeout (default 300 seconds). Also accepted by legacy async commands.")
    parser.add_argument("--retry", type=int, default=0, help=argparse.SUPPRESS)


def document_input(parser):
    parser.add_argument("inputs", nargs="*", metavar="INPUT", help="Local path, directory, or HTTP(S) URL.")
    parser.add_argument("--input-list", metavar="FILE", help="Read one input per line from a UTF-8 file.")
    parser.add_argument("--base64", dest="legacy_base64", help=argparse.SUPPRESS)
    parser.add_argument("--legacy-url-input", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--file-name", help=argparse.SUPPRESS)
    parser.add_argument("--concurrency", type=positive, default=catalog.BATCH_CONCURRENCY, metavar="N",
                        help="Maximum concurrent requests within this batch (default 3).")
    wait_flags(parser)
    output_flags(parser)


def create_parser(region):
    common = Parser(add_help=False)
    common_flags(common)
    parser = Parser(prog="adp", parents=[common], allow_abbrev=False,
                    description="Laiye ADP document processing. Run adp skills to locate the bundled guide.")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add(name, description, visible=True):
        options = {"help": description} if visible else {}
        return commands.add_parser(name, description=description, parents=[common], allow_abbrev=False, **options)

    parse = add("parse", "Parse full document content.")
    document_input(parse)
    parse.add_argument("--mode", choices=catalog.RECOGNIZE_MODES, help="Select the parsing mode.")
    parse.add_argument("--pages", help="Select pages, for example 1,3-5.")
    parse.add_argument("--app-id", dest="app", help=argparse.SUPPRESS)

    extract = add("extract", "Extract fields automatically, or choose a preset, application ID, or field definitions.")
    document_input(extract)
    selectors = extract.add_mutually_exclusive_group()
    selectors.add_argument("--app", help="Preset key or extraction application ID.")
    selectors.add_argument("--app-id", dest="app", help=argparse.SUPPRESS)
    selectors.add_argument("--fields", metavar="JSON", help="Inline JSON array of fields with name and optional prompt.")
    selectors.add_argument("--fields-file", metavar="FILE", help="File containing a JSON array of fields.")
    extract.add_argument("--parse-task-id", help="Reuse a successful parse task with an eligible application.")
    extract.add_argument("--verify-invoice", action="store_true", default=None,
                         help="Verify domestic invoices while extracting." if region == "cn" else argparse.SUPPRESS)

    classify = add("classify", "Classify documents and return their original page ranges.")
    document_input(classify)
    classify.add_argument("--app", required=True, help="Existing classification application ID.")

    if region != "global":
        verify = add("verify-invoice", "Verify a domestic invoice in the China region.", visible=region == "cn")
        verify.description = (
            "仅用于中国区的中国大陆发票独立验真；海外发票和收据不适用。无需上传文件，与抽取票面字段不同。\n"
            "已有票面要素时使用；缺少关键字段先抽取或询问，不要猜测。\n"
            "JSON 中 fpNumber、fpDate 始终必填，使用非空字符串并保留号码前导零。\n"
            "type_key 默认 vat_electronic_invoice_new，仅确认全电普通发票时可省略。\n"
            "fpDate 按票面开票/填制/乘车日期填写，例如 2026-06-01；金额按所选票种提供票面值，\n"
            "不要混用价税合计 fpAmount 与不含税金额 fpNoTaxAmount。普通/电子普通/卷票的 fpCRC\n"
            "可传完整校验码，服务使用末6位；可选 instance_id 用于关联调用方记录。"
        )
        verify.formatter_class = argparse.RawDescriptionHelpFormatter
        verify.epilog = (
            "11种票据及额外必填字段（均为非空字符串）：\n"
            + "\n".join(f"  {key}（{INVOICE_TYPE_NAMES[key]}）: {', '.join(fields)}" for key, fields in INVOICE_TYPES.items())
            + "\n\n结果以 verification_status 和原始 data.result.fpVerification 判断：\n"
            "  consistent（一致）、inconsistent（不一致）、not_found（不存在）均返回 status=succeeded、退出码0，\n"
            "  表示已取得可判定结论，不等于一致；不一致或不存在不能直接认定伪造。\n"
            "  即使 consistent，也应查看 data.result.fpIsVoided 的作废或冲红状态。\n"
            "  unverifiable（未能查验）、unsupported（不支持）、unknown（未知或空结论）返回 status=failed、非零退出码，\n"
            "  保留原始 data，不自动重新提交。\n"
            "usage 仅透传接口已有积分记录，credits_consumed 与 billing_breakdown 为已记录金额，\n"
            "最终扣费以账单为准。真实记录0会保留；无金额时 usage_status=unavailable，不补0或估算。"
        )
        verify.add_argument("--input", required=True, metavar="FILE", help="UTF-8 JSON object for one invoice; use '-' to read stdin.")
        output_flags(verify)

    workflow = add("workflow", "Run an official workflow template with one group of files.")
    workflow.add_argument("template", choices=tuple(catalog.WORKFLOW_TEMPLATE_IDS), help="Official workflow template key.")
    workflow.add_argument("inputs", nargs="*", metavar="INPUT", help="Files or URLs for one workflow run.")
    workflow.add_argument("--input-list", metavar="FILE", help="Read one material per line.")
    wait_flags(workflow)
    output_flags(workflow)

    for name, description in (
        ("task", "Query existing tasks or cancel unclaimed pending document tasks."),
        ("query", "Query existing tasks (compatibility command; prefer adp task)."),
    ):
        task = add(name, description)
        task.add_argument("task_type", nargs="?", choices=TASK_TYPES, help="Original task type.")
        task.add_argument("task_ids", nargs="*", metavar="ID", help="Original task IDs.")
        task.add_argument("--file", metavar="FILE", help="JSON task manifest saved by --export.")
        task.add_argument("--watch", action="store_true", help="Wait for pending tasks when querying.")
        task.add_argument("--wait-timeout", type=positive, default=catalog.DEFAULT_WAIT_SECONDS,
                          metavar="SECONDS", help="Polling time limit.")
        task.add_argument("--timeout", type=positive, help=argparse.SUPPRESS)
        task.add_argument("--concurrency", type=positive, default=catalog.BATCH_CONCURRENCY,
                          metavar="N", help="Maximum concurrent task requests.")
        if name == "task":
            task.add_argument("--action", choices=("query", "cancel"), default="query",
                              help="Query by default; cancel only unclaimed pending document tasks.")
            task.add_argument("--task-ref", metavar="JSON", help="Original task_ref object with kind and id.")
            task.add_argument("--run-id", metavar="ID", help="Existing workflow run ID (query only).")
            task.add_argument("--task-id", metavar="ID", help="Document task ID; also provide --task-type.")
            task.add_argument("--task-type", dest="task_kind", choices=TASK_TYPES[:3],
                              help="Type for --task-id: parse, extract, or classify.")
        output_flags(task)

    feedback = add("feedback", "Submit a usage issue or a suggestion.")
    feedback.add_argument("--type", required=True, choices=("issue", "suggestion"), help="Feedback category.")
    feedback.add_argument("--content-file", required=True, metavar="FILE", help="UTF-8 text summarizing the feedback.")
    feedback.add_argument("--attachment", action="append", default=[], metavar="FILE", help="Attach an approved local file.")
    feedback.add_argument("--no-follow-up", action="store_true", help="Decline follow-up contact.")

    config = add("config", "Manage the saved ADP connection.")
    config_commands = config.add_subparsers(dest="config_command", metavar="ACTION", required=True)
    cfg_set = config_commands.add_parser("set", parents=[common], help="Save connection settings.")
    cfg_set.add_argument("--api-key-stdin", action="store_true", help="Read the API key from stdin.")
    cfg_set.add_argument("--api-key", help=argparse.SUPPRESS)
    cfg_set.add_argument("--utm-source", metavar="SOURCE", help="Save the source label for ADP OpenAPI requests.")
    config_commands.add_parser("get", parents=[common], help="Show masked connection settings.")
    cfg_clear = config_commands.add_parser("clear", parents=[common], help="Clear saved connection settings.")
    cfg_clear.add_argument("-y", "--force", action="store_true", help=argparse.SUPPRESS)

    add("doctor", "Check service connectivity and authentication.")
    add("credit", "Look up the credit balance.")
    commands.add_parser("skills", help="Show the bundled guide's directory and contents.",
                        description="Print the absolute guide directory on the first line, followed by its contents.",
                        allow_abbrev=False)
    add("version", "Show the CLI version.")
    update = add("update", "Check for an update or install it explicitly.")
    mode = update.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Check the current release channel.")
    mode.add_argument("--version", dest="target_version", help="Install the specified npm version.")

    webhook = add("webhook", "Manage Webhook subscriptions and delivery logs.")
    hooks = webhook.add_subparsers(dest="webhook_command", metavar="ACTION", required=True)
    for action in ("create", "get-config", "update", "delete", "log"):
        hook = hooks.add_parser(action, parents=[common])
        if action in {"update", "delete", "log"}:
            hook.add_argument("--webhook-id", required=action != "log")
        if action in {"create", "update"}:
            hook.add_argument("--webhook-url", required=True)
            hook.add_argument("--event-types", required=True, help="Comma-separated event names.")
        if action in {"create", "get-config", "update"}:
            hook.add_argument("--app-id")
        if action == "log":
            hook.add_argument("--start-time")
            hook.add_argument("--end-time")

    return parser


def normalize_legacy(argv):
    # Legacy subcommands are recognized only immediately after parse or extract.
    index = 0
    while index < len(argv) and argv[index].startswith("--"):
        flag = argv[index]
        index += 2 if flag in {"--region", "--api-base-url", "--tenant", "--lang"} else 1
    if len(argv) - index < 2 or argv[index] not in {"parse", "extract"}:
        return argv
    command, action = argv[index:index + 2]
    if action not in {"local", "url", "base64", "query"}:
        return argv
    before = argv[:index]
    tail = argv[index + 2:]
    if action == "query":
        return [*before, "query", command, *tail]
    if action == "base64":
        return [*before, command, "--base64", *tail]
    if action == "url":
        return [*before, command, "--legacy-url-input", *tail]
    return [*before, command, *tail]


def make_client(args):
    return Client(
        base_url=getattr(args, "api_base_url", None),
        region=getattr(args, "region", None),
        tenant=getattr(args, "tenant", None),
        lang=getattr(args, "lang", None),
        utm_source=getattr(args, "utm_source", None),
    )


def read_config_key(args):
    key = args.api_key
    if args.api_key_stdin:
        if key:
            raise ApiError("INVALID_ARGUMENT", "Choose one API key input method.")
        key = sys.stdin.readline().strip()
        if not key:
            raise ApiError("INVALID_ARGUMENT", "stdin did not contain an API key.")
    if not key and args.utm_source is None and not any(
        getattr(args, name, None) for name in ("api_base_url", "region", "tenant")
    ):
        key = os.environ.get("ADP_API_KEY")
        if not key:
            if not sys.stdin.isatty():
                raise ApiError("INVALID_ARGUMENT", "Provide an API key using --api-key-stdin or ADP_API_KEY.")
            key = getpass.getpass("ADP API Key: ").strip()
            if not key:
                raise ApiError("INVALID_ARGUMENT", "An API key is required.")
    return key


def export_json(target, rendered):
    path = Path(target)
    if path.is_dir():
        path = path / "adp-results.json"
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False, newline="\n"
        ) as stream:
            temporary = Path(stream.name)
            stream.write(rendered + "\n")
        temporary.replace(path)
    except OSError as exc:
        raise ApiError("EXPORT_FAILED", f"Could not export to {path}.") from exc
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def command_result(args, client):
    command = args.command
    if client.region == "global" and getattr(args, "verify_invoice", False):
        raise ApiError("UNSUPPORTED_REGION", "Invoice verification is available in the China region.")
    if command == "version":
        return version_info()
    if command == "update":
        return check_update() if args.check else perform_update(args.target_version)
    if command == "doctor":
        return client.doctor()
    if command == "config":
        if args.config_command == "get":
            return client.config_summary()
        if args.config_command == "clear":
            return client.clear_profile()
        return client.save_profile(
            api_key=read_config_key(args),
            base_url=getattr(args, "api_base_url", None),
            region=getattr(args, "region", None),
            tenant=getattr(args, "tenant", None),
            utm_source=args.utm_source,
        )

    if getattr(args, "timeout", None) is not None:
        args.wait_timeout = args.timeout
    return execute(args, client)


def error_exit(code, http_status=None):
    if code in {"INVALID_ARGUMENT", "INVALID_CONFIG", "INVALID_INPUT", "INVALID_LOCAL_FILE",
                "UNSUPPORTED_REGION", "REGION_UNSUPPORTED", "TASK_CANCELLATION_UNSUPPORTED"} or http_status == 422:
        return 2
    if code in {
        "API_KEY_REQUIRED", "MISSING_API_KEY", "API_KEY_INVALID", "INVALID_API_KEY",
        "AUTHENTICATION_FAILED", "ACCESS_DENIED", "INSUFFICIENT_CREDITS", "WRONG_REGION",
        "CLI_CREDENTIAL_TARGET_MISMATCH", "CLI_CREDENTIALS_UNAVAILABLE",
    } or http_status in {401, 403}:
        return 4
    if code in {"FILE_NOT_FOUND", "RESOURCE_NOT_FOUND", "TASK_NOT_AVAILABLE"} or http_status == 404:
        return 3
    if code in {"CONFLICT", "TASK_NOT_CANCELLABLE"} or http_status == 409:
        return 5
    return 1


def result_exit(result, *, allow_cancelled=False):
    items = result.get("files") or [result]
    if result.get("status") == "partial_success":
        if allow_cancelled and all(
            item.get("status") in {"succeeded", "cancelled"}
            and not item.get("error") and not item.get("query_error") for item in items
        ):
            return 0
        return 6
    failures = []
    for item in items:
        if item.get("wait_status") == "query_failed":
            failures.append(item.get("query_error") or {})
        elif item.get("status") == "failed" or (
            not allow_cancelled and item.get("status") in {"canceled", "cancelled"}
        ):
            failures.append(item.get("error") or {})
    if not failures:
        return 0
    if len(failures) != len(items):
        return 6
    codes = {error_exit(error.get("code"), error.get("http_status")) for error in failures}
    return codes.pop() if len(codes) == 1 else 1


def dump(value):
    return json.dumps(value, indent=2, ensure_ascii=False)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if argv == ["_update-worker"]:
        from .updater import run_background_check
        return run_background_check()
    as_json = "--json" in argv
    try:
        preflight = Parser(add_help=False, allow_abbrev=False)
        common_flags(preflight)
        connection, remaining = preflight.parse_known_args(argv)
        skill_command = remaining[:1] == ["skills"]
        as_json = as_json and not skill_command
        client = None if skill_command else make_client(connection)
        region = client.region if client is not None else None
        if region == "global" and remaining[:1] == ["verify-invoice"]:
            raise ApiError("UNSUPPORTED_REGION", "Invoice verification is available in the China region.")
        parser = create_parser(region)
        if not argv:
            parser.print_help()
            return 0
        args = parser.parse_args(normalize_legacy(argv))
        if not args.command:
            parser.print_help()
            return 0
        if args.command == "skills":
            if vars(connection):
                parser.error("Run adp skills without options.")
            guide_dir = Path(__file__).resolve().parents[1] / "skills" / "adp-cli"
            if not (guide_dir / "README.md").is_file():
                raise ApiError("FILE_NOT_FOUND", "The bundled ADP guide is missing. Reinstall the CLI package.")
            lang = os.environ.get("ADP_LANG") or os.environ.get("ADP_ACCEPT_LANGUAGE") or "zh"
            note = ("Start with README.md, then read the relevant documents in references/."
                    if lang.lower().startswith("en") else "先打开 README.md，再按任务读取 references/ 中的参考文档。")
            print(guide_dir, "", f"{guide_dir.name}/", *guide_tree(guide_dir), "", note, sep="\n")
            return 0
        result = command_result(args, client)
        rendered = dump(result)
        if getattr(args, "export", None):
            try:
                export_json(args.export, rendered)
            except ApiError as error:
                # Preserve task references in stdout when a requested export fails.
                result["export_error"] = error.as_dict()
                print(dump(result))
                return 1
        if args.command == "version" and not as_json:
            print(f"adp {result['version']}")
        else:
            print(rendered)
        if args.command in BUSINESS_COMMANDS and not as_json and not getattr(args, "quiet", False):
            if latest := maybe_check_update():
                print(f"ADP CLI {latest} is available. Run adp update to install it.", file=sys.stderr)
        return result_exit(result, allow_cancelled=args.command in {"task", "query"})
    except ApiError as error:
        detail = error.as_dict()
        detail.setdefault("type", error.code)
        if as_json:
            print(dump({"status": "failed", "error": detail}))
        else:
            print(detail["message"], file=sys.stderr)
            if detail.get("fix"):
                print(detail["fix"], file=sys.stderr)
            if detail.get("action_url"):
                print(detail["action_url"], file=sys.stderr)
        return error_exit(detail.get("code"), detail.get("http_status"))
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        if as_json:
            print(dump({"status": "failed", "error": {"code": "LOCAL_IO_ERROR", "message": str(error)}}))
        else:
            print(str(error), file=sys.stderr)
        return 1
