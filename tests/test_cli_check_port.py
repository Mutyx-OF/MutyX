"""Differential test: `mutyx check` through `bootstrap/cli.mtyx` vs `cli.py`.

`check` runs the front end only, so there is no timestamp to normalise and no
image to compare: the whole contract is the exit code, stdout, stderr and the
absence of any `.mtyxc`.  Both CLIs run in the same temporary directory, so
every path they print is the same string.

Colour is compared on success; a failure report is compared colourless,
because the port renders the pipeline's plain report (same caveat as `build`).
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import ROOT

SOURCES = {
    "hello.mtyx": 'display "Hello, MutyX!"\n',
    "tasks.mtyx": (
        "task twice(n: Number) -> Number {\n"
        "    return n * 2\n"
        "}\n"
        "\n"
        "display core.to_text(twice(21))\n"
    ),
}


class CheckPortTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="mutyx-check-")
        self.addCleanup(shutil.rmtree, self.directory, True)
        for name, source in SOURCES.items():
            self.write(name, source)

    def write(self, name: str, source: str) -> None:
        with open(
            os.path.join(self.directory, name), "w", encoding="utf-8", newline="\n"
        ) as stream:
            stream.write(source)

    def run_cli(self, arguments: list[str], color: str | None = None):
        environment = dict(os.environ)
        for name in ("MUTYX_FORCE_COLOR", "MUTYX_NO_COLOR", "NO_COLOR"):
            environment.pop(name, None)
        if color is not None:
            environment[color] = "1"
        return subprocess.run(
            [sys.executable, os.path.join(ROOT, "mutyx.py"), *arguments],
            cwd=self.directory,
            env=environment,
            capture_output=True,
            timeout=600,
        )

    def run_python(self, arguments: list[str], color: str | None = None):
        return self.run_cli(["check", *arguments], color)

    def run_port(self, arguments: list[str], color: str | None = None):
        return self.run_cli(
            [
                "run",
                os.path.join(ROOT, "bootstrap", "cli.mtyx"),
                "check",
                *arguments,
            ],
            color,
        )

    def assert_matches(self, arguments: list[str], color: str | None = None) -> None:
        python_result = self.run_python(arguments, color)
        port_result = self.run_port(arguments, color)
        self.assertEqual(port_result.returncode, python_result.returncode)
        self.assertEqual(port_result.stdout, python_result.stdout)
        self.assertEqual(port_result.stderr, python_result.stderr)

    def test_check_matches_python_for_each_source(self):
        for name in SOURCES:
            with self.subTest(source=name):
                self.assert_matches([name])
        self.assertEqual(glob.glob(os.path.join(self.directory, "*.mtyxc")), [])

    def test_forced_colour_matches(self):
        self.assert_matches(["hello.mtyx"], color="MUTYX_FORCE_COLOR")
        self.assert_matches(["tasks.mtyx"], color="MUTYX_FORCE_COLOR")
        self.assert_matches(["hello.mtyx"], color="MUTYX_NO_COLOR")

    def test_semantic_failure_matches(self):
        self.write(
            "broken.mtyx", 'entity count = 1\nentity label = "x"\ncount = label\n'
        )
        self.assert_matches(["broken.mtyx"])
        self.assert_matches(["broken.mtyx"], color="MUTYX_FORCE_COLOR")

    def test_usage_errors_match(self):
        cases = [
            [],
            ["hello.mtyx", "tasks.mtyx"],
            ["notes.txt"],
            ["-o"],
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_matches(arguments)

    def test_output_option_is_parsed_and_ignored(self):
        # cli.py's _check unpacks `paths, _, error`, so -o is accepted and has
        # no effect: no image is written.
        self.assert_matches(["hello.mtyx", "-o", "out.mtyxc"])
        self.assertFalse(os.path.exists(os.path.join(self.directory, "out.mtyxc")))


if __name__ == "__main__":
    unittest.main()
