"""Regression tests: a Text stored into a list must stay a real Text.

Builtins receive their arguments unboxed (``TextObject`` -> ``str``).  Before
this was fixed, ``collections.push(texts, "a")`` appended the raw ``str``, so
``display`` still printed ``a`` but every later operation that needs a Text
failed at runtime:

    entity stack: Text[] = []
    collections.push(stack, "a")
    collections.push(stack, "b")
    display stack[0] + stack[1]      # MTX4002: 'add' cannot combine Text and Text

The fix boxes the value in ``collections.push``/``insert`` and keeps builtin
arguments on the operand stack for the duration of the call, so a list being
mutated cannot be collected by an allocation inside the builtin.

These tests run through the real CLI, because the bug only exists end to end.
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


class TextListStorageTests(unittest.TestCase):
    def assert_output(self, source: str, expected: str) -> None:
        result = run(source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), expected.strip())

    def test_pushed_literals_concatenate(self):
        self.assert_output(
            """
            include collections
            entity stack: Text[] = []
            collections.push(stack, "a")
            collections.push(stack, "b")
            display stack[0] + stack[1]
            entity out = ""
            entity index = 0
            loop collections.length(stack) {
                out = out + stack[index]
                index += 1
            }
            display out
            """,
            "ab\nab",
        )

    def test_pushed_and_inserted_texts_keep_their_text_functions(self):
        self.assert_output(
            """
            include collections
            include text
            entity names: Text[] = []
            collections.push(names, "beta")
            collections.insert(names, 0, "alpha")
            display text.length(names[0])
            display text.upper(names[1])
            display names[0] + "/" + names[1]
            display collections.join(names, " & ")
            """,
            "5\nBETA\nalpha/beta\nalpha & beta",
        )

    def test_split_elements_concatenate(self):
        # builtin *returns* were already boxed; this pins that too
        self.assert_output(
            """
            include text
            entity parts = text.split("a,b,c", ",")
            display parts[0] + parts[2] + parts[1]
            """,
            "acb",
        )

    def test_pushed_text_survives_a_collection(self):
        # A push that allocates right after another: if the list were not
        # reachable during the call, the collector could drop earlier items.
        self.assert_output(
            """
            include collections
            entity words: Text[] = []
            entity index = 0
            loop 500 {
                collections.push(words, "item" + core.to_text(index))
                index += 1
            }
            display collections.length(words)
            display words[0] + words[499]
            """,
            "500\nitem0item499",
        )


if __name__ == "__main__":
    unittest.main()
