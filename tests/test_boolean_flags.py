"""Boolean values keep one public flag and never consume a filename."""

import argparse
import unittest

from adp_cli.boolean_flags import add_boolean_option, normalize_boolean_values
from adp_cli.cli import create_parser
from adp_cli.client import ApiError
from adp_cli.discovery import catalogue


class BooleanFlagsTest(unittest.TestCase):
    url = "https://example.test/document.pdf"

    def setUp(self):
        self.parser = create_parser("cn", "en")

    def parse(self, *arguments):
        return self.parser.parse_args(arguments)

    def test_parsing_switches_default_off_and_bare_switch_enables(self):
        for flag, destination in (("--remove-header-footer", "remove_header_footer"),
                                  ("--highlight", "enable_highlight"),
                                  ("--recognize-stamps", "enable_stamp_recognition")):
            with self.subTest(flag=flag):
                self.assertIs(getattr(self.parse("parse", self.url), destination), False)
                self.assertIs(getattr(self.parse("parse", self.url, flag), destination), True)

    def test_attached_true_false_values_and_old_hidden_alias(self):
        for value, expected in (("true", True), ("TRUE", True), ("false", False), ("FALSE", False)):
            with self.subTest(value=value):
                args = self.parse("parse", "--highlight=" + value, self.url)
                self.assertIs(args.enable_highlight, expected)
                self.assertEqual(args.inputs, [self.url])
        self.assertIs(self.parse("parse", self.url, "--no-highlight").enable_highlight, False)

    def test_bare_switch_before_filename_or_child_action_does_not_consume_it(self):
        for arguments in (("parse", "--highlight", "document.pdf"),
                          ("parse", "--highlight", "local", "document.pdf"),
                          ("parse", "local", "--highlight", "document.pdf"),
                          ("parse", "--highlight=false", "local", "document.pdf")):
            with self.subTest(arguments=arguments):
                args = self.parse(*arguments)
                self.assertEqual(args.inputs, ["document.pdf"])
                self.assertEqual(args.operation, "local")

    def test_extraction_switches_preserve_inheritance_and_allow_explicit_false(self):
        for flag, destination in (("--multi-ticket", "enable_multi_ticket"),
                                  ("--translate-field-values", "enable_field_value_translation"),
                                  ("--highlight", "enable_highlight"),
                                  ("--confidence", "enable_confidence"),
                                  ("--with-recognition-result", "with_rec_result"),
                                  ("--verify-invoice", "verify_invoice")):
            with self.subTest(flag=flag):
                arguments = ("extract", self.url, "--app", "custom-app")
                self.assertIsNone(getattr(self.parse(*arguments), destination))
                self.assertIs(getattr(self.parse(*arguments, flag), destination), True)
                self.assertIs(getattr(self.parse(*arguments, flag + "=false"), destination), False)

    def test_help_and_schema_only_expose_positive_business_switches(self):
        catalog = catalogue(self.parser, "cn")["commands"]
        for name in ("parse", "extract"):
            command = next(action for action in self.parser._actions
                           if isinstance(action, argparse._SubParsersAction)).choices[name]
            help_text = command.format_help()
            options = {option["name"]: option for option in catalog[name]["options"]}
            for flag in ("highlight", "remove-header-footer", "recognize-stamps") if name == "parse" else (
                "highlight", "multi-ticket", "confidence", "verify-invoice", "translate-field-values", "with-recognition-result"
            ):
                with self.subTest(command=name, flag=flag):
                    self.assertNotIn("--no-" + flag, help_text)
                    self.assertNotIn("no-" + flag, options)
                    self.assertEqual(options[flag]["flags"], ["--" + flag])
                    self.assertEqual(options[flag]["type"], "boolean")
            self.assertIn("--highlight=false", help_text)

    def test_invalid_boolean_values_report_the_public_flag(self):
        for value in ("", "yes", "no", "0", "1", "maybe"):
            with self.subTest(value=value), self.assertRaises(ApiError) as failed:
                self.parse("parse", self.url, "--highlight=" + value)
            self.assertEqual(failed.exception.code, "INVALID_ARGUMENT")
            self.assertIn("--highlight", failed.exception.message)
            self.assertIn("true or false", failed.exception.message)

    def test_normalizer_preserves_literals_after_end_of_options(self):
        parser = argparse.ArgumentParser()
        add_boolean_option(parser, "--sample", dest="sample", help="A switch.", default=False)
        self.assertEqual(normalize_boolean_values(parser, ["--sample=false", "--", "--sample=true"]),
                         ["--no-sample", "--", "--sample=true"])


if __name__ == "__main__":
    unittest.main()
