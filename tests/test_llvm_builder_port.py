"""Differential coverage for the first MutyX LLVM builder module."""

from __future__ import annotations

import unittest
import os
import subprocess
import sys

from compiler.llvm.builder import Module as PythonModule
from tests.support import ROOT, run_source


PORT_PROGRAM = r'''include "bootstrap/llvm_builder.mtyx"
include core
include collections

entity module = llvm_module_new("fixture.mtyx", "x86_64-unknown-linux-gnu")
collections.push(module.comments, "; builder parity fixture")
entity string_a = llvm_module_string_constant(module, "A\0λ\"\\")
entity string_b = llvm_module_string_constant(module, "A\0λ\"\\")
core.write(string_a + "|" + string_b + "\n")
llvm_module_declare(module, "i64", "external", ["i8* %name", "i64 %count"])
llvm_module_declare(module, "i64", "external", ["i8* %name", "i64 %count"])
entity fn = llvm_module_function(module, "fixture", "i64", ["i64 %left", "i64 %right"])
entity temporary = llvm_function_temp(module.functions[fn])
llvm_function_emit(module.functions[fn], temporary + " = add i64 %left, %right")
llvm_function_comment(module.functions[fn], "a comment")
entity exit_block = llvm_function_new_block(module.functions[fn], "exit")
entity exit_label = module.functions[fn].block_labels[exit_block]
llvm_function_terminate(module.functions[fn], "br label %" + exit_label)
llvm_function_start(module.functions[fn], exit_block)
llvm_function_emit(module.functions[fn], "ret i64 " + temporary)
llvm_function_ensure_block(module.functions[fn])
llvm_function_emit(module.functions[fn], "unreachable")
core.write(llvm_module_render(module))
'''


def python_fixture() -> tuple[str, str]:
    module = PythonModule("fixture.mtyx", "x86_64-unknown-linux-gnu")
    module.comments.append("; builder parity fixture")
    first = module.string_constant('A\0λ"\\')
    second = module.string_constant('A\0λ"\\')
    module.declare("i64", "external", ["i8* %name", "i64 %count"])
    module.declare("i64", "external", ["i8* %name", "i64 %count"])
    function = module.function(
        "fixture", "i64", [("i64", "%left"), ("i64", "%right")]
    )
    temporary = function.temp()
    function.emit(f"{temporary} = add i64 %left, %right")
    function.comment("a comment")
    exit_block = function.new_block("exit")
    function.terminate(f"br label %{exit_block.label}")
    function.start(exit_block)
    function.emit(f"ret i64 {temporary}")
    function.ensure_block()
    function.emit("unreachable")
    return first + "|" + second + "\n", module.render()


class LlvmBuilderPortTests(unittest.TestCase):
    def test_builder_symbols_and_rendered_module_match_python(self):
        expected_symbols, expected_ir = python_fixture()
        actual, _, _ = run_source(PORT_PROGRAM, file="<llvm-builder-port>")
        symbols, separator, ir = actual.partition("\n")
        self.assertEqual(separator, "\n")
        self.assertEqual(symbols + "\n", expected_symbols)
        self.assertEqual(ir, expected_ir)

    def test_builder_program_runs_as_a_native_executable(self):
        expected_symbols, expected_ir = python_fixture()
        fixture = os.path.join(ROOT, "tests", "fixtures", "llvm_builder_smoke.mtyx")
        result = subprocess.run(
            [sys.executable, os.path.join(ROOT, "mutyx.py"), "llvm", "run", fixture],
            cwd=ROOT,
            capture_output=True,
            timeout=180,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        output = result.stdout.decode("utf-8").replace("\r\n", "\n")
        self.assertTrue(output.endswith(expected_symbols + expected_ir), output[-2000:])

    def test_builder_state_errors_match_python(self):
        source = r'''include "bootstrap/llvm_builder.mtyx"
include core

entity block = llvm_block_new("entry")
block = llvm_block_terminate(block, "ret void")
block = llvm_block_emit(block, "unreachable")
core.write(block.error + "\n")

entity function = llvm_function_new("f", "void", [])
llvm_function_terminate(function, "ret void")
llvm_function_comment(function, "late comment")
core.write(function.error[0] + "\n")

entity invalid = llvm_function_new("g", "void", [])
llvm_function_start(invalid, 8)
core.write(invalid.error[0] + "\n")

entity module = llvm_module_new("errors.mtyx", "x86_64-unknown-linux-gnu")
entity empty = llvm_module_function(module, "empty", "void", [])
llvm_module_render(module)
core.write(module.error[0] + "\n")
'''
        actual, _, _ = run_source(source, file="<llvm-builder-errors>")
        self.assertEqual(
            actual,
            "instruction emitted after a terminator in block 'entry'\n"
            "comment after a terminator in block 'entry'\n"
            "unknown block index 8\n"
            "block 'entry' has no instructions\n",
        )

    def test_error_text_matches_python_builder(self):
        block = PythonModule("x", "triple")
        function = block.function("f", "void", [])
        function.terminate("ret void")
        with self.assertRaisesRegex(Exception, "already has a terminator"):
            function.terminate("ret void")
        with self.assertRaisesRegex(Exception, "instruction emitted after"):
            function.emit("unreachable")


if __name__ == "__main__":
    unittest.main()
