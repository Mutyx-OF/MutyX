"""Tests for ``math.float_bits`` and ``math.bits_float``.

These two builtins exist for self-hosting: a MutyX Decimal is a host float,
Numbers are signed 64-bit integers, and nothing else in the language exposes
the bit pattern.  The bytecode writer stores a Decimal constant as the eight
bytes of its double, so a MutyX compiler cannot emit (or read) one without
them.

They are pinned against Python's own ``struct`` conversion, including the
awkward bit patterns: negative zero, subnormals, infinity and NaN.
"""

from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
import textwrap
import unittest

from stdlib import registry
import stdlib  # noqa: F401  (registers every module)
from tests.support import ROOT

#: Decimal literals whose spellings survive a round trip through the lexer.
VALUES = [
    "0.0",
    "-0.0",
    "1.5",
    "0.1",
    "123456789.123456789",
    "0.000000001",
    "2.5",
    "1.7976931348623157",
    "0.3333333333333333",
]

#: Raw bit patterns, including +inf, -inf, NaN, the smallest subnormal, the
#: largest finite double and a negative odd mantissa.
PATTERNS = [
    0,
    1,
    2,
    3,
    4503599627370497,
    4607182418800017408,   # 1.0
    9218868437227405312,   # +inf
    -4503599627370496,     # -inf
    9221120237041090560,   # canonical NaN
    -9223372036854775807,
]


def bits_of_text(text: str) -> int:
    return struct.unpack("<q", struct.pack("<d", float(text)))[0]


def run_program(source: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "program.mtyx")
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(textwrap.dedent(source))
        return subprocess.run(
            [sys.executable, "mutyx.py", "run", path],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=180,
        )


class RegistryTests(unittest.TestCase):
    def test_signatures(self):
        first = registry.get_builtin("math.float_bits")
        second = registry.get_builtin("math.bits_float")
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual((first.params, first.returns), (("Decimal",), "Number"))
        self.assertEqual((second.params, second.returns), (("Number",), "Decimal"))


class RoundTripTests(unittest.TestCase):
    def test_text_values_and_bit_patterns(self):
        values = ",\n    ".join(f'"{value}"' for value in VALUES)
        patterns = ",\n    ".join(str(value) for value in PATTERNS)
        source = f"""
            include core
            include math
            include text
            entity values: Text[] = [
                {values}
            ]
            loop each values as value {{
                display core.to_text(math.float_bits(core.to_decimal(value)))
            }}
            entity patterns: Number[] = [
                {patterns}
            ]
            loop each patterns as pattern {{
                display core.to_text(math.float_bits(math.bits_float(pattern)))
            }}
        """
        result = run_program(source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        expected = [str(bits_of_text(value)) for value in VALUES]
        expected += [str(pattern) for pattern in PATTERNS]
        self.assertEqual(result.stdout.strip().split("\n"), expected)

    def test_decimal_literals_keep_their_bits(self):
        literals = ["0.1", "1.5", "2.25", "0.6931471805599453", "-0.0"]
        source = "include core\ninclude math\n"
        for literal in literals:
            source += f"display core.to_text(math.float_bits({literal}))\n"
        result = run_program(source)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            result.stdout.strip().split("\n"),
            [str(bits_of_text(literal)) for literal in literals],
        )

    def test_type_checking(self):
        result = run_program('include math\ndisplay math.float_bits("x")\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MTX2013", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
