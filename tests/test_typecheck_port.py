"""Differential test: the operator type rules, over every type pair.

``SemanticAnalyzer._binary_type`` is a pure function of the operator and the
two operand types (it only touches diagnostics for their messages), so the
port can be held to the Python implementation exhaustively rather than on a
sample: 18 binary operators x 11 x 11 types, plus 3 unary operators x 11.

Messages and suggestions are not compared; the resulting type is, because that
is what decides whether a program compiles and what codegen sees.
"""

from __future__ import annotations

import subprocess
import sys
import unittest

from compiler import ast_nodes as ast
from compiler.diagnostics import DiagnosticBag
from compiler.semantic import SemanticAnalyzer
from compiler.typesystem import (
    ANY,
    BOOLEAN,
    DECIMAL,
    ERROR,
    NUMBER,
    TEXT,
    VOID,
    list_type,
    structure_type,
)
from tests.support import ROOT

#: Order must match type_at() in bootstrap/typedump.mtyx.
TYPES = [
    NUMBER,
    DECIMAL,
    TEXT,
    BOOLEAN,
    VOID,
    ANY,
    list_type(NUMBER),
    list_type(TEXT),
    structure_type("P"),
    structure_type("Q"),
    ERROR,
]

BINARY_OPS = [
    "+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=",
    "&", "|", "^", "<<", ">>", "and", "or",
]

UNARY_OPS = ["-", "not", "~"]

TYPE_NAMES = ["Number", "Decimal", "Text", "Boolean", "Void", "Any",
              "Number[]", "Text[]", "P", "Q", "<error>"]


class _Node:
    line = 1
    column = 1


def expected_matrix() -> list[str]:
    analyzer = SemanticAnalyzer(ast.Program(statements=[]), DiagnosticBag())
    lines: list[str] = []
    for op in BINARY_OPS:
        for left in TYPES:
            for right in TYPES:
                result = analyzer._binary_type(op, left, right, _Node())
                lines.append(f"B|{op}|{left}|{right}|{result}")
    for op in UNARY_OPS:
        for operand in TYPES:
            result = analyzer._unary_type(op, operand, _Node())
            lines.append(f"U|{op}|{operand}|{result}")
    return lines


def port_matrix() -> list[str]:
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/typedump.mtyx"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if result.returncode != 0:
        raise AssertionError(result.stdout + result.stderr)
    return result.stdout.splitlines()


class OperatorTypeMatrixTests(unittest.TestCase):
    def test_matrix_matches_python(self):
        expected = expected_matrix()
        actual = port_matrix()
        self.assertEqual(len(expected), len(actual))
        for index, (want, got) in enumerate(zip(expected, actual)):
            if want != got:
                self.fail(f"line {index + 1}: expected {want!r}, got {got!r}")

    def test_matrix_is_the_whole_space(self):
        expected = expected_matrix()
        self.assertEqual(len(expected), len(BINARY_OPS) * len(TYPES) ** 2
                         + len(UNARY_OPS) * len(TYPES))
        # every operator must reject something, or the matrix is not exercising it
        for op in BINARY_OPS:
            rows = [line for line in expected if line.startswith(f"B|{op}|")]
            self.assertTrue(any(row.endswith("|<error>") for row in rows), op)
            self.assertTrue(any(not row.endswith("|<error>") for row in rows), op)


if __name__ == "__main__":
    unittest.main()
