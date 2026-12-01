"""Differential test: `mutyx build` through `bootstrap/cli.mtyx` vs `cli.py`.

Both CLIs run as subprocesses in the same temporary directory, so every path
they print is the same string.  The comparison is literal: exit code, stdout,
stderr and the image bytes.

Python's CLI stamps the image with the clock, so the harness first builds with
Python, reads ``compiled_at`` out of the metadata, and gives the port the same
value through ``MUTYX_COMPILED_AT``.  That makes the two images comparable
byte for byte instead of "identical except the timestamp".

Scope notes that follow from the ported CLI's own documentation: failure
output is compared without colour (the port renders the pipeline's plain
report), a missing source file is a VM runtime error rather than a MTX3001
diagnostic, and the missing-directory message is compared after normalising
the separator Python's ``abspath`` introduces on Windows.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import ROOT

COMPILED_AT = re.compile(rb'"compiled_at":"([^"]+)"')

SOURCES = {
    "hello.mtyx": 'display "Hello, MutyX!"\n',
    "tasks.mtyx": (
        "task twice(n: Number) -> Number {\n"
        "    return n * 2\n"
        "}\n"
        "\n"
        "display core.to_text(twice(21))\n"
    ),
    "shapes.mtyx": (
        "structure Point {\n"
        "    x: Number,\n"
        "    y: Number\n"
        "}\n"
        "\n"
        "entity p = Point(3, 4)\n"
        "display core.to_text(p.x + p.y)\n"
    ),
    "i64_min.mtyx": "display -9223372036854775808\n",
}


def image_for(arguments: list[str]) -> str:
    """The output path Python's `build` would choose for *arguments*."""
    output = ""
    paths: list[str] = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in ("-o", "--output"):
            output = arguments[index + 1]
            index += 2
        else:
            paths.append(argument)
            index += 1
    if output:
        return output
    return os.path.splitext(paths[0])[0] + ".mtyxc"


class BuildPortTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="mutyx-build-")
        self.addCleanup(shutil.rmtree, self.directory, True)
        for name, source in SOURCES.items():
            self.write(name, source)
        os.mkdir(os.path.join(self.directory, "out"))

    def write(self, name: str, source: str) -> None:
        with open(
            os.path.join(self.directory, name), "w", encoding="utf-8", newline="\n"
        ) as stream:
            stream.write(source)

    def run_cli(self, arguments: list[str], color: str | None = None, **extra):
        environment = dict(os.environ)
        for name in ("MUTYX_FORCE_COLOR", "MUTYX_NO_COLOR", "NO_COLOR"):
            environment.pop(name, None)
        if color is not None:
            environment[color] = "1"
        environment.update(extra)
        command = [
            sys.executable,
            os.path.join(ROOT, "mutyx.py"),
            *arguments,
        ]
        return subprocess.run(
            command,
            cwd=self.directory,
            env=environment,
            capture_output=True,
            timeout=600,
        )

    def run_python(self, arguments: list[str], color: str | None = None):
        return self.run_cli(["build", *arguments], color)

    def run_port(self, arguments: list[str], color: str | None = None, stamp=None):
        extra = {"MUTYX_COMPILED_AT": stamp} if stamp is not None else {}
        return self.run_cli(
            [
                "run",
                os.path.join(ROOT, "bootstrap", "cli.mtyx"),
                "build",
                *arguments,
            ],
            color,
            **extra,
        )

    def compare(self, arguments: list[str], color: str | None = None) -> None:
        """Build with both CLIs and compare everything they produce."""
        target = image_for(arguments)
        python_result = self.run_python(arguments, color)
        self.assertEqual(
            python_result.returncode,
            0,
            python_result.stderr.decode("utf-8", "replace"),
        )
        with open(os.path.join(self.directory, target), "rb") as stream:
            expected_image = stream.read()
        match = COMPILED_AT.search(expected_image)
        self.assertIsNotNone(match, "the image has no compiled_at metadata")
        stamp = match.group(1).decode("utf-8")

        port_result = self.run_port(arguments, color, stamp)
        self.assertEqual(port_result.returncode, python_result.returncode)
        self.assertEqual(port_result.stdout, python_result.stdout)
        self.assertEqual(port_result.stderr, python_result.stderr)
        with open(os.path.join(self.directory, target), "rb") as stream:
            port_image = stream.read()
        self.assertEqual(port_image, expected_image)

    def test_build_matches_python_for_each_source(self):
        for name in SOURCES:
            with self.subTest(source=name):
                self.compare([name])

    def test_custom_output_path_matches(self):
        self.compare(["hello.mtyx", "-o", "out/custom.mtyxc"])
        self.assertTrue(
            os.path.exists(os.path.join(self.directory, "out", "custom.mtyxc"))
        )

    def test_forced_colour_matches(self):
        self.compare(["hello.mtyx"], color="MUTYX_FORCE_COLOR")
        self.compare(["tasks.mtyx"], color="MUTYX_FORCE_COLOR")
        self.compare(["hello.mtyx"], color="MUTYX_NO_COLOR")

    def test_compile_failure_matches(self):
        self.write("broken.mtyx", 'entity count = 1\nentity label = "x"\ncount = label\n')
        python_result = self.run_python(["broken.mtyx"])
        port_result = self.run_port(["broken.mtyx"])
        self.assertEqual(port_result.returncode, python_result.returncode)
        self.assertEqual(port_result.stdout, python_result.stdout)
        self.assertEqual(port_result.stderr, python_result.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.directory, "broken.mtyxc")))
        self.compare_failure_color("broken.mtyx")

    def compare_failure_color(self, name: str) -> None:
        python_result = self.run_python([name], color="MUTYX_FORCE_COLOR")
        port_result = self.run_port([name], color="MUTYX_FORCE_COLOR")
        self.assertEqual(port_result.returncode, python_result.returncode)
        self.assertEqual(port_result.stdout, python_result.stdout)
        self.assertEqual(port_result.stderr, python_result.stderr)

    def test_usage_errors_match(self):
        cases = [
            [],
            ["hello.mtyx", "tasks.mtyx"],
            ["notes.txt"],
            ["hello.mtyx", "-o"],
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                python_result = self.run_python(arguments)
                port_result = self.run_port(arguments)
                self.assertEqual(port_result.returncode, 2)
                self.assertEqual(port_result.returncode, python_result.returncode)
                self.assertEqual(port_result.stdout, python_result.stdout)
                self.assertEqual(port_result.stderr, python_result.stderr)

    def test_missing_output_directory_message_matches(self):
        missing = os.path.join(self.directory, "missing", "out.mtyxc").replace("\\", "/")
        python_result = self.run_python(["hello.mtyx", "-o", missing])
        port_result = self.run_port(["hello.mtyx", "-o", missing])
        self.assertEqual(port_result.returncode, 1)
        self.assertEqual(port_result.returncode, python_result.returncode)
        self.assertEqual(port_result.stdout, python_result.stdout)
        # Python's write_bytecode absolutises the directory, which turns the
        # separators into backslashes on Windows; the path itself is the same.
        normalised = python_result.stderr.replace(b"\\", b"/")
        self.assertEqual(port_result.stderr, normalised)


if __name__ == "__main__":
    unittest.main()
