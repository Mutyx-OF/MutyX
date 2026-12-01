"""Tests for the shell-free process capability used by native toolchains."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import ROOT, compile_program, run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


class SystemRunTests(unittest.TestCase):
    def test_captures_status_stdout_and_stderr_without_shell(self):
        argv = [
            sys.executable,
            "-c",
            "import sys; print('out'); print('err', file=sys.stderr); sys.exit(7)",
        ]
        literal = "[" + ", ".join(quote(value) for value in argv) + "]"
        source = (
            "include system\n"
            "include core\n"
            f"entity result = system.run({literal})\n"
            'display core.to_text(result) + "|" + system.process_stdout() + "|" + system.process_stderr()\n'
            'display core.to_text(system.process_started())\n'
        )
        stdout, result, _ = run_source(source, file="<system-run>")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(stdout, "7|out\n|err\n\ntrue\n")

    def test_mutyx_interpreter_dispatches_system_run_from_bytecode(self):
        command = [sys.executable, "-c", "print('guest process')"]
        literal = "[" + ", ".join(quote(value) for value in command) + "]"
        source = (
            "include system\n"
            "include core\n"
            f"entity result = system.run({literal})\n"
            "display core.to_text(result)\n"
            "display system.process_stdout()\n"
            "display system.process_stderr()\n"
            "display core.to_text(system.process_started())\n"
        )
        image = compile_program(source, file="<system-run-guest>").to_bytes()
        with tempfile.TemporaryDirectory(prefix="mutyx-system-run-") as directory:
            image_path = os.path.join(directory, "guest.mtyxc")
            Path(image_path).write_bytes(image)
            result = subprocess.run(
                [
                    sys.executable,
                    "mutyx.py",
                    "run",
                    "bootstrap/cli.mtyx",
                    "run",
                    image_path,
                ],
                cwd=ROOT,
                capture_output=True,
                timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        output = result.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        self.assertEqual(output, "0\nguest process\n\n\ntrue\n")

    def test_missing_program_returns_a_launch_failure_status(self):
        source = (
            "include system\n"
            "include core\n"
            'entity result = system.run(["mutyx-program-that-does-not-exist-92741"])\n'
            'display core.to_text(result) + "|" + system.process_stderr() + "|" + core.to_text(system.process_started())\n'
        )
        stdout, result, _ = run_source(source, file="<system-run-missing>")
        self.assertTrue(result.ok, result.error)
        self.assertTrue(stdout.startswith("-1|"))
        self.assertTrue(stdout.rstrip().endswith("false"))
        self.assertGreater(len(stdout), 4)

    def test_run_until_returns_output_at_marker_and_marks_process_started(self):
        argv = [
            sys.executable,
            "-c",
            "import time; print('started', flush=True); time.sleep(5)",
        ]
        literal = "[" + ", ".join(quote(value) for value in argv) + "]"
        source = (
            "include system\ninclude core\n"
            f"entity result = system.run_until({literal}, \"started\", 5000)\n"
            'display core.to_text(result) + "|" + system.process_stdout() + "|" + core.to_text(system.process_started())\n'
        )
        stdout, result, _ = run_source(source, file="<system-run-timeout>")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(stdout.replace("\r\n", "\n"), "0|started\n|true\n")


if __name__ == "__main__":
    unittest.main()
