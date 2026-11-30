"""Keep the v1 discovery format while describing the current parser tree."""

import argparse
import json
import unittest
from unittest.mock import patch

from adp_cli.client import ApiError, Client
from adp_cli.discovery import catalogue
from adp_cli.updater import version_info


def fixture_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--region", choices=("cn", "global"), help="Account region.")
    common.add_argument("--json", action="store_true", help="Return JSON.")
    root = argparse.ArgumentParser(prog="adp", parents=[common])
    groups = root.add_subparsers(dest="command")
    parse = groups.add_parser("parse", parents=[common], help="Read document content.",
                              description="Read full text and tables from original pages.")
    parse.add_argument("inputs", nargs="*", help="Local paths or URLs.")
    parse.add_argument("--mode", choices=("fast_vlm", "agentic_v2"), default="fast_vlm",
                       help="Parsing mode.")
    parse.add_argument("--highlight", action=argparse.BooleanOptionalAction, default=None,
                       help="Return source locations when supported.")
    parse.add_argument("--legacy", help=argparse.SUPPRESS)
    alternatives = parse.add_mutually_exclusive_group()
    alternatives.add_argument("--url", help="URL source.")
    alternatives.add_argument("--input-list", help="Input list source.")
    parse.epilog = "adp parse report.pdf --mode fast_vlm\nadp parse query TASK_ID"
    actions = parse.add_subparsers(dest="action")
    query = actions.add_parser("query", parents=[common], help="Read the original task.")
    query.add_argument("task_ids", nargs="+", help="Original task IDs.")
    query.add_argument("--watch", action="store_true", help="Wait for completion.")
    groups.add_parser("internal", help=argparse.SUPPRESS)
    return root


class SchemaTest(unittest.TestCase):
    def test_v1_root_shape_separates_schema_and_cli_versions(self):
        schema = catalogue(fixture_parser(), "cn")
        self.assertEqual(schema["version"], "1.0.0")
        self.assertEqual(schema["cli_version"], version_info()["version"])
        self.assertEqual(schema["region"], "cn")
        self.assertIsInstance(schema["commands"], dict)
        self.assertIsInstance(schema["commands"]["parse"]["subcommands"], dict)
        self.assertNotIn("internal", schema["commands"])
        self.assertEqual(json.loads(json.dumps(schema)), schema)

    def test_option_names_enums_and_source_flags_follow_v1_contract(self):
        schema = catalogue(fixture_parser(), "cn")
        parse = schema["commands"]["parse"]
        options = {option["name"]: option for option in parse["options"]}
        self.assertEqual(options["mode"]["enum"], ["fast_vlm", "agentic_v2"])
        self.assertEqual(options["mode"]["default"], "fast_vlm")
        self.assertEqual(options["mode"]["flags"], ["--mode"])
        self.assertNotIn("choices", options["mode"])
        self.assertNotIn("legacy", options)
        self.assertNotIn("region", options)
        self.assertEqual({option["name"] for option in schema["global_options"]}, {"region", "json"})
        self.assertEqual(options["highlight"]["flags"], ["--highlight", "--no-highlight"])
        self.assertEqual(options["highlight"]["type"], "boolean")
        self.assertNotIn("default", options["highlight"])
        self.assertIn(["--url", "--input-list"], parse["mutually_exclusive"])

    def test_scoped_lookup_returns_full_command_and_global_options(self):
        schema = catalogue(fixture_parser(), "global", ("parse", "query"))
        query = schema["command"]
        self.assertNotIn("commands", schema)
        self.assertEqual(query["name"], "query")
        self.assertEqual(query["arguments"], ["task_ids"])
        self.assertEqual(query["required_args"], 1)
        self.assertEqual(query["argument_details"][0]["nargs"], "+")
        self.assertEqual(query["options"][0]["name"], "watch")
        self.assertEqual(query["options"][0]["default"], False)
        self.assertEqual(schema["region"], "global")
        self.assertTrue(schema["global_options"])

    def test_short_alias_uses_long_name_and_minimum_positionals_are_counted(self):
        parser = fixture_parser()
        parse = next(action for action in parser._actions
                     if isinstance(action, argparse._SubParsersAction)).choices["parse"]
        parse.add_argument("-n", "--name", help="Document name.")
        schema = catalogue(parser, "cn", ("parse",))
        option = next(item for item in schema["command"]["options"] if item["name"] == "name")
        self.assertEqual(option["flags"], ["-n", "--name"])
        self.assertEqual(schema["command"]["required_args"], 0)

    def test_detailed_descriptions_notes_and_examples_are_retained(self):
        parse = catalogue(fixture_parser(), "cn", ("parse",))["command"]
        self.assertEqual(parse["summary"], "Read document content.")
        self.assertEqual(parse["description"], "Read full text and tables from original pages.")
        self.assertEqual(parse["examples"], ["adp parse report.pdf --mode fast_vlm", "adp parse query TASK_ID"])
        self.assertIn("adp parse query", parse["notes"])

    def test_missing_or_hidden_path_is_a_parameter_error(self):
        for path in (("missing",), ("parse", "missing"), ("internal",)):
            with self.subTest(path=path), self.assertRaises(ApiError) as error:
                catalogue(fixture_parser(), "cn", path)
            self.assertEqual(error.exception.code, "INVALID_ARGUMENT")

    def test_current_tree_can_be_inspected_offline_for_both_regions(self):
        from adp_cli.cli import create_parser

        with patch.object(Client, "connect", side_effect=AssertionError("unexpected network")):
            for region in ("cn", "global"):
                schema = catalogue(create_parser(region, "en"), region)
                self.assertEqual("verify-invoice" in schema["commands"], region == "cn")
                self.assertIn("parse", schema["commands"])
                self.assertIn("extract", schema["commands"])
                self.assertNotIn("workflow", schema["commands"])
                with self.assertRaises(ApiError):
                    catalogue(create_parser(region, "en"), region, ("workflow",))
                create = schema["commands"]["apps"]["subcommands"]["create"]
                config = next(option for option in create["options"] if option["name"] == "config")
                self.assertTrue(config["required"])
                self.assertTrue(create["examples"])

    def test_local_version_option_is_distinct_from_root_version_shortcut(self):
        from adp_cli.cli import create_parser

        command = catalogue(create_parser("cn", "en"), "cn", ("update",))["command"]
        flags = {flag for option in command["options"] for flag in option["flags"]}
        self.assertIn("--version", flags)
        self.assertNotIn("--json", flags)


if __name__ == "__main__":
    unittest.main()
