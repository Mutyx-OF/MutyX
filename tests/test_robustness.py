"""Robustness: pathological input is reported, never a Python traceback.

The parser and the semantic analyser both recurse, so a source with thousands
of nested parentheses (or one expression with thousands of operators) used to
escape as ``RecursionError`` — a crash in the compiler, and a Python traceback
shown to the programmer.  These tests pin the MTX1015 diagnostic in place and
keep the packaging list honest.
"""

from __future__ import annotations

import os
import unittest

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    tomllib = None

from compiler.diagnostics import MTX_SOURCE_TOO_COMPLEX
from compiler.pipeline import compile_source
from tests.support import ROOT

ROOT_DIRS = ("compiler", "runtime", "stdlib", "systems")


class PathologicalSourceTests(unittest.TestCase):
    def test_deeply_nested_parentheses_report_mtx1015(self):
        source = "display " + "(" * 5000 + "1" + ")" * 5000 + "\n"
        result = compile_source(source)
        self.assertFalse(result.ok)
        codes = [d.code for d in result.diagnostics.errors]
        self.assertEqual(codes, [MTX_SOURCE_TOO_COMPLEX])

    def test_a_single_expression_with_thousands_of_operators_reports_mtx1015(self):
        source = "display " + " + ".join(["1"] * 4000) + "\n"
        result = compile_source(source)
        self.assertFalse(result.ok)
        codes = [d.code for d in result.diagnostics.errors]
        self.assertEqual(codes, [MTX_SOURCE_TOO_COMPLEX])

    def test_the_diagnostic_carries_a_suggestion(self):
        source = "display " + "(" * 5000 + "1" + ")" * 5000 + "\n"
        diagnostic = compile_source(source).diagnostics.first_error
        self.assertIsNotNone(diagnostic)
        self.assertTrue(diagnostic.suggestion)

    def test_a_reasonably_nested_expression_still_compiles(self):
        source = "display " + "(" * 20 + "1" + ")" * 20 + "\n"
        result = compile_source(source)
        self.assertTrue(result.ok, result.diagnostics.render())

    def test_a_reasonably_long_expression_still_compiles(self):
        source = "display " + " + ".join(["1"] * 200) + "\n"
        result = compile_source(source)
        self.assertTrue(result.ok, result.diagnostics.render())


@unittest.skipIf(tomllib is None, "tomllib needs Python 3.11+")
class PackagingTests(unittest.TestCase):
    def test_every_package_is_declared_in_pyproject(self):
        """A package missing from ``packages`` breaks ``pip install``.

        ``compiler/llvm`` was absent for several releases, so an installed
        MutyX raised ``ModuleNotFoundError: No module named 'compiler.llvm'``
        the moment the LLVM back end was imported.
        """

        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as handle:
            config = tomllib.load(handle)
        declared = set(config["tool"]["setuptools"]["packages"])

        found: set[str] = set()
        for top in ROOT_DIRS:
            for base, dirs, files in os.walk(os.path.join(ROOT, top)):
                dirs[:] = sorted(d for d in dirs if d != "__pycache__")
                if "__init__.py" in files:
                    found.add(os.path.relpath(base, ROOT).replace(os.sep, "."))

        self.assertEqual(sorted(found - declared), [])


if __name__ == "__main__":
    unittest.main()
