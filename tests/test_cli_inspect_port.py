"""Differential test: `mutyx inspect` through `bootstrap/cli.mtyx` vs `cli.py`.

The listing formatter lives in `bootstrap/listing.mtyx`, so the contract here
is the whole of cli.py's `_inspect`: the `-f/--function` argument loop, the
usage errors, the `MUTYX INSPECT` header block, the per-function filter, the
loader diagnostics for a rejected image, and the instruction listing itself
(offsets, opcode and operand columns, the `; line N` comment, and Python's
`repr` for constant pool entries - including quote selection and the \\t \\n
\\r \\xNN escapes).

Both CLIs run in the same temporary directory, so every path they print is
the same string, and the timestamp `compile_file` stamps into the metadata is
never printed, so nothing needs normalising.  A `.mtyxc` case inspects an
image Python itself built, so the port reads Python's bytes, not its own.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import ROOT

SOURCES = {
    "hello.mtyx": 'display "Hello, MutyX!"\n',
    # One constant of each pool tag the compiler emits, a Decimal among them
    # (its pool entry is the IEEE-754 pattern, rendered back with repr).
    "values.mtyx": (
        "entity answer = 42\n"
        "entity ratio = 1.5\n"
        "entity drop = -2.25\n"
        "entity flag = true\n"
        'display core.to_text(answer) + " " + core.to_text(ratio)'
        ' + " " + core.to_text(drop) + " " + core.to_text(flag)\n'
    ),
    # Three functions (script plus two tasks), a structure, a list, both call
    # kinds and the field/list opcodes - so the filter has something to pick.
    "shapes.mtyx": (
        "include collections\n"
        "\n"
        "structure Point {\n"
        "    x: Number,\n"
        "    y: Number\n"
        "}\n"
        "\n"
        "task build(x: Number, y: Number) -> Point {\n"
        "    return Point(x, y)\n"
        "}\n"
        "\n"
        "task total(point: Point) -> Number {\n"
        "    return point.x + point.y\n"
        "}\n"
        "\n"
        "entity values: Number[] = []\n"
        "collections.push(values, 3)\n"
        "collections.push(values, 4)\n"
        "entity point = build(1, 2)\n"
        'display core.to_text(total(point)) + " " + core.to_text(collections.length(values))\n'
    ),
    # What Python's repr has to reproduce: both quote kinds (so it picks "),
    # an escaped backslash, a tab, a newline and U+0000.
    "escapes.mtyx": (
        'display "it\'s \\"quoted\\" and a \\\\ backslash"\n'
        'display "don\'t"\n'
        'display "tab:\\there"\n'
        'display "line\\nbreak"\n'
        'display "nul:\\0end"\n'
    ),
    # Python repr leaves printable Unicode literal but escapes separators and
    # format controls; exercise BMP and supplementary-plane characters too.
    "unicode.mtyx": (
        'display "caf\u00e9 \u4e16\u754c \U0001f642"\n'
        'display "a\u00a0b\u200dc"\n'
        'display "combining: e\u0301"\n'
    ),
}


class InspectPortTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="mutyx-inspect-")
        self.addCleanup(shutil.rmtree, self.directory, True)
        for name, source in SOURCES.items():
            self.write(name, source)

    def write(self, name: str, source: str) -> None:
        with open(
            os.path.join(self.directory, name), "w", encoding="utf-8", newline="\n"
        ) as stream:
            stream.write(source)

    def write_bytes(self, name: str, data: bytes) -> None:
        with open(os.path.join(self.directory, name), "wb") as stream:
            stream.write(data)

    def read_bytes(self, name: str) -> bytes:
        with open(os.path.join(self.directory, name), "rb") as stream:
            return stream.read()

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
        return self.run_cli(["inspect", *arguments], color)

    def run_port(self, arguments: list[str], color: str | None = None):
        return self.run_cli(
            [
                "run",
                os.path.join(ROOT, "bootstrap", "cli.mtyx"),
                "inspect",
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

    def build_image(self, source: str) -> str:
        """Build *source* with Python's CLI; return the image's file name."""
        built = self.run_cli(["build", source])
        self.assertEqual(built.returncode, 0, built.stderr.decode("utf-8", "replace"))
        return os.path.splitext(source)[0] + ".mtyxc"

    def test_inspect_matches_python_for_each_source(self):
        for name in SOURCES:
            with self.subTest(source=name):
                self.assert_matches([name])

    def test_function_filter_matches(self):
        self.assert_matches(["shapes.mtyx", "-f", "0"])
        self.assert_matches(["-f", "1", "shapes.mtyx"])
        self.assert_matches(["shapes.mtyx", "--function", "2"])
        # Python's int() strips the whitespace, so the port's does too.
        self.assert_matches(["-f", " 1 ", "shapes.mtyx"])
        self.assert_matches(["shapes.mtyx", "-f", "0_1"])
        self.assert_matches(["-f", "\u0661", "shapes.mtyx"])

    def test_bytecode_image_matches(self):
        image = self.build_image("shapes.mtyx")
        self.assert_matches([image])
        self.assert_matches([image, "-f", "2"])
        self.assert_matches([image, "--function", "0"])

    def test_colour_matches(self):
        self.assert_matches(["shapes.mtyx"], color="MUTYX_FORCE_COLOR")
        self.assert_matches(["values.mtyx"], color="MUTYX_FORCE_COLOR")
        self.assert_matches(["shapes.mtyx"], color="MUTYX_NO_COLOR")
        self.assert_matches(
            ["shapes.mtyx", "--no-color"], color="MUTYX_FORCE_COLOR"
        )

    def test_usage_errors_match(self):
        cases = [
            [],
            ["shapes.mtyx", "values.mtyx"],
            ["notes.txt"],
            ["-f"],
            ["-f", "x", "shapes.mtyx"],
            ["-f", "_1", "shapes.mtyx"],
            ["-f", "1_", "shapes.mtyx"],
            ["-f", "1__0", "shapes.mtyx"],
            ["-f", "9", "shapes.mtyx"],
            ["-f", "-1", "shapes.mtyx"],
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_matches(arguments)

    def test_compile_failure_matches(self):
        self.write(
            "broken.mtyx", 'entity count = 1\nentity label = "x"\ncount = label\n'
        )
        self.assert_matches(["broken.mtyx"])

    def test_loader_errors_match(self):
        image = self.read_bytes(self.build_image("shapes.mtyx"))
        # A body byte flip keeps the magic and the trailer, so the checksum is
        # what fails - Python and the port word that case identically.
        corrupt = bytearray(image)
        corrupt[60] ^= 0xFF
        self.write_bytes("short.mtyxc", b"hi")
        self.write_bytes("magic.mtyxc", b"XXXX" + b"\0" * 60)
        self.write_bytes("trailer.mtyxc", b"MTXC" + b"\0" * 60)
        self.write_bytes("corrupt.mtyxc", bytes(corrupt))

        for name in ("short.mtyxc", "magic.mtyxc", "trailer.mtyxc"):
            with self.subTest(image=name):
                self.assert_matches([name])
        self.assert_matches(["corrupt.mtyxc"])
        self.assert_matches(["corrupt.mtyxc"], color="MUTYX_FORCE_COLOR")


if __name__ == "__main__":
    unittest.main()
