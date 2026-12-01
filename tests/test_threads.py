"""Tests for the ``threads`` standard library module."""

from __future__ import annotations

import threading
import time as pytime
import unittest

from tests.support import ProgramError, run_lines, run_source


class ThreadJoinTests(unittest.TestCase):
    def test_spawn_and_join_number(self):
        self.assertEqual(
            run_lines(
                """
include threads

task square(n: Number) -> Number {
    return n * n
}

entity a = threads.spawn("square", [3])
entity b = threads.spawn("square", [4])
display threads.join_number(a)
display threads.join_number(b)
"""
            ),
            ["9", "16"],
        )

    def test_join_preserves_typed_results(self):
        self.assertEqual(
            run_lines(
                """
include threads

task label(n: Number) -> Text {
    return "task-" + core.to_text(n)
}

task half() -> Decimal {
    return 0.5
}

task yes() -> Boolean {
    return true
}

entity a = threads.spawn("label", [2])
entity b = threads.spawn("half", [])
entity c = threads.spawn("yes", [])
display threads.join_text(a)
display threads.join_decimal(b)
display threads.join_boolean(c)
"""
            ),
            ["task-2", "0.5", "true"],
        )

    def test_wait_and_done(self):
        self.assertEqual(
            run_lines(
                """
include threads
include time

task slow() -> Number {
    time.sleep(400)
    return 7
}

entity h = threads.spawn("slow", [])
display threads.done(h)
threads.wait(h)
display threads.done(h)
display 1
"""
            ),
            ["false", "true", "1"],
        )

    def test_task_output_goes_to_the_program_output(self):
        output, _, _ = run_source(
            """
include threads

task hello() -> Number {
    display "from-thread"
    return 1
}

entity h = threads.spawn("hello", [])
display threads.join_number(h)
"""
        )
        self.assertIn("from-thread", output)


class ThreadErrorTests(unittest.TestCase):
    def assert_program_fails(self, source: str, code: str) -> None:
        with self.assertRaises(ProgramError) as caught:
            run_source(source)
        self.assertIn(code, str(caught.exception))

    def test_runtime_error_propagates_from_the_task(self):
        self.assert_program_fails(
            """
include threads

task boom() -> Decimal {
    return 1 / 0
}

entity h = threads.spawn("boom", [])
display threads.join_decimal(h)
""",
            "MTX4001",
        )

    def test_unknown_task_name(self):
        self.assert_program_fails(
            """
include threads

task one(a: Number) -> Number {
    return a
}

entity h = threads.spawn("nope", [1])
display threads.join_number(h)
""",
            "MTX4011",
        )

    def test_wrong_argument_count(self):
        self.assert_program_fails(
            """
include threads

task one(a: Number) -> Number {
    return a
}

entity h = threads.spawn("one", [])
display threads.join_number(h)
""",
            "MTX4011",
        )

    def test_wrong_argument_type(self):
        self.assert_program_fails(
            """
include threads

task one(a: Number) -> Number {
    return a
}

entity h = threads.spawn("one", ["text"])
display threads.join_number(h)
""",
            "MTX4011",
        )

    def test_join_with_the_wrong_result_type(self):
        self.assert_program_fails(
            """
include threads

task label() -> Text {
    return "x"
}

entity h = threads.spawn("label", [])
display threads.join_number(h)
""",
            "MTX4002",
        )

    def test_bad_handle(self):
        self.assert_program_fails(
            """
include threads

task one() -> Number {
    return 1
}

display threads.join_number(999)
""",
            "MTX4011",
        )


class ThreadIsolationTests(unittest.TestCase):
    def test_arguments_are_copied_into_the_thread(self):
        self.assertEqual(
            run_lines(
                """
include threads
include collections

task mutate(xs: Number[]) -> Number {
    collections.push(xs, 99)
    return collections.length(xs)
}

entity mine: Number[] = [1]
entity h = threads.spawn("mutate", [mine])
display threads.join_number(h)
display collections.length(mine)
"""
            ),
            ["2", "1"],
        )

    def test_cpu_count_is_positive(self):
        (count,) = run_lines(
            """
include threads
display threads.cpu_count()
"""
        )
        self.assertGreaterEqual(int(count), 1)


class ThreadConcurrencyTests(unittest.TestCase):
    def test_blocking_tasks_overlap(self):
        started = pytime.perf_counter()
        output = run_lines(
            """
include threads
include time

task nap() -> Number {
    time.sleep(150)
    return 1
}

entity a = threads.spawn("nap", [])
entity b = threads.spawn("nap", [])
entity c = threads.spawn("nap", [])
display threads.join_number(a) + threads.join_number(b) + threads.join_number(c)
"""
        )
        elapsed = pytime.perf_counter() - started
        self.assertEqual(output, ["3"])
        # Serially this is 450 ms; overlapping it is ~150 ms.  Leave generous
        # room for a loaded machine, but still fail if the tasks serialise.
        self.assertLess(elapsed, 0.40)

    def test_unjoined_tasks_are_joined_at_shutdown(self):
        started = pytime.perf_counter()
        output, _, _ = run_source(
            """
include threads
include time

task background() -> Number {
    time.sleep(200)
    return 1
}

entity h = threads.spawn("background", [])
display threads.done(h)
"""
        )
        elapsed = pytime.perf_counter() - started
        self.assertEqual(output.splitlines()[0], "false")
        self.assertLess(elapsed, 3.0)
        alive = [
            thread.name
            for thread in threading.enumerate()
            if thread.name.startswith("mutyx-thread-")
        ]
        self.assertEqual(alive, [])


if __name__ == "__main__":
    unittest.main()
