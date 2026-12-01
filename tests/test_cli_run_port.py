"""Differential coverage for ``run`` through the managed CLI runtime."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import ROOT


class RunPortTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="mutyx-run-port-")
        self.addCleanup(shutil.rmtree, self.directory, True)

    def write(self, name: str, source: str) -> str:
        path = os.path.join(self.directory, name)
        with open(path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(source)
        return path

    def invoke(self, args: list[str]):
        return subprocess.run(
            [sys.executable, os.path.join(ROOT, "mutyx.py"), *args],
            cwd=self.directory,
            capture_output=True,
            timeout=60,
        )

    def assert_matches(self, source_path: str, *program_args: str):
        local_path = os.path.basename(source_path)
        python = self.invoke(["run", local_path, *program_args])
        managed = self.invoke(
            ["run", os.path.join(ROOT, "bootstrap", "cli.mtyx"), "run", local_path, *program_args]
        )
        self.assertEqual(managed.returncode, python.returncode, managed.stderr)
        self.assertEqual(managed.stdout, python.stdout)
        self.assertEqual(
            managed.stderr,
            python.stderr,
            "managed stderr:\n" + managed.stderr.decode("utf-8", "replace")
            + "\npython stderr:\n" + python.stderr.decode("utf-8", "replace"),
        )

    def test_scalar_control_flow_and_decimal_promotion(self):
        path = self.write(
            "scalar.mtyx",
            'entity total = 0\n'
            'loop 5 { total += 1 }\n'
            'display core.to_text(total + 0.5)\n'
            'display core.to_text(total / 2)\n',
        )
        self.assert_matches(path)

    def test_numeric_remainder_and_bitwise_semantics(self):
        path = self.write(
            "numeric_edges.mtyx",
            "display core.to_text(-7 % 3)\n"
            "display core.to_text(7 % -3)\n"
            "display core.to_text(-7 % -3)\n"
            "display core.to_text(-7 >> 1)\n"
            "display core.to_text(5 << 3)\n"
            "display core.to_text(4611686018427387904 << 1)\n"
            "display core.to_text(-4611686018427387904 << 1)\n"
            "display core.to_text(9223372036854775807 << 1)\n"
            "display core.to_text(-9223372036854775807 - 1 << 1)\n"
            "display core.to_text(~5)\n"
            "display core.to_text(-7.5 % 2.0)\n",
        )
        self.assert_matches(path)

    def test_largest_positive_number_literal_matches(self):
        path = self.write(
            "i64_max.mtyx",
            "display 9223372036854775807\n"
            "display 9223372036854775807 - 1\n",
        )
        self.assert_matches(path)

    def test_smallest_negative_number_literal_matches(self):
        path = self.write(
            "i64_min.mtyx",
            "display -9223372036854775808\n",
        )
        self.assert_matches(path)

    def test_unicode_and_nul_text_constants_match(self):
        path = self.write(
            "unicode_text.mtyx",
            'include text\n'
            'display "café ✓ 世界"\n'
            'display core.to_text(text.length("a\\0b"))\n'
            'display "a\\0b"\n',
        )
        self.assert_matches(path)

    def test_add_subtract_and_negate_overflow_reports_match(self):
        cases = {
            "add": "display 9223372036854775807 + 1\n",
            "subtract": "display (-9223372036854775807 - 1) - 1\n",
            "subtract_min": "entity minimum = -9223372036854775808\ndisplay 1 - minimum\n",
            "multiply": "display 3037000500 * 3037000500\n",
            "multiply_negative": "display -3037000500 * 3037000500\n",
            "negate": "display -(-9223372036854775808)\n",
            "minimum_times_one": "entity minimum = -9223372036854775808\ndisplay minimum * 1\n",
            "largest_safe_product": "display 3037000499 * 3037000499\n",
        }
        for name, source in cases.items():
            with self.subTest(operation=name):
                self.assert_matches(self.write(name + "_overflow.mtyx", source))

    def test_arguments_preserve_order_empty_and_option_shaped_values(self):
        path = self.write(
            "args.mtyx",
            "include collections\ninclude system\n"
            'display collections.join(system.args(), "|")\n',
        )
        self.assert_matches(path, "first", "", "-x", "spaced value")

    def test_lists_structures_and_collections_builtins(self):
        path = self.write(
            "containers.mtyx",
            "include collections\n"
            "structure Pair { left: Number, right: Number }\n"
            "entity pair = Pair(4, 7)\n"
            'display pair\n'
            "entity values: Number[] = [9, 2, 5]\n"
            "collections.sort_numbers(values)\n"
            "values[1] = 8\n"
            "display values\n"
            'display core.to_text(collections.remove_at(values, 0))\n',
        )
        self.assert_matches(path)

    def test_text_and_collection_builtins_match(self):
        path = self.write(
            "text_collection.mtyx",
            "include text\ninclude collections\n"
            'entity value = "  abCd  "\n'
            "display text.upper(value)\n"
            "display text.lower(value)\n"
            "display text.trim(value)\n"
            'display text.slice(value, 2, 6)\n'
            'display text.char_at(value, 2)\n'
            'display core.to_text(text.code_at(value, 2))\n'
            'display text.from_code(65)\n'
            'display text.from_codes([65, 66, 67])\n'
            'display core.to_text(text.contains(value, "bC"))\n'
            'display core.to_text(text.starts_with(value, "  "))\n'
            'display core.to_text(text.ends_with(value, "  "))\n'
            'display core.to_text(text.index_of(value, "bC"))\n'
            'display text.replace(value, "ab", "xy")\n'
            'display text.repeat("xy", 3)\n'
            'entity parts = text.split("a,b,c", ",")\n'
            'display collections.join(parts, "-")\n'
            'display core.to_text(collections.index_of(parts, "b"))\n'
            'display core.to_text(collections.contains(parts, "c"))\n'
            'collections.insert(parts, 1, "x")\n'
            'collections.reverse(parts)\n'
            'display parts\n'
            'collections.clear(parts)\n'
            'display core.to_text(collections.is_empty(parts))\n',
        )
        self.assert_matches(path)

    def test_runtime_errors_match(self):
        cases = {
            "assert.mtyx": 'core.assert(false, "expected failure")\n',
            "divide.mtyx": "entity result = 5 / 0\n",
            "index.mtyx": "entity values: Number[] = []\ndisplay values[0]\n",
            "negative_shift.mtyx": "display 1 << -1\n",
            "oversized_shift.mtyx": "display 1 << 64\n",
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                self.assert_matches(self.write(name, source))

    def test_builtin_runtime_errors_match(self):
        cases = {
            "conversion": 'display core.to_number("not a number")\n',
            "conversion_quote": 'display core.to_number("it\'s not a number")\n',
            "conversion_control": 'display core.to_number("bad\\0")\n',
            "decimal_nonfinite": 'display core.to_decimal("nan")\n',
            "decimal_overflow": 'display core.to_decimal("1e9999")\n',
            "decimal_invalid": 'display core.to_decimal("not decimal")\n',
            "sqrt_domain": "include math\ndisplay math.sqrt(-1.0)\n",
            "pow_domain": "include math\ndisplay math.pow(-1.0, 0.5)\n",
            "floor_nonfinite": "include math\ndisplay math.floor(1e308 * 1e308)\n",
            "random_range": "include random\ndisplay random.int(3, 1)\n",
            "sleep_negative": "include time\ntime.sleep(-1)\n",
            "sleep_too_long": "include time\ntime.sleep(60001)\n",
            "iso8601_range": "include time\ndisplay time.iso8601(9223372036854775807)\n",
            "slice_range": 'include text\ndisplay text.slice("abc", 2, 1)\n',
            "replace_empty": 'include text\ndisplay text.replace("abc", "", "x")\n',
            "split_empty": 'include text\ndisplay text.split("abc", "")\n',
            "repeat_negative": 'include text\ndisplay text.repeat("x", -1)\n',
            "char_range": 'include text\ndisplay text.char_at("abc", 3)\n',
            "from_code": "include text\ndisplay text.from_code(0)\n",
            "list_remove": "include collections\nentity values: Number[] = []\ncollections.remove_at(values, 0)\n",
            "file_missing": 'include filesystem\ndisplay filesystem.read_text("missing.txt")\n',
            "invalid_byte": 'include filesystem\nfilesystem.write_bytes("invalid.bin", [256])\n',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                self.assert_matches(self.write(name + "_builtin_error.mtyx", source))

    def test_program_exit_code_matches(self):
        path = self.write("exit.mtyx", "system.exit(7)\n")
        self.assert_matches(path)

    def test_missing_run_files_match(self):
        for name in ("missing.mtyx", "missing.mtyxc"):
            with self.subTest(name=name):
                python = self.invoke(["run", name])
                managed = self.invoke(
                    ["run", os.path.join(ROOT, "bootstrap", "cli.mtyx"), "run", name]
                )
                self.assertEqual(managed.returncode, python.returncode)
                self.assertEqual(managed.stdout, python.stdout)
                self.assertEqual(managed.stderr, python.stderr)

    def test_explicit_collection_matches_freed_object_count(self):
        path = self.write(
            "gc.mtyx",
            'core.write("left" + "right")\n'
            'display core.to_text(core.gc())\n',
        )
        self.assert_matches(path)

    def test_allocation_triggered_collection_preserves_live_values(self):
        path = self.write(
            "gc_churn.mtyx",
            "include text\n"
            "entity latest = \"\"\n"
            "entity values: Number[] = []\n"
            "loop 600 {\n"
            "    latest = text.repeat(\"abcdef\", 20)\n"
            "    values = [1, 2, 3, 4]\n"
            "}\n"
            "display text.length(latest)\n"
            "display values\n"
            "display core.to_text(core.gc())\n",
        )
        self.assert_matches(path)

    def test_text_rope_length_flattening_and_collection_match(self):
        path = self.write(
            "text_rope.mtyx",
            'include text\n'
            'include collections\n'
            'entity value = ""\n'
            'loop 2500 { value = value + "x" }\n'
            'display text.length(value)\n'
            'display core.to_text(core.gc())\n'
            'entity items: Text[] = ["b" + "x", "a" + "x"]\n'
            'collections.sort_text(items)\n'
            'display collections.join(items, ",")\n'
            'core.write(value)\n'
            'display core.to_text(core.gc())\n',
        )
        self.assert_matches(path)

    def test_filesystem_byte_builtins_match(self):
        path = self.write(
            "files.mtyx",
            "include collections\ninclude filesystem\n"
            'filesystem.write_bytes("roundtrip.bin", [0, 127, 255])\n'
            'entity values = filesystem.read_bytes("roundtrip.bin")\n'
            'display core.to_text(collections.length(values))\n'
            'display core.to_text(values[2])\n',
        )
        self.assert_matches(path)
        with open(os.path.join(self.directory, "roundtrip.bin"), "rb") as stream:
            self.assertEqual(stream.read(), bytes([0, 127, 255]))

    def test_thread_tasks_and_typed_joins_match(self):
        path = self.write(
            "threads.mtyx",
            "include threads\ninclude collections\n"
            "task square(n: Number) -> Number { return n * n }\n"
            'task label(n: Number) -> Text { return "task-" + core.to_text(n) }\n'
            "task half() -> Decimal { return 0.5 }\n"
            "task yes() -> Boolean { return true }\n"
            'entity values: Number[] = [3]\n'
            'entity a = threads.spawn("square", [values[0]])\n'
            'entity b = threads.spawn("label", [2])\n'
            'entity c = threads.spawn("half", [])\n'
            'entity d = threads.spawn("yes", [])\n'
            'display core.to_text(threads.join_number(a))\n'
            'display threads.join_text(b)\n'
            'display core.to_text(threads.join_decimal(c))\n'
            'display core.to_text(threads.join_boolean(d))\n',
        )
        self.assert_matches(path)

    def test_thread_task_failure_propagates(self):
        path = self.write(
            "thread_error.mtyx",
            "include threads\n"
            "task fail() -> Decimal { return 1 / 0 }\n"
            'entity handle = threads.spawn("fail", [])\n'
            'display core.to_text(threads.join_decimal(handle))\n',
        )
        self.assert_matches(path)

    def test_thread_container_arguments_are_isolated(self):
        path = self.write(
            "thread_isolation.mtyx",
            "include threads\ninclude collections\n"
            "task mutate(values: Number[]) -> Number {\n"
            "    collections.push(values, 99)\n"
            "    return collections.length(values)\n"
            "}\n"
            "entity values: Number[] = [1]\n"
            'entity handle = threads.spawn("mutate", [values])\n'
            "display core.to_text(threads.join_number(handle))\n"
            "display core.to_text(collections.length(values))\n",
        )
        self.assert_matches(path)

    def test_thread_done_and_wait(self):
        path = self.write(
            "thread_done.mtyx",
            "include threads\ninclude time\n"
            "task brief_wait() -> Number { time.sleep(250); return 8 }\n"
            'entity handle = threads.spawn("brief_wait", [])\n'
            "display core.to_text(threads.done(handle))\n"
            "threads.wait(handle)\n"
            "display core.to_text(threads.done(handle))\n",
        )
        self.assert_matches(path)

    def test_blocking_guest_tasks_overlap(self):
        path = self.write(
            "thread_overlap.mtyx",
            "include threads\ninclude time\n"
            "task nap() -> Number { time.sleep(150); return 1 }\n"
            "entity started = time.millis()\n"
            'entity a = threads.spawn("nap", [])\n'
            'entity b = threads.spawn("nap", [])\n'
            'entity c = threads.spawn("nap", [])\n'
            "entity total = threads.join_number(a) + threads.join_number(b) + threads.join_number(c)\n"
            "display core.to_text(total)\n"
            "display core.to_text(time.millis() - started)\n",
        )
        managed = self.invoke(
            ["run", os.path.join(ROOT, "bootstrap", "cli.mtyx"), "run", os.path.basename(path)]
        )
        self.assertEqual(managed.returncode, 0, managed.stderr)
        lines = managed.stdout.decode("utf-8").splitlines()
        self.assertEqual(lines[0], "3")
        self.assertLess(int(lines[1]), 450)

    def test_thread_usage_and_type_errors_match(self):
        cases = {
            "unknown": 'entity handle = threads.spawn("missing", [])\n',
            "count": 'entity handle = threads.spawn("one", [])\n',
            "argument_type": 'entity handle = threads.spawn("one", ["bad"])\n',
            "argument_boolean_type": 'entity handle = threads.spawn("one", [true])\n',
            "join_type": 'entity handle = threads.spawn("label", [])\ndisplay core.to_text(threads.join_number(handle))\n',
            "join_container_type": 'entity handle = threads.spawn("list_result", [])\ndisplay core.to_text(threads.join_number(handle))\n',
            "bad_handle": 'display core.to_text(threads.join_number(999))\n',
        }
        prefix = (
            "include threads\n"
            "task one(value: Number) -> Number { return value }\n"
            'task label() -> Text { return "label" }\n'
            "task list_result() -> Number[] { return [1] }\n"
        )
        for name, body in cases.items():
            with self.subTest(case=name):
                self.assert_matches(self.write(name + ".mtyx", prefix + body))

    def test_python_built_image_matches_source_run(self):
        source = self.write("image.mtyx", 'display "from image"\n')
        built = self.invoke(["build", source])
        self.assertEqual(built.returncode, 0, built.stderr)
        image = os.path.splitext(source)[0] + ".mtyxc"
        self.assert_matches(image)


if __name__ == "__main__":
    unittest.main()
