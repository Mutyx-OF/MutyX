"""Native process execution matches managed system.run across targets."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest

from compiler.llvm import compile_program as compile_llvm
from compiler.llvm import generate_module, host_target_name, target_for
from compiler.pipeline import compile_source
from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


class LlvmSystemRunPortTests(unittest.TestCase):
    def test_native_structure_display_and_to_text_match_managed_formatting(self):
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
        expected, managed, _ = run_source(source, file="<llvm-struct-display>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-struct-display>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-struct-display-") as directory:
            module = generate_module(compiled.analysis, file="struct-display.mtyx", triple=target.triple)
            output = os.path.join(directory, "struct-display" + target.suffix)
            compile_llvm(module, output, target, source_name="struct-display.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
        actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_zero_argument_thread_tasks_and_typed_joins(self):
        source = """include threads
include time
task number_task() -> Number { return 42 }
task text_task() -> Text { return "from-" + "worker" }
task decimal_task() -> Decimal { return 0.5 }
task boolean_task() -> Boolean { return true }
task slow_task() -> Number { time.sleep(80); return 7 }
entity number_handle = threads.spawn("number_task", [])
entity text_handle = threads.spawn("text_task", [])
entity decimal_handle = threads.spawn("decimal_task", [])
entity boolean_handle = threads.spawn("boolean_task", [])
display threads.join_number(number_handle)
display threads.join_text(text_handle)
display threads.join_decimal(decimal_handle)
display threads.join_boolean(boolean_handle)
entity slow_handle = threads.spawn("slow_task", [])
threads.wait(slow_handle)
display threads.done(slow_handle)
"""
        expected, managed, _ = run_source(source, file="<llvm-thread-tasks>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-thread-tasks>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-tasks-") as directory:
            for name in ("windows", "linux", "freebsd"):
                target = target_for(name)
                assert target is not None
                module = generate_module(compiled.analysis, file="thread-tasks.mtyx", triple=target.triple)
                output = os.path.join(directory, "thread-tasks-" + name + target.suffix)
                compile_llvm(module, output, target, source_name="thread-tasks.mtyx")
                if name == host_target_name():
                    native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
                    self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
                    actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                    self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_thread_runtime_error_is_reported_by_join(self):
        source = """include threads
task divide_by_zero() -> Decimal { return 1 / 0 }
entity handle = threads.spawn("divide_by_zero", [])
display threads.join_decimal(handle)
"""
        compiled = compile_source(source, file="<llvm-thread-error>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-error-") as directory:
            module = generate_module(compiled.analysis, file="thread-error.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-error" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-error.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 1)
        self.assertEqual(
            native.stderr,
            b"MutyX runtime error MTX4001: thread 1 failed: Division by zero\n",
        )

    def test_native_thread_task_arguments_cross_the_worker_boundary(self):
        source = """include threads
task add(left: Number, right: Number) -> Number { return left + right }
task describe(label: Text, enabled: Boolean, scale: Decimal) -> Text {
    when enabled { return label + core.to_text(scale) }
    return "disabled"
}
entity sum = threads.spawn("add", [19, 23])
entity detail = threads.spawn("describe", ["scale=", true, 1.5])
display threads.join_number(sum)
display threads.join_text(detail)
"""
        expected, managed, _ = run_source(source, file="<llvm-thread-arguments>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-thread-arguments>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-arguments-") as directory:
            for name in ("windows", "linux", "freebsd"):
                target = target_for(name)
                assert target is not None
                module = generate_module(compiled.analysis, file="thread-arguments.mtyx", triple=target.triple)
                output = os.path.join(directory, "thread-arguments-" + name + target.suffix)
                compile_llvm(module, output, target, source_name="thread-arguments.mtyx")
                if name == host_target_name():
                    native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
                    self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
                    actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                    self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_thread_structure_argument_is_copied_across_worker_boundary(self):
        source = """include threads
structure Pair { left: Number, right: Number }
task sum(pair: Pair) -> Number { return pair.left + pair.right }
entity pair = Pair(19, 23)
entity handle = threads.spawn("sum", [pair])
display threads.join_number(handle)
"""
        expected, managed, _ = run_source(source, file="<llvm-thread-structure>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-thread-structure>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-structure-") as directory:
            for name in ("windows", "linux", "freebsd"):
                target = target_for(name)
                assert target is not None
                module = generate_module(compiled.analysis, file="thread-structure.mtyx", triple=target.triple)
                output = os.path.join(directory, "thread-structure-" + name + target.suffix)
                compile_llvm(module, output, target, source_name="thread-structure.mtyx")
                if name == host_target_name():
                    native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
                    self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
                    actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                    self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_thread_dynamic_task_name_dispatch(self):
        source = """include threads
task add(left: Number, right: Number) -> Number { return left + right }
task multiply(left: Number, right: Number) -> Number { return left * right }
entity name = "multiply"
entity handle = threads.spawn(name, [6, 7])
display threads.join_number(handle)
"""
        expected, managed, _ = run_source(source, file="<llvm-thread-dynamic-name>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-thread-dynamic-name>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-dynamic-") as directory:
            module = generate_module(compiled.analysis, file="thread-dynamic.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-dynamic" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-dynamic.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
        actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_thread_dynamic_name_dispatches_different_arities(self):
        source = """include threads
task single(value: Number) -> Number { return value }
task pair(left: Number, right: Number) -> Number { return left + right }
entity name = "pair"
display threads.join_number(threads.spawn(name, [19, 23]))
name = "single"
entity values: Number[] = [41]
display threads.join_number(threads.spawn(name, values))
"""
        expected, managed, _ = run_source(source, file="<llvm-thread-dynamic-arity>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-thread-dynamic-arity>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-dynamic-arity-") as directory:
            module = generate_module(compiled.analysis, file="thread-dynamic-arity.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-dynamic-arity" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-dynamic-arity.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
        actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_thread_dynamic_arity_error_names_selected_task(self):
        source = """include threads
task single(value: Number) -> Number { return value }
task pair(left: Number, right: Number) -> Number { return left + right }
entity name = "single"
threads.spawn(name, [19, 23])
"""
        compiled = compile_source(source, file="<llvm-thread-dynamic-arity-error>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-dynamic-arity-error-") as directory:
            module = generate_module(compiled.analysis, file="thread-dynamic-arity-error.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-dynamic-arity-error" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-dynamic-arity-error.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 1)
        self.assertIn(b"threads.spawn: task 'single' takes 1 argument(s), but 2 were given.", native.stderr)

    def test_native_thread_dynamic_arity_dispatch_preserves_unknown_name_error(self):
        source = """include threads
task single(value: Number) -> Number { return value }
task pair(left: Number, right: Number) -> Number { return left + right }
entity name = "missing"
entity values: Number[] = [1]
threads.spawn(name, values)
"""
        compiled = compile_source(source, file="<llvm-thread-dynamic-unknown>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-dynamic-unknown-") as directory:
            module = generate_module(compiled.analysis, file="thread-dynamic-unknown.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-dynamic-unknown" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-dynamic-unknown.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 1)
        self.assertIn(b"threads.spawn: there is no task named 'missing'.", native.stderr)

    def test_native_thread_dynamic_dispatch_selects_different_parameter_types(self):
        source = """include threads
task count(value: Number) -> Number { return value }
task echo(value: Text) -> Text { return value }
entity name = "echo"
display threads.join_text(threads.spawn(name, ["hello"]))
"""
        expected, managed, _ = run_source(source, file="<llvm-thread-dynamic-types>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-thread-dynamic-types>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-dynamic-types-") as directory:
            module = generate_module(compiled.analysis, file="thread-dynamic-types.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-dynamic-types" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-dynamic-types.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
        actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_thread_dynamic_signature_type_error_names_task(self):
        source = """include threads
task count(value: Number) -> Number { return value }
task echo(value: Text) -> Text { return value }
entity name = "count"
threads.spawn(name, ["not-a-number"])
"""
        compiled = compile_source(source, file="<llvm-thread-dynamic-type-error>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-dynamic-type-error-") as directory:
            module = generate_module(compiled.analysis, file="thread-dynamic-type-error.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-dynamic-type-error" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-dynamic-type-error.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 1)
        self.assertIn(b"argument 1 of 'count' must be Number, but got Text.", native.stderr)

    def test_native_thread_unknown_dynamic_name_reports_task_name(self):
        source = '''include threads
task one() -> Number { return 1 }
entity name = "missing"
threads.spawn(name, [])
'''
        compiled = compile_source(source, file="<llvm-thread-unknown-name>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-unknown-") as directory:
            module = generate_module(compiled.analysis, file="thread-unknown.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-unknown" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-unknown.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 1)
        self.assertIn(b"MTX4011: threads.spawn: there is no task named 'missing'.", native.stderr)

    def test_native_thread_invalid_handle_matches_managed_message(self):
        source = "include threads\ndisplay threads.join_number(999)\n"
        compiled = compile_source(source, file="<llvm-thread-invalid-handle>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-handle-") as directory:
            module = generate_module(compiled.analysis, file="thread-handle.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-handle" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-handle.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 1)
        self.assertEqual(native.stderr, b"MutyX runtime error MTX4011: threads: 999 is not a live thread handle.\n")

    def test_native_thread_join_type_error_names_actual_and_expected_types(self):
        source = """include threads
task label() -> Text { return "text" }
entity handle = threads.spawn("label", [])
display threads.join_number(handle)
"""
        compiled = compile_source(source, file="<llvm-thread-join-type>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-join-type-") as directory:
            module = generate_module(compiled.analysis, file="thread-join-type.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-join-type" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-join-type.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 1)
        self.assertEqual(native.stderr, b"MutyX runtime error MTX4002: threads.join_number: the task returned Text, not Number.\n")

    def test_native_thread_list_arguments_are_isolated(self):
        source = """include threads
include collections
task mutate(values: Number[]) -> Number {
    collections.push(values, 99)
    return collections.length(values)
}
entity values: Number[] = [1]
entity handle = threads.spawn("mutate", [values])
display threads.join_number(handle)
display collections.length(values)
"""
        expected, managed, _ = run_source(source, file="<llvm-thread-list-isolation>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-thread-list-isolation>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-thread-list-") as directory:
            module = generate_module(compiled.analysis, file="thread-list.mtyx", triple=target.triple)
            output = os.path.join(directory, "thread-list" + target.suffix)
            compile_llvm(module, output, target, source_name="thread-list.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=15)
        self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
        actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_thread_cpu_count_matches_managed(self):
        source = "include threads\ndisplay threads.cpu_count()\n"
        expected, managed, _ = run_source(source, file="<llvm-cpu-count>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-cpu-count>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-cpu-count-") as directory:
            for name in ("windows", "linux", "freebsd"):
                target = target_for(name)
                assert target is not None
                module = generate_module(compiled.analysis, file="cpu-count.mtyx", triple=target.triple)
                output = os.path.join(directory, "cpu-count-" + name + target.suffix)
                compile_llvm(module, output, target, source_name="cpu-count.mtyx")
                if name == host_target_name():
                    native = subprocess.run([output], cwd=directory, capture_output=True, timeout=10)
                    self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
                    actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                    self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_run_until_rejects_negative_timeout(self):
        source = (
            "include system\n"
            'entity result = system.run_until(["unused"], "marker", -1)\n'
        )
        compiled = compile_source(source, file="<llvm-run-until-negative>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        target = target_for(host_target_name())
        assert target is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-run-until-error-") as directory:
            module = generate_module(compiled.analysis, file="run-until-error.mtyx", triple=target.triple)
            output = os.path.join(directory, "run-until-error" + target.suffix)
            compile_llvm(module, output, target, source_name="run-until-error.mtyx")
            native = subprocess.run([output], cwd=directory, capture_output=True, timeout=10)
        self.assertEqual(native.returncode, 1)
        self.assertIn(
            b"MTX4011: system.run_until timeout must be non-negative.",
            native.stderr,
        )

    def test_native_run_until_marker_capture_and_timeout(self):
        marker_command = [
            sys.executable, "-c",
            "import sys,time; print('ready', flush=True); "
            "print('marker', file=sys.stderr, flush=True); time.sleep(3)",
        ]
        timeout_command = [
            sys.executable, "-c",
            "import time; print('partial', flush=True); time.sleep(3)",
        ]
        eof_command = [sys.executable, "-c", "print('finished')"]
        marker_literal = "[" + ", ".join(quote(value) for value in marker_command) + "]"
        timeout_literal = "[" + ", ".join(quote(value) for value in timeout_command) + "]"
        eof_literal = "[" + ", ".join(quote(value) for value in eof_command) + "]"
        source = (
            "include system\ninclude core\n"
            f'entity found = system.run_until({marker_literal}, "marker", 5000)\n'
            'display core.to_text(found) + "|" + system.process_stdout() + "|" + system.process_stderr()\n'
            f'entity expired = system.run_until({timeout_literal}, "absent", 150)\n'
            'display core.to_text(expired) + "|" + system.process_stdout() + "|" + core.to_text(system.process_started())\n'
            f'entity eof = system.run_until({eof_literal}, "", 5000)\n'
            'display core.to_text(eof) + "|" + system.process_stdout()\n'
        )
        expected, managed, _ = run_source(source, file="<llvm-run-until>")
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-run-until>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-run-until-") as directory:
            for name in ("windows", "linux", "freebsd"):
                target = target_for(name)
                assert target is not None
                module = generate_module(compiled.analysis, file="run-until.mtyx", triple=target.triple)
                output = os.path.join(directory, "run-until-" + name + target.suffix)
                compile_llvm(module, output, target, source_name="run-until.mtyx")
                if name == host_target_name():
                    started = time.perf_counter()
                    native = subprocess.run(
                        [output], cwd=directory, capture_output=True, timeout=15,
                    )
                    elapsed = time.perf_counter() - started
                    self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
                    self.assertLess(elapsed, 2.0, "run_until did not stop children promptly")
                    actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                    self.assertEqual(actual, expected.replace("\r\n", "\n"))

    def test_native_environment_lookup_and_cross_target_build(self):
        key = "MUTYX_NATIVE_ENV_PORT_PROBE"
        value = "env-value-from-process"
        old_value = os.environ.get(key)
        os.environ[key] = value
        try:
            source = (
                "include system\n"
                f'display system.env("{key}")\n'
            )
            expected, managed, _ = run_source(source, file="<llvm-env>")
            self.assertTrue(managed.ok, managed.error)
            compiled = compile_source(source, file="<llvm-env>", emit_bytecode=False)
            self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
            assert compiled.analysis is not None
            with tempfile.TemporaryDirectory(prefix="mutyx-llvm-env-") as directory:
                for name in ("windows", "linux", "freebsd"):
                    target = target_for(name)
                    assert target is not None
                    module = generate_module(compiled.analysis, file="env.mtyx", triple=target.triple)
                    output = os.path.join(directory, "env-" + name + target.suffix)
                    compile_llvm(module, output, target, source_name="env.mtyx")
                    if name == host_target_name():
                        native = subprocess.run(
                            [output], cwd=directory, capture_output=True,
                            env=os.environ.copy(), timeout=30,
                        )
                        self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
                        actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                        self.assertEqual(actual, expected)
        finally:
            if old_value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_value

    def test_native_process_capture_status_and_started(self):
        command = [
            sys.executable,
            "-c",
            "import sys; print('native-out'); print('native-err', file=sys.stderr); sys.exit(7)",
        ]
        literal = "[" + ", ".join(quote(value) for value in command) + "]"
        source = (
            "include system\ninclude core\n"
            f"entity status = system.run({literal})\n"
            'display core.to_text(status) + "|" + system.process_stdout() + "|" + system.process_stderr()\n'
            'display core.to_text(system.process_started())\n'
            f'entity path_status = system.run([{quote(sys.executable)}, "-c", "import os; print(os.environ.get(\'PATH\', \'\'))"])\n'
            "display system.process_stdout()\n"
            'entity missing = system.run(["mutyx-process-that-does-not-exist-78431"])\n'
            'display core.to_text(missing) + "|" + core.to_text(system.process_started())\n'
        )
        original_path = os.environ.get("PATH")
        os.environ["PATH"] = ""
        try:
            expected, managed, _ = run_source(source, file="<llvm-system-run>")
        finally:
            if original_path is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = original_path
        self.assertTrue(managed.ok, managed.error)
        compiled = compile_source(source, file="<llvm-system-run>", emit_bytecode=False)
        self.assertFalse(compiled.diagnostics.has_errors(), compiled.diagnostics.render())
        assert compiled.analysis is not None
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-process-") as directory:
            for name in ("windows", "linux", "freebsd"):
                target = target_for(name)
                assert target is not None
                module = generate_module(compiled.analysis, file="process.mtyx", triple=target.triple)
                output = os.path.join(directory, "process-" + name + target.suffix)
                compile_llvm(module, output, target, source_name="process.mtyx")
                self.assertTrue(os.path.isfile(output))
                if name == host_target_name():
                    native_environment = os.environ.copy()
                    native_environment["PATH"] = ""
                    native = subprocess.run(
                        [output], cwd=directory, capture_output=True,
                        env=native_environment, timeout=30,
                    )
                    self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
                    actual = native.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
                    self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
