"""Verify the generated MutyX Unicode printability ranges against Python."""

from __future__ import annotations

import bisect
import re
import unicodedata
import unittest
from pathlib import Path

from tests.support import ROOT


class UnicodePrintableTableTests(unittest.TestCase):
    def test_ranges_match_python_unicode_database(self):
        source = Path(ROOT, "bootstrap", "unicode.mtyx").read_text(encoding="utf-8")
        version = re.search(r"Unicode ([0-9]+(?:\.[0-9]+)+)", source)
        self.assertIsNotNone(version)
        self.assertEqual(version.group(1), unicodedata.unidata_version)

        table = re.search(
            r"entity ranges: Number\[\] = \[(.*?)\n    \]",
            source,
            re.DOTALL,
        )
        self.assertIsNotNone(table)
        values = [int(value) for value in re.findall(r"\d+", table.group(1))]
        self.assertEqual(len(values) % 2, 0)
        ranges = list(zip(values[::2], values[1::2]))
        starts = [first for first, _ in ranges]
        self.assertTrue(all(first <= last for first, last in ranges))
        self.assertTrue(all(ranges[i - 1][1] + 1 < ranges[i][0] for i in range(1, len(ranges))))

        for codepoint in range(0x110000):
            index = bisect.bisect_right(starts, codepoint) - 1
            table_printable = not (
                index >= 0 and codepoint <= ranges[index][1]
            )
            expected = chr(codepoint).isprintable()
            self.assertEqual(
                table_printable,
                expected,
                f"Unicode printability mismatch at U+{codepoint:04X}",
            )


if __name__ == "__main__":
    unittest.main()
