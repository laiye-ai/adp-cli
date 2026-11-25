"""Consistent, compact help derived from the executable command definitions."""

import argparse


GROUPS = (
    ("commands", "命令", "Commands"),
    ("input", "输入", "Input"),
    ("connection", "连接设置", "Connection settings"),
    ("parse", "解析配置", "Parsing options"),
    ("extract", "抽取配置", "Extraction options"),
    ("application", "应用配置", "Application options"),
    ("classify", "分类配置", "Classification options"),
    ("filter", "查询与筛选", "Filters and pagination"),
    ("subscription", "订阅配置", "Subscription options"),
    ("feedback", "反馈内容", "Feedback"),
    ("update", "更新选项", "Update options"),
    ("business", "业务参数", "Business options"),
    ("execution", "执行与等待", "Execution and waiting"),
    ("output", "输出", "Output"),
    ("help", "帮助", "Help"),
)

INPUTS = {"inputs", "base64_inputs", "input_list", "file_name", "input", "file", "task_ref", "task_ids", "parse_task_id"}
EXECUTION = {"async_mode", "no_wait", "wait_timeout", "timeout", "watch", "retry"}
FILTERS = {"type", "source", "name", "document_type", "with_output_schema", "offset", "limit", "page", "page_size", "start_time", "end_time"}
OUTPUT = {"json", "export", "quiet"}


def _category(parser, action):
    if isinstance(action, argparse._SubParsersAction):
        return "commands"
    if isinstance(action, (argparse._HelpAction, argparse._VersionAction)):
        return "help"
    if not action.option_strings:
        return "input"
    if action.dest in OUTPUT:
        return "output"
    path = parser.prog.split()[1:]
    command = path[0] if path else ""
    if command == "config":
        return "connection"
    if action.dest in EXECUTION:
        return "execution"
    if command == "apps":
        return "filter" if path[1:] == ["list"] else "application"
    if command == "webhook":
        return "filter" if action.dest in FILTERS else "subscription"
    if command == "update":
        return "update"
    if command == "feedback":
        return "feedback"
    if action.dest in INPUTS:
        return "input"
    if command in {"parse", "extract", "classify"} and path[1:] not in (["query"], ["cancel"]):
        return command
    return "business"


def _usage(parser, english):
    parts = ["%(prog)s"]
    if any(action.option_strings and action.help != argparse.SUPPRESS for action in parser._actions):
        parts.append("[options]" if english else "[选项]")
    for action in parser._actions:
        if action.option_strings or action.help == argparse.SUPPRESS:
            continue
        name = action.metavar or action.dest.upper()
        if isinstance(action, argparse._SubParsersAction):
            value = str(name) + " ..."
            parts.append(f"[{value}]" if getattr(parser, "default_operation", None) else value)
        elif action.nargs == "*":
            parts.append(f"[{name} ...]")
        elif action.nargs == "+":
            parts.append(f"{name} [{name} ...]")
        elif action.nargs == "?":
            parts.append(f"[{name}]")
        else:
            parts.append(str(name))
    return " ".join(parts)


def organize_help(parser, lang, formatter_class):
    """Group every action exactly once without altering parsing or validation."""
    english = lang.lower().startswith("en")
    parser.formatter_class = formatter_class
    parser.usage = _usage(parser, english)
    parser.help_language = "en" if english else "zh"
    actions_by_group = {name: [] for name, _, _ in GROUPS}
    for action in parser._actions:
        actions_by_group[_category(parser, action)].append(action)
        if isinstance(action, argparse._HelpAction):
            action.help = "Show this help and exit." if english else "显示帮助并退出。"
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                organize_help(child, lang, formatter_class)
    parser._action_groups = []
    for name, zh, en in GROUPS:
        actions = actions_by_group[name]
        if not actions:
            continue
        group = parser.add_argument_group(en if english else zh)
        group.key = name
        group._group_actions[:] = actions
