"""End-to-end LLVM build through the MutyX CLI implementation."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

from compiler.llvm import find_clang
from tests.support import ROOT


class CliLlvmBuildPortTests(unittest.TestCase):
    def test_mutyx_cli_llvm_info_matches_python(self):
        expected = subprocess.run(
            [sys.executable, "mutyx.py", "llvm", "info"],
            cwd=ROOT,
            capture_output=True,
            timeout=30,
        )
        actual = subprocess.run(
            [sys.executable, "mutyx.py", "run", "bootstrap/cli.mtyx", "llvm", "info"],
            cwd=ROOT,
            capture_output=True,
            timeout=120,
        )
        self.assertEqual(actual.returncode, expected.returncode)
        self.assertEqual(actual.stdout, expected.stdout)
        self.assertEqual(actual.stderr, expected.stderr)

    def test_mutyx_cli_builds_and_runs_a_native_program(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        with tempfile.TemporaryDirectory(prefix="mutyx-cli-llvm-") as directory:
            source = os.path.join(directory, "hello.mtyx")
            suffix = ".exe" if os.name == "nt" else ""
            output = os.path.join(directory, "mutyx-hello" + suffix)
            reference_output = os.path.join(directory, "python-hello" + suffix)
            with open(source, "w", encoding="utf-8", newline="\n") as handle:
                handle.write('display "native hello"\n')
            build = subprocess.run(
                [
                    sys.executable,
                    "mutyx.py",
                    "run",
                    "bootstrap/cli.mtyx",
                    "llvm",
                    "build",
                    source,
                    "-o",
                    output,
                    "--keep-ir",
                ],
                cwd=ROOT,
                capture_output=True,
                timeout=240,
            )
            self.assertEqual(
                build.returncode,
                0,
                (build.stdout + build.stderr).decode("utf-8", "replace"),
            )
            self.assertTrue(os.path.isfile(output))
            self.assertTrue(os.path.isfile(os.path.splitext(output)[0] + ".ll"))
            self.assertIn(b"MUTYX LLVM BUILD OK", build.stdout)
            reference = subprocess.run(
                [
                    sys.executable,
                    "mutyx.py",
                    "llvm",
                    "build",
                    source,
                    "-o",
                    reference_output,
                    "--keep-ir",
                ],
                cwd=ROOT,
                capture_output=True,
                timeout=240,
            )
            self.assertEqual(
                reference.returncode,
                0,
                (reference.stdout + reference.stderr).decode("utf-8", "replace"),
            )
            self.assertEqual(
                build.stdout.replace(output.encode(), b"<binary>").replace(
                    os.path.splitext(output)[0].encode(), b"<base>"
                ),
                reference.stdout.replace(reference_output.encode(), b"<binary>").replace(
                    os.path.splitext(reference_output)[0].encode(), b"<base>"
                ),
            )
            self.assertEqual(os.path.getsize(output), os.path.getsize(reference_output))
            with open(os.path.splitext(output)[0] + ".ll", "rb") as handle:
                mutyx_ir = handle.read()
            with open(os.path.splitext(reference_output)[0] + ".ll", "rb") as handle:
                self.assertEqual(mutyx_ir, handle.read())
            native = subprocess.run([output], capture_output=True, timeout=30)
            self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
            self.assertEqual(native.stdout, b"native hello\n")
            reference_native = subprocess.run(
                [reference_output], capture_output=True, timeout=30
            )
            self.assertEqual(reference_native.returncode, native.returncode)
            self.assertEqual(reference_native.stdout, native.stdout)
            self.assertEqual(reference_native.stderr, native.stderr)

    def test_mutyx_cli_run_returns_the_native_program_exit_code(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        with tempfile.TemporaryDirectory(prefix="mutyx-cli-llvm-run-") as directory:
            source = os.path.join(directory, "exit.mtyx")
            with open(source, "w", encoding="utf-8", newline="\n") as handle:
                handle.write('include system\ndisplay "ran natively"\nsystem.exit(9)\n')
            result = subprocess.run(
                [
                    sys.executable,
                    "mutyx.py",
                    "run",
                    "bootstrap/cli.mtyx",
                    "llvm",
                    "run",
                    source,
                    "--keep-ir",
                ],
                cwd=ROOT,
                capture_output=True,
                timeout=240,
            )
            self.assertEqual(result.returncode, 9, result.stderr.decode("utf-8", "replace"))
            self.assertIn(b"MUTYX LLVM RUN", result.stdout)
            self.assertIn(b"ran natively\n", result.stdout.replace(b"\r\n", b"\n"))
            binary_line = next(
                line for line in result.stdout.decode("utf-8", "replace").splitlines()
                if line.startswith("  binary : ")
            )
            binary_path = binary_line.removeprefix("  binary : ")
            self.assertFalse(os.path.exists(binary_path))
            self.assertFalse(os.path.exists(os.path.splitext(binary_path)[0] + ".ll"))


if __name__ == "__main__":
    unittest.main()
