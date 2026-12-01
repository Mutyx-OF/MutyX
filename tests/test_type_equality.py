"""Regression tests: `==` accepts two values of the same compound type.

The type checker used object identity (``left is right``) when deciding
whether ``==`` applies.  That is true for the primitive singletons, but
``P`` and ``Number[]`` types are freshly built objects, so this was rejected:

    structure P { x: Number }
    display P(1) == P(1)      # MTX2009: Cannot compare P with P

The runtime was always able to compare them (``ListObject``/``StructObject``
have no value equality, so comparison is by reference, consistent with the
language's "structures are passed by reference"), so the checker was simply
stricter than the language reference, which allows ``==`` on equal types.

These tests pin both halves: same-type comparison compiles, and values of
different types are still rejected at compile time.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

from tests.support import ROOT


def run(source: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "program.mtyx")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source))
        return subprocess.run(
            [sys.executable, "mutyx.py", "run", path],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )


class SameTypeEqualityTests(unittest.TestCase):
    def assert_output(self, source: str, expected: str) -> None:
        result = run(source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), expected.strip())

    def test_structures_of_the_same_type_compare(self):
        self.assert_output(
            """
            structure P {
                x: Number
            }
            entity a = P(1)
            entity b = P(1)
            display a == a
            display a == b
            display a != b
            """,
            # compounds compare by reference: a == a is the same object
            "true\nfalse\ntrue",
        )

    def test_lists_of_the_same_type_compare(self):
        self.assert_output(
            """
            entity xs = [1, 2]
            entity ys = [1, 2]
            display xs == xs
            display xs == ys
            entity copy = xs
            display copy == xs
            """,
            "true\nfalse\ntrue",
        )

    def test_primitive_comparisons_are_unchanged(self):
        self.assert_output(
            """
            display 1 == 1
            display 1 == 1.5
            display "a" == "a"
            display "a" == "b"
            display true == false
            """,
            "true\nfalse\ntrue\nfalse\nfalse",
        )

    def test_different_types_are_still_rejected(self):
        for source in (
            'display 1 == "1"\n',
            'structure P {\n    x: Number\n}\ndisplay P(1) == 1\n',
            'structure P {\n    x: Number\n}\nstructure Q {\n    x: Number\n}\n'
            'display P(1) == Q(1)\n',
            'entity numbers = [1]\nentity names = ["a"]\ndisplay numbers == names\n',
        ):
            with self.subTest(source=source):
                result = run(source)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("MTX2009", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
