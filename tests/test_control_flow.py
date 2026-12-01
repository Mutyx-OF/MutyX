"""Control-flow code generation: break/continue in every loop form."""

from __future__ import annotations

import unittest

from tests.support import run_lines


class CountedLoopTests(unittest.TestCase):
    def test_break_in_a_counted_loop_inside_a_task(self):
        self.assertEqual(
            run_lines(
                """
task first_over(limit: Number) -> Number {
    entity i = 0
    loop limit {
        when i > 2 {
            break
        }
        i = i + 1
    }
    return i
}
display first_over(10)
display first_over(2)
"""
            ),
            ["3", "2"],
        )

    def test_break_in_a_top_level_counted_loop(self):
        self.assertEqual(
            run_lines(
                """
entity seen = 0
loop 10 {
    when seen == 4 {
        break
    }
    seen += 1
}
display seen
"""
            ),
            ["4"],
        )

    def test_continue_in_a_counted_loop_still_updates_the_counter(self):
        self.assertEqual(
            run_lines(
                """
entity total = 0
entity i = 0
loop 10 {
    i += 1
    when i % 2 == 0 {
        continue
    }
    total += i
}
display total
display i
"""
            ),
            ["25", "10"],
        )

    def test_nested_counted_loops_break_only_the_inner_one(self):
        self.assertEqual(
            run_lines(
                """
entity outer = 0
entity pairs = 0
loop 3 {
    entity inner = 0
    loop 10 {
        when inner == 2 {
            break
        }
        inner += 1
        pairs += 1
    }
    outer += 1
}
display outer
display pairs
"""
            ),
            ["3", "6"],
        )

    def test_break_in_an_infinite_loop_still_works(self):
        self.assertEqual(
            run_lines(
                """
entity i = 0
loop {
    when i == 5 {
        break
    }
    i += 1
}
display i
"""
            ),
            ["5"],
        )


if __name__ == "__main__":
    unittest.main()
