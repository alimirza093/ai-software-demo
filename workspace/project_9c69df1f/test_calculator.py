"""Tests for the command-line calculator."""

import io
import subprocess
import sys
import unittest
from contextlib import redirect_stdout

import argparse

import calculator


class AddFunctionTests(unittest.TestCase):
    def test_add_two_ints(self):
        self.assertEqual(calculator.add(2, 3), 5)

    def test_add_int_and_float(self):
        self.assertEqual(calculator.add(1, 2.5), 3.5)

    def test_add_two_floats(self):
        self.assertEqual(calculator.add(1.5, 2.5), 4.0)

    def test_add_negative_numbers(self):
        self.assertEqual(calculator.add(-1, -1), -2)

    def test_add_zero(self):
        self.assertEqual(calculator.add(0, 0), 0)


class ParseNumberTests(unittest.TestCase):
    def test_parse_int(self):
        self.assertEqual(calculator.parse_number("42"), 42)

    def test_parse_float(self):
        self.assertEqual(calculator.parse_number("3.5"), 3.5)

    def test_parse_invalid_raises(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            calculator.parse_number("abc")


class CLITests(unittest.TestCase):
    def run_cli(self, *args):
        """Run the CLI in a subprocess and return (returncode, stdout)."""
        proc = subprocess.run(
            [sys.executable, "calculator.py", *args],
            capture_output=True,
            text=True,
        )
        return proc.returncode, proc.stdout

    def test_cli_adds_two_numbers(self):
        code, out = self.run_cli("1", "2")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "3")

    def test_cli_adds_floats(self):
        code, out = self.run_cli("1.5", "2.5")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "4.0")

    def test_cli_missing_arguments(self):
        code, out = self.run_cli()
        self.assertEqual(code, 2)

    def test_cli_invalid_number(self):
        code, out = self.run_cli("abc", "2")
        self.assertEqual(code, 2)

    def test_main_with_argv(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = calculator.main(["2", "3"])
        self.assertEqual(code, 0)
        self.assertEqual(buf.getvalue().strip(), "5")


if __name__ == "__main__":
    unittest.main()
