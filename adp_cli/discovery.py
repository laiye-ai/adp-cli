"""Public command metadata derived from the same parser that executes the CLI."""

import argparse

from . import SCHEMA_VERSION
from .client import ApiError
from .updater import version_info


TOPICS = {
    "parse": "parse", "classify": "parse", "extract": "extract", "verify-invoice": "extract",
    "apps": "apps", "tasks": "tasks", "connection": "connection",
}


def _children(parser):
    # argparse stores visible subcommand descriptions separately from its accepted choices.
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for item in action._choices_actions:
                if item.help != argparse.SUPPRESS:
                    yield item.dest, action.choices[item.dest], item.help


def _parameters(parser):
    return [action for action in parser._actions
            if not isinstance(action, (argparse._SubParsersAction, argparse._HelpAction))
            and action.help != argparse.SUPPRESS]


def _parameter(action):
    flag = next((flag for flag in action.option_strings if flag.startswith("--")), None)
    item = {"name": (flag or action.option_strings[0]).lstrip("-") if action.option_strings else action.dest,
            "description": action.help or "", "required": bool(action.required)}
    if action.option_strings:
        item["flags"] = list(action.option_strings)
    if action.choices is not None:
        item["enum"] = list(action.choices)
    if action.default is not None and action.default != argparse.SUPPRESS:
        item["default"] = action.default
    if hasattr(action, "runtime_default"):
        item["default"] = action.runtime_default
    for bound in ("minimum", "maximum"):
        if hasattr(action, bound):
            item[bound] = getattr(action, bound)
    if action.nargs is not None:
        item["nargs"] = action.nargs
    if action.type:
        item["type"] = "integer" if action.type.__name__ in {"positive", "int", "request_timeout"} else action.type.__name__
    elif action.nargs == 0:
        item["type"] = "boolean"
    else:
        item["type"] = "string"
    return item


def _minimum_arguments(actions):
    return sum(action.nargs if isinstance(action.nargs, int) else 1
               for action in actions if action.nargs not in ("*", "?"))


def _option_identity(action):
    return action.dest, tuple(action.option_strings), type(action)


def _describe(name, parser, summary, global_actions):
    parameters = _parameters(parser)
    positionals = [action for action in parameters if not action.option_strings]
    options = [_parameter(action) for action in parameters
               if action.option_strings and _option_identity(action) not in global_actions]
    result = {"name": name, "summary": summary, "description": parser.description or summary,
              "arguments": [action.dest for action in positionals],
              "required_args": _minimum_arguments(positionals), "options": options}
    if hasattr(parser, "default_operation"):
        result["default_subcommand"] = parser.default_operation
    if positionals:
        result["argument_details"] = [_parameter(action) for action in positionals]
    alternatives = [[action.option_strings[0] for action in group._group_actions
                     if action.help != argparse.SUPPRESS and action.option_strings] for group in parser._mutually_exclusive_groups]
    if any(len(group) > 1 for group in alternatives):
        result["mutually_exclusive"] = [group for group in alternatives if len(group) > 1]
    if parser.epilog:
        result["notes"] = parser.epilog
        examples = [line[line.index("adp "):] for line in parser.epilog.splitlines()
                    if line.strip().startswith("adp ") or " • adp " in line]
        if examples:
            result["examples"] = examples
    children = {child_name: _describe(child_name, child, help_text, global_actions)
                for child_name, child, help_text in _children(parser)}
    if children:
        result["subcommands"] = children
    return result


def catalogue(parser, region, path=()):
    global_options = [_parameter(action) for action in _parameters(parser) if action.option_strings]
    global_actions = {_option_identity(action) for action in _parameters(parser) if action.option_strings}
    metadata = {"version": SCHEMA_VERSION, "cli_version": version_info()["version"],
                "region": region, "global_options": global_options}
    selected = None
    for part in path:
        entries = list(_children(parser))
        selected = next((entry for entry in entries if entry[0] == part), None)
        if selected is None:
            names = ", ".join(name for name, _, _ in entries)
            raise ApiError("INVALID_ARGUMENT", f"{parser.prog}: {part!r}. " + (names or "--help"))
        parser = selected[1]
    if selected:
        return {**metadata, "command": _describe(*selected, global_actions)}
    return {**metadata, "commands": {name: _describe(name, child, summary, global_actions)
                                    for name, child, summary in _children(parser)}}


def topic_text(guide_dir, topic, parser):
    if topic is None:
        return (guide_dir / "README.md").read_text(encoding="utf-8").rstrip()
    guide = (guide_dir / "references" / (TOPICS[topic] + ".md")).read_text(encoding="utf-8").rstrip()
    command_parser = next((child for name, child, _ in _children(parser) if name == topic), None)
    return guide + ("\n\n" + command_parser.format_help().rstrip() if command_parser else "")
