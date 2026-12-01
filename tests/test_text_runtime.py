"""Tests for the lazy-rope Text runtime and the allocation-budget collector."""

from __future__ import annotations

import unittest

from tests.support import ProgramError, compile_program, run_lines, run_source
from runtime.memory import OBJECT_OVERHEAD, Heap, TextObject
from runtime.vm import VirtualMachine


def flatten_leaves(node: TextObject) -> list[TextObject]:
    leaves: list[TextObject] = []
    pending = [node]
    while pending:
        current = pending.pop()
        if current._value is not None:
            leaves.append(current)
        else:
            pending.append(current._right)
            pending.append(current._left)
    return leaves


class TextObjectTests(unittest.TestCase):
    def test_leaf_length_value_and_size(self):
        leaf = TextObject("hello")
        self.assertEqual(leaf.length, 5)
        self.assertEqual(leaf.value, "hello")
        self.assertEqual(list(leaf.children()), [])
        self.assertEqual(leaf.size_bytes(), OBJECT_OVERHEAD + 2 * 5)

    def test_concat_is_o1_and_copies_nothing(self):
        parts = [TextObject("x") for _ in range(1000)]
        node = parts[0]
        for part in parts[1:]:
            node = TextObject.concat(node, part)

        # Concatenation itself allocated one node per append: length is known
        # without flattening, and no leaf was copied.
        self.assertEqual(node.length, 1000)
        self.assertIsNone(node._value)
        leaves = flatten_leaves(node)
        self.assertEqual(len(leaves), 1000)
        self.assertEqual(sum(leaf.length for leaf in leaves), 1000)

        self.assertEqual(node.value, "x" * 1000)
        # Flattening cached the result and dropped the rope links.
        self.assertIsNone(node._left)
        self.assertIsNone(node._right)
        self.assertIs(node.value, node.value)

    def test_concat_node_owns_no_characters(self):
        left = TextObject("abc")
        right = TextObject("de")
        node = TextObject.concat(left, right)
        self.assertEqual(node.size_bytes(), OBJECT_OVERHEAD)
        self.assertEqual(node.length, 5)

    def test_deep_rope_flattens_without_recursion(self):
        node = TextObject("z")
        for _ in range(200_000):
            node = TextObject.concat(node, TextObject("z"))
        self.assertEqual(node.length, 200_001)
        value = node.value  # iterative flatten, no RecursionError
        self.assertEqual(len(value), 200_001)
        self.assertEqual(value[:3], "zzz")
        self.assertEqual(value[-3:], "zzz")

    def test_heap_charges_only_leaves(self):
        heap = Heap(gc_threshold=10_000_000)
        left = heap.alloc_text("abcd")
        right = heap.alloc_text("ef")
        node = heap.concat_text(left, right)
        total = sum(obj.size_bytes() for obj in heap.objects)
        self.assertEqual(
            total,
            left.size_bytes() + right.size_bytes() + OBJECT_OVERHEAD,
        )
        self.assertEqual(node.value, "abcdef")


class GCBudgetTests(unittest.TestCase):
    def test_budget_after_collection_tracks_live_size(self):
        heap = Heap(gc_threshold=1024)
        heap.set_collector(lambda _heap: None)
        heap.alloc_text("live" * 100)
        self.assertGreater(heap.bytes_allocated, 0)
        heap.after_collection()
        self.assertEqual(
            heap._budget, max(heap.gc_threshold, heap.bytes_allocated * 2)
        )

    def test_small_live_heap_does_not_collect_per_allocation(self):
        program = compile_program(
            """
            include text

            entity total = 0
            entity i = 0
            loop 20000 {
                entity t = text.upper(core.to_text(i))
                total += text.length(t)
                i += 1
            }
            display total
            """
        )
        chunks: list[str] = []
        vm = VirtualMachine(program, output=chunks.append)
        result = vm.run()
        self.assertTrue(result.ok, result.error)
        # The pre-rope collector ran once per allocation here (tens of
        # thousands); the budget makes it a few dozen at most.
        self.assertGreater(result.heap["collections"], 0)
        self.assertLess(result.heap["collections"], 200)


class TextSemanticsTests(unittest.TestCase):
    PROGRAM = """
include text
include collections

structure Label {
    value: Text,
    tags: Text[]
}

entity a = "ab"
entity b = a
a = a + "cd"
display a
display b
display text.length(a)
display a == "abcd"
display a != "ab"
display text.upper(a)
display text.slice(a, 1, 3)
display text.char_at(a, 0)
display text.index_of(a, "cd")
display text.contains(a, "bc")
display text.starts_with(a, "ab")
display text.ends_with(a, "cd")
display text.replace(a, "ab", "xy")
display text.repeat("ab", 3)
display text.trim("  pad  ")
display a < "b"
entity parts = text.split("a,b,c", ",")
display collections.length(parts)
display collections.join(parts, "-")
entity l = Label("tag", parts)
l.value = l.value + "!"
display l.value
entity names: Text[] = ["b", "a"]
collections.sort_text(names)
display names
entity built = ""
entity i = 0
loop 10000 {
    built = built + text.from_code(65 + i % 26)
    i += 1
}
display text.length(built)
display text.code_at(built, 9999)
"""

    EXPECTED = [
        "abcd",
        "ab",
        "4",
        "true",
        "true",
        "ABCD",
        "bc",
        "a",
        "2",
        "true",
        "true",
        "true",
        "xycd",
        "ababab",
        "pad",
        "true",
        "3",
        "a-b-c",
        "tag!",
        '["a", "b"]',
        "10000",
        "80",
    ]

    def test_text_operations(self):
        self.assertEqual(run_lines(self.PROGRAM), self.EXPECTED)

    def test_output_is_identical_at_every_gc_threshold(self):
        for threshold in (1, 8, 128, 64 * 1024):
            with self.subTest(gc_threshold=threshold):
                self.assertEqual(
                    run_lines(self.PROGRAM, gc_threshold=threshold),
                    self.EXPECTED,
                )

    def test_recursive_text_task_under_constant_gc(self):
        self.assertEqual(
            run_lines(
                """
include text

task build(n: Number) -> Text {
    when n == 0 {
        return "x"
    }
    return "x" + build(n - 1)
}
entity value = build(500)
display text.length(value)
display text.char_at(value, 499)
""",
                gc_threshold=1,
            ),
            ["501", "x"],
        )


class VmRegressionTests(unittest.TestCase):
    def test_floored_modulo(self):
        self.assertEqual(
            run_lines(
                """
display 7 % 3
display -7 % 3
display 7 % -3
display -7 % -3
display 0 % 5
display -1 % 2
display 1 % -2
"""
            ),
            ["1", "2", "-2", "-1", "0", "1", "-1"],
        )

    def test_tiny_gc_threshold_during_constant_loading(self):
        program = compile_program('display "ok"\ndisplay 2 + 2\n')
        chunks: list[str] = []
        vm = VirtualMachine(program, output=chunks.append, gc_threshold=1)
        result = vm.run()
        self.assertTrue(result.ok, result.error)
        self.assertEqual("".join(chunks), "ok\n4\n")

    def test_concatenating_keeps_operands_rooted_under_gc(self):
        # A constant pool of distinct Texts and a tight GC threshold: if the
        # operands were not re-rooted across allocation, flattening the rope
        # would read a collected leaf.
        source = """
include text

entity s = ""
entity i = 0
loop 2000 {
    s = s + text.slice("abcdefghij", 0, 1 + i % 10)
    i += 1
}
display text.length(s)
display text.char_at(s, 0)
"""
        outputs = {
            tuple(run_lines(source, gc_threshold=threshold))
            for threshold in (1, 4, 64)
        }
        self.assertEqual(len(outputs), 1)
        (length, first), = outputs
        self.assertEqual(first, "a")
        self.assertGreater(int(length), 2000)

    def test_compile_error_is_reported_not_swallowed(self):
        with self.assertRaises(ProgramError):
            run_source("entity x = 1 +")


if __name__ == "__main__":
    unittest.main()
