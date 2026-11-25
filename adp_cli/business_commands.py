"""Keep document processing and its task operations in the same command group."""

import argparse
import copy


def _remove_argument(parser, action):
    parser._remove_action(action)
    for option in action.option_strings:
        if parser._option_string_actions.get(option) is action:
            del parser._option_string_actions[option]
    for group in [*parser._action_groups, *parser._mutually_exclusive_groups]:
        if action in group._group_actions:
            group._group_actions.remove(action)


def attach(parser, kind, common, positive, lang="zh"):
    def tr(zh, en):
        return en if lang.lower().startswith("en") else zh

    # Copy the processing definition before adding task commands. Each child then
    # inherits the same validated options without requiring them on a task query.
    processing = copy.deepcopy(parser)
    for action in list(parser._actions):
        if not action.option_strings:
            _remove_argument(parser, action)
        action.required = False
    actions = parser.add_subparsers(dest="operation", metavar="ACTION")
    parser.default_operation = "run" if kind == "workflow" else "local"
    inputs = (("run", tr("提交同一笔业务的材料。", "Submit materials for one business case.")),) if kind == "workflow" else (
        ("local", tr("处理本地文件、目录或直接传入的文件地址。", "Process local files, directories or file URLs.")),
        ("url", tr("处理文件地址，或从 UTF-8 地址清单读取。", "Process a file URL or a UTF-8 list of URLs.")),
        ("base64", tr("处理一份或多份 Base64 文件内容。", "Process one or more Base64-encoded files.")),
    )
    for name, summary in inputs:
        child = actions.add_parser(name, parents=[copy.deepcopy(processing)], add_help=False,
                                   help=summary, description=processing.description, allow_abbrev=False)
        if name == "url":
            child.set_defaults(legacy_url_input=True)
        if name == "base64":
            for action in list(child._actions):
                if action.dest in {"input_list", "parse_task_id"}:
                    _remove_argument(child, action)
            positional = next(action for action in child._actions if action.dest == "inputs")
            _remove_argument(child, positional)
            child.add_argument("base64_inputs", nargs="+", metavar="BASE64",
                               help=tr("每个值表示一份文件；用 - 从标准输入读取一份 Base64 内容。",
                                       "One encoded file per value; use - to read one Base64 document from stdin."))
            filename = child._option_string_actions["--file-name"]
            if filename.help == argparse.SUPPRESS:
                filename.help = tr("文件名，建议包含扩展名。", "Filename including an extension.")

    task_actions = ("query",) if kind == "workflow" else ("query", "cancel")
    for action in task_actions:
        query = action == "query"
        summary = (tr("查询原任务的状态和结果，--watch 可持续等待。", "Read task status and results; --watch waits for completion.") if query
                   else tr("取消尚未领取的排队任务。", "Cancel unclaimed queued tasks."))
        task = actions.add_parser(action, parents=[common], help=summary, description=summary, allow_abbrev=False)
        task.set_defaults(task_type=kind, action=action, watch=False)
        task.add_argument("task_ids", nargs="*", metavar="ID", help=tr("原任务 ID，可传多个。", "One or more original task IDs."))
        task.add_argument("--file", metavar="FILE", help=tr("读取此类任务的导出清单。", "Read an exported task manifest for this operation."))
        task.add_argument("--task-ref", metavar="JSON", help=tr("原始 task_ref，kind 须与当前业务一致。", "Original task_ref; kind must match this command."))
        if query:
            task.add_argument("--watch", action="store_true", help=tr("等待原任务结束或轮询超时。", "Wait until the task finishes or the polling budget expires."))
            task.add_argument("--wait-timeout", type=positive, metavar="SECONDS", help=argparse.SUPPRESS)
            task.add_argument("--timeout", type=positive, metavar="SECONDS",
                              help=tr("每个任务开始查询后的轮询时限，默认 900 秒；仅 --watch 时生效。", "Polling budget per task, starting when its worker begins (default 900 seconds); used with --watch."))
        task.add_argument("--export", metavar="FILE", help=tr("保存查询或取消回执。", "Save the query or cancellation receipt."))
        task.epilog = f"adp {kind} {action} TASK_ID --json"
        if query:
            task.epilog += f"\nadp {kind} query --file tasks.json --watch --timeout 120"
        task.formatter_class = argparse.RawDescriptionHelpFormatter

    actions.command_groups = [
        (tr("工作流运行:" if kind == "workflow" else "输入方式:",
            "Workflow execution:" if kind == "workflow" else "Input methods:"), [name for name, _ in inputs]),
        (tr("任务操作:", "Task operations:"), list(task_actions)),
    ]


def normalize(parser, argv):
    """Route the existing `adp parse INPUT` shorthand to its processing child."""
    root_actions = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
    index = 0
    while index < len(argv):
        token = argv[index]
        option = parser._option_string_actions.get(token.split("=", 1)[0])
        if option is None:
            break
        index += 2 if option.nargs != 0 and "=" not in token else 1
    if index >= len(argv):
        return argv
    group = root_actions.choices.get(argv[index])
    if group is None or not hasattr(group, "default_operation"):
        return argv
    start = index + 1
    actions = next(action for action in group._actions if isinstance(action, argparse._SubParsersAction))
    current = start
    while current < len(argv):
        token = argv[current]
        if token in {"-h", "--help"}:
            return argv
        option = group._option_string_actions.get(token.split("=", 1)[0])
        if option is None:
            break
        current += 2 if option.nargs != 0 and "=" not in token else 1
    if current < len(argv) and argv[current] in actions.choices:
        return [*argv[:start], argv[current], *argv[start:current], *argv[current + 1:]]
    if start < len(argv):
        return [*argv[:start], group.default_operation, *argv[start:]]
    return argv
