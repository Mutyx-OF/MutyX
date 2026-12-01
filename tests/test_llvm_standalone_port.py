"""The LLVM-hosted pipeline self-compiles without Python at run time."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compiler.llvm import find_clang
from compiler.pipeline import compile_file
from tests.support import ROOT


class StandaloneCompilerTests(unittest.TestCase):
    def test_native_pipeline_self_compiles_byte_for_byte(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")

        timestamp = "2026-01-01T00:00:00+00:00"
        with tempfile.TemporaryDirectory(prefix="mutyx-standalone-") as directory:
            standalone = os.path.join(ROOT, "bootstrap", "standalone.mtyx")
            executable = os.path.join(directory, "mutyx-standalone.exe")
            native_image = os.path.join(directory, "self-built.mtyxc")
            python_image = os.path.join(directory, "reference.mtyxc")

            build = subprocess.run(
                [
                    sys.executable,
                    "mutyx.py",
                    "llvm",
                    "build",
                    standalone,
                    "-o",
                    executable,
                ],
                cwd=ROOT,
                capture_output=True,
                timeout=180,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))

            environment = dict(os.environ)
            environment["MUTYX_COMPILED_AT"] = timestamp
            source_arg = standalone.replace("\\", "/")
            native_arg = native_image.replace("\\", "/")
            native = subprocess.run(
                [executable, source_arg, "-o", native_arg],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                timeout=600,
            )
            self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))

            reference = compile_file(standalone, compiled_at=timestamp)
            self.assertTrue(reference.ok, reference.diagnostics.render())
            assert reference.program is not None
            Path(python_image).write_bytes(reference.program.to_bytes())
            self.assertEqual(Path(native_image).read_bytes(), Path(python_image).read_bytes())

            inspect = subprocess.run(
                [sys.executable, "mutyx.py", "inspect", native_image],
                cwd=ROOT,
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(inspect.returncode, 0, inspect.stderr.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
