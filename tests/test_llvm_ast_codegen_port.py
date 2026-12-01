"""Differential checks for the MutyX AST-to-LLVM lowering entry points."""

from __future__ import annotations

import unittest
import subprocess
import os
import sys
import tempfile
from pathlib import Path

from compiler.llvm import find_clang
from compiler.llvm.backend import LLVMLowerer, SUPPORTED_BUILTINS
from compiler.llvm.builder import Module
from compiler.pipeline import compile_source
import stdlib
from compiler.llvm.toolchain import compile_program, target_for
from tests.support import ROOT, run_source


SOURCE_PROGRAM = '''
structure Point {
    x: Number,
    y: Decimal
}

entity left = 2
entity right = 5
entity ratio: Decimal = 1.25
entity widened: Decimal = left
display ratio + widened
display total(left, right)
entity values: Number[] = [left, right]
display values[1]
values[1] = left
loop each values as item {
    when item == 5 { continue }
    display item
}
entity point = Point(left, ratio)
display point.x
point.x += right
display point.x
entity counter = 0
loop 3 {
    counter += 1
    when counter == 2 {
        continue
    }
}
display counter
loop {
    counter += 1
    break
}
when left < right and right > 0 {
    display left + right
} else {
    display 0
}

task total(a: Number, b: Number) -> Number {
    return a + b
}
'''


def mutyx_literal(value: str) -> str:
    return (
        '"'
        + value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        + '"'
    )


def mutyx_driver() -> str:
    return (
        'include "bootstrap/pipeline.mtyx"\n'
        'include "bootstrap/llvm_ast_codegen.mtyx"\n'
        "include core\n"
        f"entity front = front_end({mutyx_literal(SOURCE_PROGRAM)}, "
        '"fixture.mtyx", "/")\n'
        'entity module = llvm_ast_lower_work(front.work, "fixture.mtyx", '
        '"x86_64-unknown-linux-gnu")\n'
        "core.write(llvm_ast_render_functions(module))\n"
    )


class LlvmAstCodegenPortTests(unittest.TestCase):
    def test_registered_builtin_names_are_all_lowered(self):
        registered = {
            function.qualified_name
            for module in stdlib.MODULES.values()
            for function in module.values()
        }
        self.assertEqual(len(registered), 129)
        self.assertEqual(len(SUPPORTED_BUILTINS), len(set(SUPPORTED_BUILTINS)))
        self.assertEqual(set(SUPPORTED_BUILTINS), registered)

    def test_managed_cli_emits_llvm_ir_to_requested_file(self):
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-ir-cli-") as directory:
            source_path = Path(directory) / "tiny.mtyx"
            output_path = Path(directory) / "tiny.ll"
            source_path.write_text('display "from MutyX IR"\n', encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    str(Path(ROOT) / "mutyx.py"),
                    "run",
                    str(Path(ROOT) / "bootstrap" / "cli.mtyx"),
                    "llvm",
                    "ir",
                    str(source_path),
                    "--target",
                    "linux",
                    "-o",
                    str(output_path),
                ],
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("LLVM IR OK", result.stdout)
            ir_text = output_path.read_text(encoding="utf-8")
            self.assertIn('source_filename = "tiny.mtyx"', ir_text)
            self.assertIn('target triple = "x86_64-unknown-linux-gnu"', ir_text)
            self.assertIn('c"from MutyX IR\\00"', ir_text)

    def test_missing_llvm_ir_source_matches_python_cli_diagnostic(self):
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-ir-missing-") as directory:
            source_path = str(Path(directory) / "missing.mtyx")
            environment = dict(os.environ)
            for variable in ("MUTYX_FORCE_COLOR", "MUTYX_NO_COLOR", "NO_COLOR"):
                environment.pop(variable, None)
            python_result = subprocess.run(
                [sys.executable, str(Path(ROOT) / "mutyx.py"), "llvm", "ir", source_path],
                cwd=directory,
                env=environment,
                capture_output=True,
                timeout=30,
            )
            port_result = subprocess.run(
                [
                    sys.executable,
                    str(Path(ROOT) / "mutyx.py"),
                    "run",
                    str(Path(ROOT) / "bootstrap" / "cli.mtyx"),
                    "llvm",
                    "ir",
                    source_path,
                ],
                cwd=directory,
                env=environment,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(port_result.returncode, python_result.returncode)
            self.assertEqual(port_result.stdout, python_result.stdout)
            self.assertEqual(port_result.stderr, python_result.stderr)

    def test_unsupported_builtin_diagnostic_matches_python_cli(self):
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-ir-unsupported-") as directory:
            source_path = Path(directory) / "unsupported.mtyx"
            source_path.write_text(
                'include system\nentity result = system.run_until([], "marker", 100)\n',
                encoding="utf-8",
                newline="\n",
            )
            environment = dict(os.environ)
            for variable in ("MUTYX_FORCE_COLOR", "MUTYX_NO_COLOR", "NO_COLOR"):
                environment.pop(variable, None)
            python_result = subprocess.run(
                [sys.executable, str(Path(ROOT) / "mutyx.py"), "llvm", "ir", str(source_path)],
                cwd=directory,
                env=environment,
                capture_output=True,
                timeout=30,
            )
            port_result = subprocess.run(
                [
                    sys.executable,
                    str(Path(ROOT) / "mutyx.py"),
                    "run",
                    str(Path(ROOT) / "bootstrap" / "cli.mtyx"),
                    "llvm",
                    "ir",
                    str(source_path),
                ],
                cwd=directory,
                env=environment,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(port_result.returncode, python_result.returncode)
            self.assertEqual(port_result.stdout, python_result.stdout)
            self.assertEqual(port_result.stderr, python_result.stderr)

    def test_generated_module_declarations_are_valid_llvm_ir(self):
        clang = find_clang()
        if clang is None:
            self.skipTest("clang and lld are not installed")
        driver = mutyx_driver().replace(
            "llvm_ast_render_functions(module)", "llvm_module_render(module)"
        )
        actual, _, _ = run_source(driver, file="<llvm-ast-module-port>")
        self.assertIn("declare void @mutyx_print_i64(i64)", actual)
        self.assertIn("declare ptr @mutyx_struct_new(i64)", actual)
        for line in actual.splitlines():
            if line.startswith("declare "):
                self.assertNotIn("%t", line, line)
        with tempfile.TemporaryDirectory(prefix="mutyx-ast-ir-") as directory:
            source_path = Path(directory) / "module.ll"
            output_path = Path(directory) / "module.obj"
            source_path.write_text(actual, encoding="utf-8")
            result = subprocess.run(
                [clang, "-x", "ir", "-c", str(source_path), "-o", str(output_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(output_path.is_file())

    def test_mutyx_lowered_program_runs_natively_like_managed_program(self):
        clang = find_clang()
        if clang is None:
            self.skipTest("clang and lld are not installed")
        driver = mutyx_driver().replace(
            "llvm_ast_render_functions(module)", "llvm_module_render(module)"
        )
        ir_text, _, _ = run_source(driver, file="<llvm-ast-native-program-port>")
        managed_stdout, managed_result, _ = run_source(
            SOURCE_PROGRAM, file="fixture.mtyx"
        )
        self.assertTrue(managed_result.ok, managed_result.error)
        with tempfile.TemporaryDirectory(prefix="mutyx-ast-native-") as directory:
            executable = Path(directory) / "program.exe"
            compile_program(
                ir_text,
                str(executable),
                target_for("windows"),
                source_name="fixture.mtyx",
                clang=clang,
            )
            result = subprocess.run(
                [str(executable)], capture_output=True, check=False, timeout=30
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
            self.assertEqual(
                result.stdout.decode("utf-8", "replace").replace("\r\n", "\n"),
                managed_stdout.replace("\r\n", "\n"),
            )

    def test_simple_program_and_task_match_python_complete_module(self):
        result = compile_source(
            SOURCE_PROGRAM,
            file="fixture.mtyx",
            emit_bytecode=False,
            base_dir=ROOT,
        )
        self.assertFalse(result.diagnostics.has_errors(), result.diagnostics.render())
        module = Module("fixture.mtyx", "x86_64-unknown-linux-gnu")
        lowerer = LLVMLowerer(result.analysis, module)
        lowerer.lower()
        expected = module.render()

        driver = mutyx_driver().replace(
            "llvm_ast_render_functions(module)", "llvm_module_render(module)"
        )
        actual, _, _ = run_source(driver, file="<llvm-ast-codegen-port>")
        self.assertEqual(actual, expected)

    def test_dynamic_thread_task_dispatch_matches_python_module(self):
        source = '''
include threads
task add(left: Number, right: Number) -> Number { return left + right }
task multiply(left: Number, right: Number) -> Number { return left * right }
entity name = "multiply"
entity handle = threads.spawn(name, [6, 7])
display threads.join_number(handle)
'''
        result = compile_source(source, file="fixture.mtyx", emit_bytecode=False, base_dir=ROOT)
        self.assertFalse(result.diagnostics.has_errors(), result.diagnostics.render())
        module = Module("fixture.mtyx", "x86_64-unknown-linux-gnu")
        LLVMLowerer(result.analysis, module).lower()
        expected = module.render()
        driver = (
            'include "bootstrap/pipeline.mtyx"\n'
            'include "bootstrap/llvm_ast_codegen.mtyx"\n'
            "include core\n"
            f"entity front = front_end({mutyx_literal(source)}, \"fixture.mtyx\", \"{ROOT.replace(chr(92), '/') }\")\n"
            'entity module = llvm_ast_lower_work(front.work, "fixture.mtyx", "x86_64-unknown-linux-gnu")\n'
            "core.write(llvm_module_render(module))\n"
        )
        actual, _, _ = run_source(driver, file="<llvm-ast-dynamic-thread-port>")
        self.assertEqual(actual, expected)

    def test_dynamic_thread_dispatch_with_different_arities_matches_python(self):
        source = '''
include threads
task single(value: Number) -> Number { return value }
task pair(left: Number, right: Number) -> Number { return left + right }
entity name = "pair"
entity handle = threads.spawn(name, [19, 23])
display threads.join_number(handle)
'''
        result = compile_source(source, file="fixture.mtyx", emit_bytecode=False, base_dir=ROOT)
        self.assertFalse(result.diagnostics.has_errors(), result.diagnostics.render())
        module = Module("fixture.mtyx", "x86_64-unknown-linux-gnu")
        LLVMLowerer(result.analysis, module).lower()
        expected = module.render()
        driver = (
            'include "bootstrap/pipeline.mtyx"\n'
            'include "bootstrap/llvm_ast_codegen.mtyx"\n'
            "include core\n"
            f"entity front = front_end({mutyx_literal(source)}, \"fixture.mtyx\", \"{ROOT.replace(chr(92), '/') }\")\n"
            'entity module = llvm_ast_lower_work(front.work, "fixture.mtyx", "x86_64-unknown-linux-gnu")\n'
            "core.write(llvm_module_render(module))\n"
        )
        actual, _, _ = run_source(driver, file="<llvm-ast-dynamic-arity-port>")
        self.assertEqual(actual, expected)

    def test_dynamic_thread_dispatch_with_different_types_matches_python(self):
        source = '''
include threads
task count(value: Number) -> Number { return value }
task echo(value: Text) -> Text { return value }
entity name = "echo"
entity handle = threads.spawn(name, ["hello"])
display threads.join_text(handle)
'''
        result = compile_source(source, file="fixture.mtyx", emit_bytecode=False, base_dir=ROOT)
        self.assertFalse(result.diagnostics.has_errors(), result.diagnostics.render())
        module = Module("fixture.mtyx", "x86_64-unknown-linux-gnu")
        LLVMLowerer(result.analysis, module).lower()
        expected = module.render()
        driver = (
            'include "bootstrap/pipeline.mtyx"\n'
            'include "bootstrap/llvm_ast_codegen.mtyx"\n'
            "include core\n"
            f"entity front = front_end({mutyx_literal(source)}, \"fixture.mtyx\", \"{ROOT.replace(chr(92), '/') }\")\n"
            'entity module = llvm_ast_lower_work(front.work, "fixture.mtyx", "x86_64-unknown-linux-gnu")\n'
            "core.write(llvm_module_render(module))\n"
        )
        actual, _, _ = run_source(driver, file="<llvm-ast-dynamic-types-port>")
        self.assertEqual(actual, expected)

    def test_structure_display_and_to_text_match_python(self):
        source = '''
structure Inner { label: Text, enabled: Boolean }
structure Record { id: Number, ratio: Decimal, child: Inner, tags: Text[] }
entity item = Record(17, 1.25, Inner("hello\\nworld", true), ["a", "b"])
display item
display core.to_text(item)
entity items: Record[] = [item, Record(23, 0.5, Inner("tail", false), [])]
display items
display core.to_text(items)
'''
        result = compile_source(source, file="fixture.mtyx", emit_bytecode=False, base_dir=ROOT)
        self.assertFalse(result.diagnostics.has_errors(), result.diagnostics.render())
        module = Module("fixture.mtyx", "x86_64-unknown-linux-gnu")
        LLVMLowerer(result.analysis, module).lower()
        expected = module.render()
        driver = (
            'include "bootstrap/pipeline.mtyx"\n'
            'include "bootstrap/llvm_ast_codegen.mtyx"\n'
            "include core\n"
            f"entity front = front_end({mutyx_literal(source)}, \"fixture.mtyx\", \"{ROOT.replace(chr(92), '/') }\")\n"
            'entity module = llvm_ast_lower_work(front.work, "fixture.mtyx", "x86_64-unknown-linux-gnu")\n'
            "core.write(llvm_module_render(module))\n"
        )
        actual, _, _ = run_source(driver, file="<llvm-ast-struct-format-port>")
        self.assertEqual(actual, expected)

    def test_builtin_families_match_python_function_ir(self):
        source = '''
include collections
include text
include math
include time
include system
include random
entity numbers: Number[] = [3, 1, 2]
display core.to_text(collections.contains(numbers, 2))
display collections.index_of(numbers, 1)
collections.sort_numbers(numbers)
collections.insert(numbers, 1, 8)
collections.reverse(numbers)
display collections.remove_at(numbers, 0)
display collections.join(text.split("a,b", ","), "|")
display text.upper(text.replace("abab", "ab", "x"))
display text.code_at("Z", 0)
display math.abs(-4)
display math.min(1, 2)
display math.max(1, 2)
display math.sqrt(9.0)
display math.pow(2.0, 3.0)
display math.pi()
display math.floor(2.5)
display math.ceil(2.5)
display math.round(2.5)
display math.float_bits(1.5)
display math.bits_float(4609434218613702656)
display time.iso8601(0)
display time.millis()
display time.now()
display system.env("PATH")
display system.os()
display system.arch()
display system.runtime()
display system.args()
display core.to_text(system.is_console())
display core.to_text(system.stdout_is_console())
display system.console_width()
display system.console_height()
random.seed(3)
display random.int(1, 3)
display random.decimal()
display core.to_text(random.bool())
'''
        result = compile_source(
            source,
            file="fixture.mtyx",
            emit_bytecode=False,
            base_dir=ROOT,
        )
        self.assertFalse(result.diagnostics.has_errors(), result.diagnostics.render())
        module = Module("fixture.mtyx", "x86_64-unknown-linux-gnu")
        lowerer = LLVMLowerer(result.analysis, module)
        lowerer.lower()
        expected = module.render()
        driver = (
            'include "bootstrap/pipeline.mtyx"\n'
            'include "bootstrap/llvm_ast_codegen.mtyx"\n'
            "include core\n"
            f"entity front = front_end({mutyx_literal(source)}, "
            '"fixture.mtyx", "/")\n'
            'entity module = llvm_ast_lower_work(front.work, "fixture.mtyx", '
            '"x86_64-unknown-linux-gnu")\n'
            "core.write(llvm_module_render(module))\n"
        )
        actual, _, _ = run_source(driver, file="<llvm-ast-codegen-builtins-port>")
        self.maxDiff = None
        self.assertEqual(actual, expected)

    def test_filesystem_and_network_builtins_match_python_function_ir(self):
        source = '''
include filesystem
include networking
include window
include graphics3d
display core.to_text(filesystem.exists("x"))
display core.to_text(filesystem.is_directory("."))
display filesystem.basename("a/b.txt")
display filesystem.join("a", "b")
display filesystem.read_text("x")
display filesystem.read_bytes("x")
filesystem.write_text("x", "y")
filesystem.write_bytes("x", [65, 66])
display networking.listen(9000)
display networking.listen_public(9001)
display networking.port(1)
display networking.accept(1)
display networking.connect("localhost", 9000)
display networking.send(1, "payload")
display networking.recv(1, 32)
display networking.address(1)
networking.close(1)
window.open("title", 640, 480)
window.fill(1, 2, 3, 4, 5)
window.round(1, 2, 3, 4, 5, 6)
window.ring(1, 2, 3, 4, 5, 6)
window.line(1, 2, 3, 4, 5)
window.text(1, 2, "hi", 12, 1, 0)
display window.text_width("hi", 12, 1)
display window.text_height(12, 1)
window.present()
window.frameless(1, 2)
window.opacity(80)
window.drag()
display window.event()
display window.mouse_x()
display window.mouse_y()
display core.to_text(window.closed())
display core.to_text(window.visible())
window.close()
graphics3d.open()
graphics3d.begin_model()
graphics3d.cube(1, 2, 3, 4, 5)
graphics3d.end_model()
graphics3d.begin_frame(2)
graphics3d.camera(1, 2, 3, 4, 5, 6)
graphics3d.draw_model()
graphics3d.hud_box(1, 2, 3, 4, 5)
graphics3d.hud_text(1, 2, "hi", 5)
graphics3d.present()
'''
        result = compile_source(
            source,
            file="fixture.mtyx",
            emit_bytecode=False,
            base_dir=ROOT,
        )
        self.assertFalse(result.diagnostics.has_errors(), result.diagnostics.render())
        module = Module("fixture.mtyx", "x86_64-unknown-linux-gnu")
        LLVMLowerer(result.analysis, module).lower()
        expected = module.render()
        driver = (
            'include "bootstrap/pipeline.mtyx"\n'
            'include "bootstrap/llvm_ast_codegen.mtyx"\n'
            "include core\n"
            f"entity front = front_end({mutyx_literal(source)}, "
            '"fixture.mtyx", "/")\n'
            'entity module = llvm_ast_lower_work(front.work, "fixture.mtyx", '
            '"x86_64-unknown-linux-gnu")\n'
            "core.write(llvm_module_render(module))\n"
        )
        actual, _, _ = run_source(driver, file="<llvm-ast-codegen-filesystem-network-port>")
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
