"""Differential checks for MutyX LLVM target and linker argument selection."""

from __future__ import annotations

import os
import tempfile
import unittest

from compiler.llvm.toolchain import build_command, target_for
from tests.support import ROOT, run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


class LlvmToolchainPortTests(unittest.TestCase):
    def test_target_and_clang_arguments_match_python(self):
        cases = (
            ("windows", False),
            ("windows", True),
            ("linux", False),
            ("freebsd", False),
        )
        for target_name, gui in cases:
            with self.subTest(target=target_name, gui=gui):
                target = target_for(target_name)
                expected = build_command(
                    "clang-test",
                    target,
                    "runtime-test.c",
                    "module-test.ll",
                    "program-test.exe" if target.windows else "program-test",
                    gui=gui,
                )
                output = "program-test.exe" if target.windows else "program-test"
                driver = (
                    'include "bootstrap/llvm_toolchain.mtyx"\n'
                    "include collections\n"
                    "include core\n"
                    f'entity target = llvm_target("{target_name}")\n'
                    "entity args = llvm_build_arguments("
                    '"clang-test", target, "runtime-test.c", "module-test.ll", '
                    f'"{output}", {str(gui).lower()})\n'
                    'core.write(collections.join(args, "\\n"))\n'
                )
                actual, result, _ = run_source(
                    driver,
                    file="<llvm-toolchain-port>",
                )
                self.assertTrue(result.ok, result.error)
                self.assertEqual(actual.splitlines(), expected)

    def test_lld_discovery_uses_python_candidate_order_and_skips_directories(self):
        with tempfile.TemporaryDirectory(prefix="mutyx-lld-lookup-") as directory:
            os.mkdir(os.path.join(directory, "ld.lld"))
            chosen = os.path.join(directory, "ld.lld.exe")
            with open(chosen, "wb") as handle:
                handle.write(b"lld")
            driver = (
                'include "bootstrap/llvm_toolchain.mtyx"\n'
                "include core\n"
                f"core.write(llvm_find_lld({quote(directory)}))\n"
            )
            actual, result, _ = run_source(driver, file="<llvm-lld-discovery>")
            self.assertTrue(result.ok, result.error)
            self.assertEqual(actual, chosen)


if __name__ == "__main__":
    unittest.main()
