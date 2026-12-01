"""Differential test: `mutyx help` and `mutyx version` vs `cli.py`.

Both commands are static text, so the whole contract is exit code, stdout and
stderr - compared byte for byte with colour on and off.  The same test covers
the no-argument case (help on stdout, exit 0), the `-h`/`-v` aliases, an
unknown command (error block, blank line and help on stderr, exit 2) and
`--no-color` being stripped from the argument list even when colour is forced.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

from tests.support import ROOT

VERSION = os.path.join(ROOT, "mutyx.py")
CLI_PORT = os.path.join(ROOT, "bootstrap", "cli.mtyx")


class VersionHelpPortTests(unittest.TestCase):
    def run_cli(self, arguments: list[str], environment_extra: dict[str, str] | None = None):
        environment = dict(os.environ)
        for name in ("MUTYX_FORCE_COLOR", "MUTYX_NO_COLOR", "NO_COLOR"):
            environment.pop(name, None)
        if environment_extra:
            environment.update(environment_extra)
        return subprocess.run(
            [sys.executable, VERSION, *arguments],
            env=environment,
            capture_output=True,
            timeout=600,
        )

    def run_python(self, arguments: list[str], environment_extra: dict[str, str] | None = None):
        return self.run_cli(arguments, environment_extra)

    def run_port(self, arguments: list[str], environment_extra: dict[str, str] | None = None):
        return self.run_cli(["run", CLI_PORT, *arguments], environment_extra)

    def assert_matches(self, arguments: list[str], environment_extra: dict[str, str] | None = None) -> None:
        python_result = self.run_python(arguments, environment_extra)
        port_result = self.run_port(arguments, environment_extra)
        self.assertEqual(port_result.returncode, python_result.returncode, arguments)
        self.assertEqual(port_result.stdout, python_result.stdout, arguments)
        self.assertEqual(port_result.stderr, python_result.stderr, arguments)

    def test_help_and_version_without_colour(self):
        for arguments in (
            [],
            ["help"],
            ["-h"],
            ["--help"],
            ["version"],
            ["-v"],
            ["--version"],
            ["version", "extra", "arguments"],
        ):
            with self.subTest(arguments=arguments):
                self.assert_matches(arguments)

    def test_help_and_version_with_forced_colour(self):
        forced = {"MUTYX_FORCE_COLOR": "1"}
        for arguments in ([], ["help"], ["version"], ["-v"]):
            with self.subTest(arguments=arguments):
                self.assert_matches(arguments, forced)

    def test_colour_can_be_turned_off_from_the_environment(self):
        for environment_extra in ({"MUTYX_NO_COLOR": "1"}, {"NO_COLOR": "1"}):
            with self.subTest(environment=environment_extra):
                self.assert_matches(["help"], environment_extra)
                self.assert_matches(["version"], environment_extra)

    def test_unknown_command_prints_help_on_stderr(self):
        self.assert_matches(["nonsense"])
        self.assert_matches(["nonsense"], {"MUTYX_FORCE_COLOR": "1"})

    def test_no_color_argument_is_stripped_before_dispatch(self):
        forced = {"MUTYX_FORCE_COLOR": "1"}
        self.assert_matches(["--no-color"], forced)
        self.assert_matches(["--no-color", "help"], forced)
        self.assert_matches(["version", "--no-color"], forced)


if __name__ == "__main__":
    unittest.main()
