"""Keep help, discovery and accepted configuration options in one contract."""

import argparse
from collections import Counter
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from adp_cli.cli import create_parser, main
from adp_cli.client import ApiError, Client
from adp_cli.discovery import catalogue


CONNECTION_FLAGS = {"--region", "--api-base-url", "--tenant", "--lang"}


def visible_parsers(parser, path=()):
    yield path, parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for choice in action._choices_actions:
                if choice.help != argparse.SUPPRESS:
                    yield from visible_parsers(action.choices[choice.dest], (*path, choice.dest))


class HelpConfigurationTest(unittest.TestCase):
    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_every_visible_command_uses_the_same_grouped_help_contract(self):
        for language in ("zh", "en"):
            for region in ("cn", "global"):
                for path, parser in visible_parsers(create_parser(region, language)):
                    with self.subTest(language=language, region=region, path=path):
                        text = parser.format_help()
                        prefix = "Usage: " if language == "en" else "用法: "
                        self.assertTrue(text.startswith(prefix), text[:200])
                        self.assertNotIn("--api-base-url", text.splitlines()[0])
                        self.assertNotIn("--wait-timeout", text.splitlines()[0])
                        self.assertNotIn("Options:", text.splitlines())
                        self.assertNotIn("选项:", text.splitlines())
                        displayed = [action for action in parser._actions if action.help != argparse.SUPPRESS]
                        membership = Counter(id(action) for group in parser._action_groups
                                             for action in group._group_actions)
                        self.assertTrue(displayed)
                        self.assertTrue(all(membership[id(action)] == 1 for action in displayed), path)
                        for group in parser._action_groups:
                            if any(action.help != argparse.SUPPRESS for action in group._group_actions):
                                self.assertIn(group.title + ":", text)

    def test_connection_flags_are_only_registered_under_config_set(self):
        for path, parser in visible_parsers(create_parser("cn", "en")):
            flags = set(parser._option_string_actions)
            with self.subTest(path=path):
                self.assertEqual(flags & CONNECTION_FLAGS,
                                 CONNECTION_FLAGS if path == ("config", "set") else set())
                if "--json" in flags:
                    output = next(group for group in parser._action_groups
                                  if parser._option_string_actions["--json"] in group._group_actions)
                    self.assertEqual(output.title, "Output")

    def test_config_flags_are_discoverable_as_settings_not_global_options(self):
        schema = catalogue(create_parser("cn", "en"), "cn")
        global_flags = {flag for option in schema["global_options"] for flag in option["flags"]}
        self.assertFalse(global_flags & CONNECTION_FLAGS)
        settings = schema["commands"]["config"]["subcommands"]["set"]
        self.assertNotIn("doctor", schema["commands"])
        self.assertIn("check", schema["commands"]["config"]["subcommands"])
        self.assertEqual(schema["commands"]["config"]["default_subcommand"], "get")
        local_flags = {flag for option in settings["options"] for flag in option["flags"]}
        self.assertTrue(CONNECTION_FLAGS <= local_flags)
        for name in ("parse", "extract", "classify", "apps", "webhook", "config", "credit", "schema", "help"):
            flags = {flag for option in schema["commands"][name]["options"] for flag in option["flags"]}
            self.assertFalse(flags & CONNECTION_FLAGS, name)

    def test_removed_connection_flags_reject_before_auth_network_or_profile_mutation(self):
        locations = (
            (), ("parse",), ("parse", "local"), ("extract", "query"),
            ("apps", "list"), ("webhook", "list"), ("config", "get"),
            ("skills",), ("skills", "show", "extract"), ("schema",),
        )
        values = {"--region": "cn", "--api-base-url": "https://example.test", "--tenant": "sample", "--lang": "en"}
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"ADP_REGION": "cn", "ADP_LANG": "en", "USERPROFILE": home, "HOME": home}, clear=True), \
                patch.object(Client, "connect", side_effect=AssertionError("unexpected authentication")), \
                patch.object(Client, "request", side_effect=AssertionError("unexpected HTTP request")), \
                patch.object(Client, "save_profile", side_effect=AssertionError("unexpected profile mutation")):
            for location in locations:
                for flag, value in values.items():
                    with self.subTest(location=location, flag=flag):
                        code, out, err = self.invoke(*location, flag, value, "--json")
                        self.assertEqual(code, 2, (out, err))
                        # skills has a text-only error channel; JSON commands retain one error envelope.
                        if not location or location[0] != "skills":
                            error = json.loads(out)["error"]
                            self.assertEqual(error["code"], "INVALID_ARGUMENT")
                            self.assertEqual(err, "")

    def test_output_flag_stays_per_invocation_and_processing_aliases_still_work(self):
        parser = create_parser("cn", "en")
        for argv in (
            ["parse", "report.pdf", "--json"],
            ["--json", "parse", "local", "report.pdf"],
            ["parse", "--json", "local", "report.pdf"],
            ["extract", "query", "original-task", "--json"],
        ):
            with self.subTest(argv=argv):
                self.assertTrue(parser.parse_args(argv).json)
        config = parser.parse_args(["config", "set", "--region", "global", "--api-base-url", "https://example.test", "--tenant", "sample", "--lang", "en"])
        self.assertEqual((config.region, config.api_base_url, config.tenant, config.lang),
                         ("global", "https://example.test", "sample", "en"))

    def test_offline_region_matches_connection_precedence_and_account_binding(self):
        profile = {"ADP_CLI_PROFILE_BASE_URL": "https://adp-global.laiye.com",
                   "ADP_CLI_PROFILE_REGION": "global", "ADP_CLI_PROFILE_API_KEY": "saved-key",
                   "USERPROFILE": tempfile.gettempdir()}
        for override, expected in (
            ({}, "global"),
            ({"ADP_REGION": "cn"}, "cn"),
            ({"ADP_API_BASE_URL": "https://adp.laiye.com"}, "cn"),
            ({"ADP_API_BASE_URL": "http://127.0.0.1:8000", "ADP_REGION": "cn"}, "cn"),
            ({"ADP_API_KEY": "different-key"}, None),
        ):
            with self.subTest(override=override), patch.dict(os.environ, {**profile, **override}, clear=True), \
                    patch.object(Client, "connect", side_effect=AssertionError("unexpected HTTP request")):
                code, output, err = self.invoke("schema", "--json")
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(json.loads(output)["region"], expected)
                self.assertEqual(Client().region, expected)
