import argparse
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile

from . import apps, business_commands, discovery, document_commands
from .client import ApiError, Client, REGIONS
from .operations import INVOICE_TYPES, INVOICE_TYPE_NAMES, execute
from .updater import check_update, maybe_check_update, perform_update, version_info
from .help_formatting import organize_help
from .boolean_flags import normalize_boolean_values


DOCUMENT_COMMANDS = {"parse", "extract", "classify"}
BUSINESS_COMMANDS = DOCUMENT_COMMANDS | {"verify-invoice", "feedback", "apps"}


class HelpFormatter(argparse.RawDescriptionHelpFormatter):
    def _format_action_invocation(self, action):
        if getattr(action, "boolean_false_alias", None):
            return action.option_strings[0] + "[=BOOL]"
        return super()._format_action_invocation(action)

    def add_usage(self, usage, actions, groups, prefix=None):
        if prefix is None:
            prefix = "Usage: " if getattr(self, "help_language", "en") == "en" else "用法: "
        return super().add_usage(usage, actions, groups, prefix)

    def _get_help_string(self, action):
        help_text = super()._get_help_string(action)
        if action.required and action.option_strings:
            help_text += " (required)" if getattr(self, "help_language", "en") == "en" else "（必填）"
        return help_text

    def _format_action(self, action):
        groups = getattr(action, "command_groups", None)
        if groups is None:
            return super()._format_action(action)
        rows = []
        for title, names in groups:
            visible = [item for item in action._choices_actions if item.dest in names]
            if visible:
                rows.append(" " * self._current_indent + title + "\n")
                self._indent()
                rows.extend(super(HelpFormatter, self)._format_action(item) for item in visible)
                self._dedent()
        return "".join(rows)


class Parser(argparse.ArgumentParser):
    def _get_formatter(self):
        formatter = super()._get_formatter()
        formatter.help_language = getattr(self, "help_language", "en")
        return formatter

    def parse_args(self, args=None, namespace=None):
        args = normalize_boolean_values(self, list(sys.argv[1:] if args is None else args))
        if self.prog == "adp":
            args = business_commands.normalize(self, args)
        return super().parse_args(args, namespace)

    def error(self, message):
        required_prefix = "the following arguments are required: "
        if getattr(self, "help_language", "en") == "zh" and message.startswith(required_prefix):
            message = "缺少必填参数：" + message[len(required_prefix):]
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


def _label(lang, zh, en):
    return en if lang.lower().startswith("en") else zh


def common_flags(parser, lang="zh"):
    options = {
        "--json": dict(action="store_true", help=_label(lang, "将一个 JSON 回执写入标准输出。", "Write one JSON response to stdout.")),
        "--quiet": dict(action="store_true", help=argparse.SUPPRESS),
    }
    for name, kwargs in options.items():
        parser.add_argument(name, default=argparse.SUPPRESS, **kwargs)


def output_flags(parser, lang="zh"):
    parser.add_argument("--export", metavar="FILE", help=_label(lang, "将 JSON 回执保存到指定文件。", "Save the JSON response to this file."))


def wait_flags(parser, lang="zh", *, per_document=True):
    parser.add_argument("--async", dest="async_mode", action="store_true",
                        help=_label(lang, "每份文件提交异步任务并等待结束或轮询超时，再处理下一份。省略时调用同步接口。", "Each worker submits a file and waits until it finishes or polling times out before processing the next. The default is synchronous."))
    parser.add_argument("--no-wait", action="store_true", help=_label(lang, "异步提交后返回 task_ref，不轮询；只限制提交并发，不限制后台未结束的任务数。用对应业务的 query 查询。",
                        "Submit asynchronously and return task_ref without polling. Concurrency limits submissions, not outstanding backend tasks. Resume with query under the same command."))
    parser.add_argument("--wait-timeout", type=positive, default=None, metavar="SECONDS", help=argparse.SUPPRESS)
    timeout = parser.add_argument("--timeout", type=positive, metavar="SECONDS",
                        help=_label(lang, "同步请求时限，默认 300 秒；--async 时为每份文件成功提交后的轮询时限，默认 900 秒。--no-wait 不等待结果。",
                                    "Synchronous request timeout (default 300 seconds). With --async, the polling budget per submitted file (default 900 seconds). --no-wait does not wait for results."))
    timeout.minimum = 1
    parser.add_argument("--retry", type=int, default=0, help=argparse.SUPPRESS)
    if not per_document:
        parser._option_string_actions["--async"].help = _label(
            lang, "将本次全部材料提交为一个异步工作流任务，并等待结果。省略时调用同步接口。",
            "Submit all materials as one asynchronous workflow run and wait for its result. The default is synchronous.")
        parser._option_string_actions["--no-wait"].help = _label(
            lang, "提交本次工作流后返回原 task_ref，不轮询。用 workflow query 查询。",
            "Submit this workflow run and return its original task_ref without polling. Resume with workflow query.")
        timeout.help = _label(
            lang, "同步请求时限，默认 300 秒；--async 时为本次工作流成功提交后的轮询时限，默认 900 秒。--no-wait 不等待结果。",
            "Synchronous request timeout (default 300 seconds). With --async, the polling budget for this workflow run (default 900 seconds). --no-wait does not wait for results.")


def document_input(parser, lang="zh"):
    parser.add_argument("inputs", nargs="*", metavar="INPUT", help=_label(lang, "本地文件、目录或 HTTP(S) 下载地址。每份输入独立处理。",
                                                                           "Local files, directories or HTTP(S) URLs. Each file is processed separately."))
    parser.add_argument("--input-list", metavar="FILE", help=_label(lang, "从 UTF-8 文件逐行读取输入，也可用 - 读取标准输入。",
                                                                     "Read one input per line from a UTF-8 file or use - for stdin."))
    parser.add_argument("--base64", dest="legacy_base64", help=argparse.SUPPRESS)
    parser.add_argument("--legacy-url-input", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--file-name", help=argparse.SUPPRESS)
    wait_flags(parser, lang)
    output_flags(parser, lang)


def create_parser(region, lang="zh"):
    def tr(zh, en):
        return en if lang.lower().startswith("en") else zh

    common = Parser(add_help=False)
    common_flags(common, lang)
    parser = Parser(prog="adp", parents=[common], allow_abbrev=False,
                    description=tr("来也 ADP 文档处理。使用 adp skills show 阅读业务指南。", "Laiye ADP document processing. Run adp skills show to read the business guide."),
                    formatter_class=HelpFormatter)
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    summaries = {
        "parse": tr("读取全文或指定页的正文、表格和版面结构。", "Read full text, tables and layout from all or selected pages."),
        "extract": tr("提取字段值，可使用已有抽取应用或临时指定字段。", "Extract field values with an existing app or one-off fields."),
        "classify": tr("按分类应用识别文档类型，返回各份材料的原始页码和未分类页。", "Identify document types with a classification app and return each material's original pages and unclassified pages."),
        "apps": tr("查找和查看应用，创建抽取或分类应用，维护抽取配置。", "Find apps, inspect settings, create extraction or classification apps, and edit extraction settings."),
    }

    def add(name, description, visible=True):
        summary = summaries.get(name, description)
        options = {"help": summary} if visible else {}
        child = commands.add_parser(name, description=description, parents=[common], allow_abbrev=False,
                                    formatter_class=HelpFormatter, **options)
        child.summary = summary
        return child

    document_commands.register(add, document_input, region, lang)
    apps.register(add, common, lang)

    if region != "global":
        verify = add("verify-invoice", tr("使用票面要素查验中国大陆发票。", "Verify a domestic invoice in the China region."), visible=region == "cn")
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
        if lang.lower().startswith("en"):
            verify.description = ("Verify a mainland Chinese invoice using its printed details. Supply fpNumber and fpDate "
                                  "as strings. type_key defaults to vat_electronic_invoice_new. Preserve leading zeros. "
                                  "fpAmount includes tax; fpNoTaxAmount excludes tax. For fpCRC the service uses the last six digits.")
            verify.epilog = ("Required additional fields by type:\n"
                             + "\n".join(f"  {key}: {', '.join(fields)}" for key, fields in INVOICE_TYPES.items())
                             + "\nconsistent, inconsistent and not_found are determinate results (exit 0). "
                             "Read data.result.fpIsVoided for voided invoices. unverifiable, unsupported and unknown exit nonzero. "
                             "usage_status=unavailable means the service did not provide a recorded amount.")
        verify.epilog = "adp verify-invoice --input invoice-details.json --json\n\n" + verify.epilog
        verify.add_argument("--input", required=True, metavar="FILE", help=tr("单张发票的 UTF-8 JSON 对象；用 - 从标准输入读取。", "UTF-8 JSON object for one invoice; use '-' to read stdin."))
        output_flags(verify, lang)

    feedback = add("feedback", tr("提交使用问题或建议。", "Submit a usage issue or a suggestion."))
    feedback.add_argument("--type", required=True, choices=("issue", "suggestion"), help=tr("反馈类型，issue 表示问题，suggestion 表示建议。", "Feedback category."))
    feedback.add_argument("--content-file", required=True, metavar="FILE", help=tr("反馈正文 UTF-8 文件，1–1000 字符。", "UTF-8 feedback text, 1–1000 characters."))
    feedback.add_argument("--attachment", action="append", default=[], metavar="FILE", help=tr("添加本地附件，可重复传入。", "Attach an approved local file."))
    feedback.add_argument("--no-follow-up", action="store_true", help=tr("不接受后续联系。", "Decline follow-up contact."))

    config = add("config", tr("查看生效配置、保存连接设置或检查连接。省略子命令时显示配置。", "View effective settings, save the connection or check connectivity. Omit the subcommand to show settings."))
    config.default_operation = "get"
    config_commands = config.add_subparsers(dest="config_command", metavar="ACTION")
    cfg_set = config_commands.add_parser("set", parents=[common], help=tr("保存连接设置。", "Save connection settings."))
    cfg_set.description = tr("保存本机默认连接和语言，后续命令自动使用。未传入的设置保持不变。",
                             "Save the default connection and language for subsequent commands. Omitted settings remain unchanged.")
    cfg_set.add_argument("--region", choices=("cn", "global"), help=tr("保存公共云区域；自定义服务地址也可指定所属区域。", "Save the cloud region, including the region of a custom service URL."))
    cfg_set.add_argument("--api-base-url", help=tr("保存 ADP 服务基础地址。", "Save the ADP service base URL."))
    cfg_set.add_argument("--tenant", help=tr("保存文档服务租户。", "Save the document service tenant."))
    cfg_set.add_argument("--lang", choices=("zh", "en"), help=tr("保存后续命令的帮助和请求语言。", "Save the help and request language for subsequent commands."))
    cfg_set.add_argument("--api-key-stdin", action="store_true", help=tr("从标准输入读取 API Key。", "Read the API key from stdin."))
    cfg_set.add_argument("--api-key", help=argparse.SUPPRESS)
    cfg_set.add_argument("--utm-source", metavar="SOURCE", help=tr("保存 OpenAPI 请求的来源标识。", "Save the source label for ADP OpenAPI requests."))
    cfg_set.epilog = "adp config set --region cn --lang zh\nadp config set --api-key-stdin"
    config_commands.add_parser("get", parents=[common], help=tr("显示已脱敏的生效配置，不联网。", "Show masked effective settings without connecting."))
    config_commands.add_parser("check", parents=[common], help=tr("联网检查服务连接与账号授权。", "Check service connectivity and authentication online."))
    cfg_clear = config_commands.add_parser("clear", parents=[common], help=tr("清除本机保存的连接设置。", "Clear saved connection settings."))
    cfg_clear.add_argument("-y", "--force", action="store_true", help=argparse.SUPPRESS)

    add("credit", tr("查询当前账号在所连区域的积分余额。", "Read the credit balance for this account and region."))
    skills = commands.add_parser("skills", help=tr("查看内置指南位置，或用 skills show 阅读业务主题。", "Find the bundled guide or read a topic with skills show."),
                        description=tr("首行显示内置指南的绝对路径，随后列出文件清单。", "Print the absolute guide directory on the first line, followed by its contents."),
                        allow_abbrev=False)
    topics = skills.add_subparsers(dest="skills_action", metavar="ACTION")
    show = topics.add_parser("show", help=tr("阅读内置指南或单一业务主题。", "Read the guide or a single topic."))
    show.add_argument("topic", nargs="?", choices=tuple(discovery.TOPICS), help=tr("指南主题。", "Guide topic."))
    inspect = add("schema", tr("输出本版本、当前区域可用命令和参数的 JSON。", "Describe this version’s available commands and options as JSON."))
    inspect.add_argument("path", nargs="*", metavar="COMMAND", help=tr("只查看指定命令或子命令，如 apps create。", "Inspect one command or subcommand, e.g. apps create."))
    inspect.epilog = "adp schema apps create"
    add("version", tr("查看 CLI 版本。", "Show the CLI version."))
    update = add("update", tr("查询可用更新或执行升级。", "Check for an update or install it explicitly."))
    mode = update.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help=tr("仅检查当前发布渠道。", "Check the current release channel."))
    mode.add_argument("--version", dest="target_version", help=tr("安装指定的 npm 版本。", "Install the specified npm version."))

    webhook = add("webhook", tr("管理 Webhook 订阅和投递日志。", "Manage Webhook subscriptions and delivery logs."))
    hooks = webhook.add_subparsers(dest="webhook_command", metavar="ACTION", required=True)
    for action, summary, example in (
        ("events", tr("查看可订阅的事件名称和用途。", "List supported event names and descriptions."), "adp webhook events --json"),
        ("list", tr("列出订阅，可按应用筛选。", "List subscriptions, optionally filtered by app."), "adp webhook list --app-id APP_ID"),
        ("get-config", tr("列出订阅，兼容旧命令。", "List subscriptions (compatibility name)."), "adp webhook get-config"),
        ("create", tr("创建指定事件的回调订阅。", "Create a subscription for the given events."), "adp webhook create --webhook-url https://example.org/events --event-types doc_parse_completed"),
        ("update", tr("修改已有订阅的地址和事件。", "Update a subscription URL and events."), "adp webhook update --webhook-id ID --webhook-url https://example.org/events --event-types doc_extract_completed"),
        ("delete", tr("删除指定 ID 的订阅。", "Delete one subscription by ID."), "adp webhook delete --webhook-id ID"),
        ("log", tr("分页查询回调投递记录。", "Read paginated delivery logs."), 'adp webhook log --webhook-id ID --start-time "2026-01-01 00:00:00"'),
    ):
        hook = hooks.add_parser(action, parents=[common], help=summary, description=summary, epilog=example)
        if action in {"update", "delete", "log"}:
            hook.add_argument("--webhook-id", required=action != "log", help=tr("订阅 ID，来自 webhook list。", "Subscription ID returned by webhook list."))
        if action in {"create", "update"}:
            hook.add_argument("--webhook-url", required=True, help=tr("接收事件的 HTTP(S) 地址。", "HTTP(S) endpoint for delivery."))
            hook.add_argument("--event-types", required=True, help=tr("逗号分隔的事件名，如 doc_parse_completed。", "Comma-separated event names, e.g. doc_parse_completed."))
        if action in {"create", "get-config", "update", "list"}:
            if action in {"list", "get-config"}:
                scope = tr("单个应用 ID，用于筛选结果。", "Single app ID to filter results.")
            elif action == "update":
                scope = tr("以逗号分隔的应用 ID；省略时保留原有应用范围。", "Comma-separated app IDs; omit to retain the existing app scope.")
            else:
                scope = tr("以逗号分隔的应用 ID，省略时涵盖账号下所有应用。", "Comma-separated app IDs; omit to cover all account apps.")
            hook.add_argument("--app-id", help=scope)
        if action == "log":
            hook.add_argument("--start-time", help=tr("起始时间 YYYY-MM-DD HH:mm:ss。", "Start time: YYYY-MM-DD HH:mm:ss."))
            hook.add_argument("--end-time", help=tr("结束时间 YYYY-MM-DD HH:mm:ss。", "End time: YYYY-MM-DD HH:mm:ss."))
            hook.add_argument("--page", type=positive, help=tr("页码，从 1 开始。", "One-based page number (default 1)."))
            hook.add_argument("--page-size", type=positive, help=tr("每页记录数 1–100，默认 20。", "Page size 1–100 (default 20)."))

    feedback.epilog = "adp feedback --type issue --content-file issue.txt --no-follow-up"
    for name in DOCUMENT_COMMANDS:
        business_commands.attach(commands.choices[name], name, common, positive, lang)

    help_command = add("help", tr("查看某个命令的帮助，如 help parse query。", "Show command help, e.g. help parse query."))
    help_command.add_argument("path", nargs="*", metavar="COMMAND",
                              help=tr("要查看的命令路径。", "Command path to inspect."))
    parser.add_argument("--version", action="version", version="adp " + version_info()["version"],
                        help=tr("显示 CLI 版本。", "Show the CLI version."))

    order = ["parse", "extract", "classify", "verify-invoice", "apps", "webhook",
             "config", "credit", "skills", "schema", "help", "version", "update", "feedback"]
    commands._choices_actions.sort(key=lambda item: order.index(item.dest))
    commands.command_groups = [
        (tr("文档处理", "Document processing"), order[:4]),
        (tr("应用与集成", "Applications and integration"), order[4:6]),
        (tr("账号与连接", "Account and connection"), order[6:8]),
        (tr("指南与 CLI 管理", "Guides and CLI management"), order[8:]),
    ]
    organize_help(parser, lang, HelpFormatter)
    return parser


def _command_parser(parser, path):
    for name in path:
        actions = next((action for action in parser._actions if isinstance(action, argparse._SubParsersAction)), None)
        if actions is None or name not in actions.choices:
            raise ApiError("INVALID_ARGUMENT", f"{parser.prog}: {name!r}", fix=f"{parser.prog} --help")
        parser = actions.choices[name]
    return parser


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
        getattr(args, name, None) for name in ("api_base_url", "region", "tenant", "lang")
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
    if getattr(client, "region", None) == "global" and getattr(args, "verify_invoice", False):
        raise ApiError("UNSUPPORTED_REGION", "Invoice verification is available in the China region.")
    if command == "version":
        return version_info()
    if command == "update":
        return check_update() if args.check else perform_update(args.target_version)
    if command == "config":
        if args.config_command in (None, "get"):
            return client.config_summary()
        if args.config_command == "check":
            return client.check_connection()
        if args.config_command == "clear":
            return client.clear_profile()
        return client.save_profile(
            api_key=read_config_key(args),
            base_url=getattr(args, "api_base_url", None),
            region=getattr(args, "region", None),
            tenant=getattr(args, "tenant", None),
            utm_source=args.utm_source,
            lang=getattr(args, "lang", None),
        )

    if command == "apps":
        return apps.execute(args, client)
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


def offline_region():
    """Mirror connection precedence without validating credentials or using HTTP."""
    region = os.environ.get("ADP_REGION")
    origin = os.environ.get("ADP_API_BASE_URL") or os.environ.get("ADP_BASE_URL")
    if origin or region:
        return REGIONS.get((origin or "").rstrip("/"), region if region in {"cn", "global"} else None)
    env_key = os.environ.get("ADP_API_KEY", "").strip()
    profile_key = os.environ.get("ADP_CLI_PROFILE_API_KEY", "").strip()
    if env_key and profile_key and env_key != profile_key:
        return None
    origin = os.environ.get("ADP_CLI_PROFILE_BASE_URL", "")
    region = os.environ.get("ADP_CLI_PROFILE_REGION")
    return REGIONS.get(origin.rstrip("/"), region if region in {"cn", "global"} else None)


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
        setting_command = remaining[:2] == ["config", "set"]
        as_json = as_json and not skill_command
        local_command = remaining[:1] in (["help"], ["version"], ["--version"], ["schema"]) or any(flag in argv for flag in ("-h", "--help"))
        client = None if skill_command or local_command or setting_command else make_client(connection)
        region = client.region if client is not None else offline_region()
        if region == "global" and remaining[:1] == ["verify-invoice"]:
            raise ApiError("UNSUPPORTED_REGION", "Invoice verification is available in the China region.")
        lang = (os.environ.get("ADP_LANG") or os.environ.get("ADP_ACCEPT_LANGUAGE")
                or os.environ.get("ADP_CLI_PROFILE_LANG") or "zh")
        parser = create_parser(region, lang)
        if not argv:
            parser.print_help()
            return 0
        args = parser.parse_args(argv)
        if not args.command:
            parser.print_help()
            return 0
        if setting_command:
            client = make_client(args)
        if args.command == "skills":
            if getattr(connection, "json", False):
                parser.error("adp skills prints the guide as text. Use adp schema for JSON discovery.")
            guide_dir = Path(__file__).resolve().parents[1] / "skills" / "adp-cli"
            if not (guide_dir / "README.md").is_file():
                raise ApiError("FILE_NOT_FOUND", "The bundled ADP guide is missing. Reinstall the CLI package.")
            if args.skills_action == "show":
                print(discovery.topic_text(guide_dir, args.topic, parser))
                return 0
            note = ("Start with README.md, then read the relevant documents in references/."
                    if lang.lower().startswith("en") else "先打开 README.md，再按任务读取 references/ 中的参考文档。")
            print(guide_dir, "", f"{guide_dir.name}/", *guide_tree(guide_dir), "", note, sep="\n")
            return 0
        if args.command == "help":
            _command_parser(parser, args.path).print_help()
            return 0
        if args.command in DOCUMENT_COMMANDS and getattr(args, "operation", None) is None:
            _command_parser(parser, [args.command]).print_help()
            return 0
        result = discovery.catalogue(parser, region, args.path) if args.command == "schema" else command_result(args, client)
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
        return result_exit(result, allow_cancelled=getattr(args, "operation", None) in {"query", "cancel"})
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
