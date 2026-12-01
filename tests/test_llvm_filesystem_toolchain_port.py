"""Native and managed parity for temporary-file operations used by CLI tools."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest

from compiler.llvm import compile_program as compile_llvm
from compiler.llvm import generate_module, host_target_name, target_for
from compiler.pipeline import compile_source
from tests.support import run_source


class LlvmFilesystemToolchainTests(unittest.TestCase):
    def test_file_size_and_remove_match_managed_runtime_and_cross_compile(self):
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-fs-") as directory:
            path = os.path.join(directory, "native-temp-probe")
            literal = '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'
            source = (
                "include filesystem\n"
                "include core\n"
                f"filesystem.write_text({literal}, \"runtime-payload\")\n"
                f"display core.to_text(filesystem.file_size({literal}))\n"
                f"filesystem.remove_file({literal})\n"
                f"display core.to_text(filesystem.exists({literal}))\n"
            )
            expected, managed, _ = run_source(source, file="<llvm-filesystem-toolchain>")
            self.assertTrue(managed.ok, managed.error)
            self.assertEqual(expected.splitlines(), ["15", "false"])
            compiled = compile_source(source, file="<llvm-filesystem-toolchain>", emit_bytecode=False)
            self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
            assert compiled.analysis is not None
            for target_name in ("windows", "linux", "freebsd"):
                target = target_for(target_name)
                assert target is not None
                module = generate_module(
                    compiled.analysis,
                    file="filesystem.mtyx",
                    triple=target.triple,
                )
                output = os.path.join(directory, "filesystem-" + target_name + target.suffix)
                build = compile_llvm(
                    module,
                    output,
                    target,
                    source_name="filesystem.mtyx",
                )
                self.assertTrue(os.path.isfile(build.output))
                if target_name == host_target_name():
                    native = subprocess.run(
                        [output], cwd=directory, capture_output=True, timeout=30
                    )
                    self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
                    native_output = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                    self.assertEqual(native_output, expected)
            self.assertFalse(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
