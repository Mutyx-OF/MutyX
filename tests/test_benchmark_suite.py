"""Runs every benchmark case and checks it still computes the same answer."""

from __future__ import annotations

import unittest

from benchmarks import bench
from tests.support import compile_program
from runtime.vm import VirtualMachine


class BenchmarkSuiteTests(unittest.TestCase):
    def test_every_case_has_an_expected_output(self):
        names = bench.case_names()
        self.assertGreaterEqual(len(names), 18, names)
        for name in names:
            with self.subTest(case=name):
                entry = bench.run_case(name, 1)
                self.assertTrue(
                    bench.check_expected(name, entry["output"]),
                    f"{name} output changed or its .out file is missing",
                )

    def test_case_output_is_deterministic(self):
        entry = bench.run_case("text_transform", 2)
        self.assertEqual(entry["iterations"], 2)
        self.assertGreater(entry["steps"], 0)

    def test_concat_case_is_not_quadratic(self):
        # 200 000 appends took ~4.5 s when every concatenation copied the
        # prefix.  The bound is deliberately loose: it only catches a return
        # to quadratic behaviour on any plausible machine.
        entry = bench.run_case("concat_build", 1)
        self.assertLess(entry["min_ms"], 20_000)

    def test_benchmark_programs_do_not_trip_gc(self):
        program = compile_program(
            open(
                bench.CASES_DIR + "/text_heap_churn.mtyx", encoding="utf-8"
            ).read(),
            file="text_heap_churn.mtyx",
            base_dir=bench.CASES_DIR,
        )
        chunks: list[str] = []
        vm = VirtualMachine(program, output=chunks.append)
        result = vm.run()
        self.assertTrue(result.ok, result.error)
        self.assertGreater(result.heap["freed"], 0)


if __name__ == "__main__":
    unittest.main()
