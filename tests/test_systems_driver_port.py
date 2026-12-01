"""Differential source-to-image checks for the MutyX Systems driver."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from systems.compiler.driver import compile_native_source
from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def systems_driver_source(source: str, target: str, output_path: Path) -> str:
    module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_driver.mtyx"
    return (
        f"include {quote(str(module))}\n"
        "include filesystem\ninclude core\n"
        f"entity result = systems_driver_compile({quote(source)}, \"<native-driver>\", {quote(target)})\n"
        f"filesystem.write_bytes({quote(str(output_path))}, result.image)\n"
        'display core.to_text(result.ok) + "|" + core.to_text(result.entry) + "|" + core.to_text(result.code_size)\n'
        "loop each result.diagnostics as diagnostic {\n"
        '    display diagnostic.code + "|" + core.to_text(diagnostic.line) + "|" + core.to_text(diagnostic.column) + "|" + diagnostic.message + "|" + diagnostic.suggestion\n'
        "}\n"
    )


def python_diagnostic_rows(compilation) -> list[str]:
    return [
        f"{item.code}|{item.line}|{item.column}|{item.message}|{item.suggestion or ''}"
        for item in compilation.diagnostics.diagnostics
    ]


class SystemsDriverPortTests(unittest.TestCase):
    def test_i386_source_to_image_matches_python(self):
        source = (
            "task add(left: Number, right: Number) -> Number {\n"
            "    return left + right\n"
            "}\n"
            "entity result = add(17, 25)\n"
            "display \"Systems\"\n"
            "display result\n"
        )
        self._assert_image_parity(source, "i386")

    def test_x86_64_source_to_image_matches_python(self):
        source = (
            "task scale(value: Number) -> Number { return value * 3 }\n"
            "entity result = scale(4294967296)\n"
            "display result\n"
        )
        self._assert_image_parity(source, "x86_64")

    def _assert_image_parity(self, source: str, target: str):
        expected = compile_native_source(source, file="<native-driver>", target=target)
        self.assertTrue(expected.ok, expected.diagnostics.render())
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-driver-") as directory:
            image_path = Path(directory) / "native.elf"
            stdout, result, _ = run_source(
                systems_driver_source(source, target, image_path),
                file="<systems-driver-port>",
            )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(image_path.read_bytes(), expected.program.image())
            self.assertEqual(stdout, f"true|{expected.program.linked.entry}|{expected.program.linked.code_size}\n")

    def test_checker_and_target_diagnostics_match_python(self):
        for source, target in (
            ("entity number: Number = true\n", "i386"),
            ("display 1\n", "mips"),
            ('display "π"\n', "i386"),
        ):
            with self.subTest(target=target):
                expected = compile_native_source(source, file="<native-driver>", target=target)
                self.assertFalse(expected.ok)
                with tempfile.TemporaryDirectory(prefix="mutyx-systems-driver-error-") as directory:
                    image_path = Path(directory) / "no-image.elf"
                    stdout, result, _ = run_source(
                        systems_driver_source(source, target, image_path),
                        file="<systems-driver-error>",
                    )
                    self.assertTrue(result.ok, result.error)
                    expected_rows = python_diagnostic_rows(expected)
                    self.assertEqual(stdout.splitlines(), ["false|0|0", *expected_rows])
                    self.assertEqual(image_path.read_bytes(), b"")


if __name__ == "__main__":
    unittest.main()
