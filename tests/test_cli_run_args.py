"""`mutyx run` forwards the arguments after the file to `system.args()`.

The reference is a host command line: the strings after the program file are
``sys.argv``-style arguments, in order, unchanged, including spaces, the empty
string and tokens that look like CLI options.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import ROOT

SOURCE = """include collections
include core
include system

entity values = system.args()
display core.to_text(collections.length(values))
loop each values as value {
    display "arg:" + value
}
"""


class RunArgumentsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="mutyx-cli-args-")
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.path = os.path.join(self.directory, "args.mtyx")
        with open(self.path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(SOURCE)

    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "mutyx.py", "run", *arguments],
            cwd=ROOT,
            capture_output=True,
            timeout=300,
        )

    @staticmethod
    def output_lines(result: subprocess.CompletedProcess) -> list[str]:
        text = result.stdout.decode("utf-8").replace("\r\n", "\n")
        return text.rstrip("\n").split("\n")

    def test_arguments_after_the_file_reach_the_program(self):
        # Spaces, an empty string and option-shaped tokens all survive; `-o`
        # in particular is no longer swallowed by the CLI's option parser.
        program_arguments = ["hello", "two words", "", "-x", "-o"]
        result = self.run_cli(self.path, *program_arguments)
        self.assertEqual(
            result.returncode, 0, result.stderr.decode("utf-8", "replace")
        )
        self.assertEqual(
            self.output_lines(result),
            [str(len(program_arguments))]
            + [f"arg:{argument}" for argument in program_arguments],
        )

    def test_a_program_without_arguments_sees_none(self):
        result = self.run_cli(self.path)
        self.assertEqual(
            result.returncode, 0, result.stderr.decode("utf-8", "replace")
        )
        self.assertEqual(self.output_lines(result), ["0"])

    def test_run_without_a_file_is_a_usage_error(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn(
            "'run' expects a file", result.stderr.decode("utf-8", "replace")
        )


if __name__ == "__main__":
    unittest.main()
