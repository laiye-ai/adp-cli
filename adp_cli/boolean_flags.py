"""One public name per boolean option, with explicit false values when needed."""

import argparse

from .client import ApiError


def add_boolean_option(parser, flag, *, dest, help, default=None):
    """Accept a bare flag or =true/=false while hiding the old negative name."""
    false_alias = "--no-" + flag.removeprefix("--")
    action = parser.add_argument(flag, dest=dest, action="store_true", default=default, help=help)
    action.boolean_false_alias = false_alias
    parser.add_argument(false_alias, dest=dest, action="store_false", default=argparse.SUPPRESS,
                        help=argparse.SUPPRESS)
    return action


def _boolean_options(parser):
    options = {}
    for action in parser._actions:
        false_alias = getattr(action, "boolean_false_alias", None)
        if false_alias is not None:
            options.update((flag, false_alias) for flag in action.option_strings)
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                options.update(_boolean_options(child))
    return options


def normalize_boolean_values(parser, argv):
    """Normalize attached values without consuming a following file or command."""
    options = _boolean_options(parser)
    result = []
    for index, token in enumerate(argv):
        if token == "--":
            return [*result, *argv[index:]]
        flag, separator, value = token.partition("=")
        if separator and flag in options:
            value = value.lower()
            if value not in {"true", "false"}:
                raise ApiError("INVALID_ARGUMENT", f"{flag}: expected true or false; use {flag} to enable or {flag}=false to disable.")
            token = flag if value == "true" else options[flag]
        result.append(token)
    return result
