"""Differential test: the MutyX parser port against the Python parser.

``bootstrap/parser.mtyx`` parses tokens from ``bootstrap/lexer.mtyx`` into the
flat arena in ``bootstrap/ast.mtyx``.  This test proves the port: both parsers
read the same source and their trees are compared as text.

MutyX has no recursive structures, so the tree is an arena of nodes whose
children are indices.  Both sides therefore dump it the same way: breadth
first from the root, one line per node,

    dump_index|kind|line|column|t<s1>|t<s2>|n1|f1|a|b|c|many

where ``a``/``b``/``c`` are dump indices or -1, ``many`` is a comma separated
list, and a Text field is ``t`` + code points joined by ``.``.  Numbering by
traversal (not by construction) is what lets a bottom-up parser and a
top-down tree builder produce identical output.

Deliberately not compared
-------------------------
* The semantic analyser's annotations (``slot``, ``function_index``,
  ``builtin_index``, ``field_index``, ``callee_kind``, list/index/item slots):
  the parser never sets them.
* A Decimal literal's *value*.  ``n1`` is 0 for both number kinds on both
  sides, so host float formatting cannot leak into the dump; the literal is
  already proven recognised by ``tests/test_lexer_port.py``.
* Diagnostic wording; code, line and column are compared.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

from compiler.ast_nodes import Node
from compiler.diagnostics import DiagnosticBag
from compiler.lexer import Lexer
from compiler.parser import Parser
from tests.support import ROOT
from tests.test_lexer_port import repository_sources

DRIVER = os.path.join(ROOT, "bootstrap", "astdump.mtyx")

#: Sources that reach node kinds the repository never uses, and syntax errors.
CASES: dict[str, str] = {
    "unsafe": "unsafe {\n    display 1\n}\n",
    "assignments": "x = 1\nx += 2\nx -= 3\nx *= 4\nx /= 5\nx %= 6\n",
    "field_assignment": "point.x = 1\npoint.x += 2\n",
    "index_assignment": "items[0] = 1\nitems[i + 1] = 2\n",
    "break_continue": "loop {\n    break\n}\nloop {\n    continue\n}\n",
    "each_loop": "loop each values as item {\n    display item\n}\n",
    "when_chain": "when a {\n    display 1\n} elsewhen b {\n    display 2\n} elsewhen {\n    display 3\n} else {\n    display 4\n}\n",
    "calls": "f()\ng(1, 2)\nmath.sqrt(4)\npoint.x\n",
    "list_literals": "entity a: Number[] = []\nentity b = [1, 2, 3]\n",
    "types": "entity a: Number = 1\nentity b: Number[] = [1]\nentity c: Point = p\n",
    "tasks": "task f(a: Number, b: Text[]) -> Number {\n    return a\n}\ntask g() {\n    return\n}\n",
    "structures": "structure S {\n    a: Number,\n    b: Text[]\n}\nstructure Empty {\n}\n",
    "includes": 'include math\ninclude "lib/thing.mtyx"\n',
    "precedence": "display 1 + 2 * 3 & 4 == 5 and not x or y << 2 + 1\n",
    "unary": "display -1\ndisplay not x\ndisplay ~x\n",
    "postfix": "display a[0].b[1].c\n",
    "semicolons": "display 1;;;display 2;\n",
    "nested_when": "when a {\n    when b {\n        display 1\n    } else {\n        display 2\n    }\n}\n",
    # syntax errors: diagnostics must agree on code, line and column
    "err_entity_no_value": "entity x\n",
    "err_when_no_condition": "when {\n    display 1\n}\n",
    "err_else_alone": "else {\n    display 1\n}\n",
    "err_unclosed_block": "when true {\n    display 1\n",
    "err_task_parameter": "task f(1) {\n}\n",
    "err_structure_field": "structure S {\n    a Number\n}\n",
    "err_assignment_target": "1 = 2\n",
    "err_bad_expression": "display )\n",
    "err_eof_expression": "display\n",
    "err_two_statements": "entity a\nentity b\n",
    "err_list_unclosed": "entity a = [1, 2\n",
    "err_call_unclosed": "f(1,\n",
    "err_else_after_else": "when a {\n} else {\n} else {\n}\n",
}


def _child(value) -> list:
    return [] if value is None else [value]


def slots(node: Node):
    """(s1, s2, n1, f1, a, b, c, many) — the table in bootstrap/ast.mtyx."""

    kind = type(node).__name__
    if kind == "NumberLiteral":
        return (
            getattr(node, "raw", ""),
            "",
            0 if node.is_decimal else int(node.value),
            node.is_decimal,
            [], [], [], [],
        )
    if kind == "TextLiteral":
        return node.value, "", 0, False, [], [], [], []
    if kind == "BooleanLiteral":
        return "", "", 0, node.value, [], [], [], []
    if kind == "Identifier":
        return node.name, "", 0, False, [], [], [], []
    if kind == "Unary":
        return node.op, "", 0, False, _child(node.operand), [], [], []
    if kind == "Binary":
        return node.op, "", 0, False, _child(node.left), _child(node.right), [], []
    if kind == "ListLiteral":
        return "", "", 0, False, [], [], [], node.items
    if kind == "IndexAccess":
        return "", "", 0, False, _child(node.target), _child(node.index), [], []
    if kind == "Call":
        return (
            node.namespace or "",
            node.name,
            0,
            node.namespace is not None,
            [], [], [], node.args,
        )
    if kind == "MemberAccess":
        return node.field, "", 0, False, _child(node.target), [], [], []
    if kind in {"Program", "Block"}:
        return "", "", 0, False, [], [], [], node.statements
    if kind == "EntityDecl":
        return (
            node.name,
            node.type_name or "",
            0,
            node.type_name is not None,
            _child(node.value), [], [], [],
        )
    if kind == "Assignment":
        return node.name, node.op, 0, False, _child(node.value), [], [], []
    if kind == "FieldAssignment":
        return node.field, node.op, 0, False, _child(node.target), _child(node.value), [], []
    if kind == "IndexAssignment":
        return node.name, node.op, 0, False, _child(node.index), _child(node.value), [], []
    if kind == "UnsafeStmt":
        return "", "", 0, False, _child(node.body), [], [], []
    if kind == "DisplayStmt":
        return "", "", 0, False, _child(node.value), [], [], []
    if kind == "WhenBranch":
        return "", "", 0, False, _child(node.condition), _child(node.body), [], []
    if kind == "WhenStmt":
        return "", "", 0, False, [], [], [], node.branches
    if kind == "LoopStmt":
        return "", "", 0, False, _child(node.count), _child(node.body), [], []
    if kind == "EachLoopStmt":
        return node.target_name, "", 0, False, _child(node.iterable), _child(node.body), [], []
    if kind in {"BreakStmt", "ContinueStmt"}:
        return "", "", 0, False, [], [], [], []
    if kind == "Parameter":
        return node.name, node.type_name, 0, False, [], [], [], []
    if kind == "TaskDecl":
        return (
            node.name,
            node.return_type_name or "",
            0,
            node.return_type_name is not None,
            _child(node.body), [], [], node.params,
        )
    if kind == "ReturnStmt":
        return "", "", 0, False, _child(node.value), [], [], []
    if kind == "IncludeStmt":
        return node.module, "", 0, False, [], [], [], []
    if kind == "FieldDecl":
        return node.name, node.type_name, 0, False, [], [], [], []
    if kind == "StructureDecl":
        return node.name, "", 0, False, [], [], [], node.fields
    if kind == "ExpressionStmt":
        return "", "", 0, False, _child(node.expression), [], [], []
    raise AssertionError(f"no slot mapping for {kind}")


def _codes(value: str) -> str:
    return "t" + ".".join(str(ord(ch)) for ch in value)


def children_of(node: Node) -> list[Node]:
    s1, s2, n1, f1, a, b, c, many = slots(node)
    return list(a) + list(b) + list(c) + list(many)


def render(program: Node) -> list[str]:
    """Breadth-first dump, mirroring ``dump_tree`` in bootstrap/ast.mtyx."""

    order: list[Node] = []
    numbering: dict[int, int] = {}
    queue: list[Node] = [program]
    index = 0
    while index < len(queue):
        node = queue[index]
        index += 1
        numbering[id(node)] = len(order)
        order.append(node)
        queue.extend(children_of(node))

    rows: list[str] = []
    for position, node in enumerate(order):
        s1, s2, n1, f1, a, b, c, many = slots(node)

        def slot_index(values: list) -> str:
            return str(numbering[id(values[0])]) if values else "-1"

        row = (
            f"{position}|{type(node).__name__}|{node.line}|{node.column}|"
            f"{_codes(s1)}|{_codes(s2)}|{n1}|{'true' if f1 else 'false'}|"
            f"{slot_index(a)}|{slot_index(b)}|{slot_index(c)}|"
            + ",".join(str(numbering[id(child)]) for child in many)
        )
        rows.append(row)
    return rows


def parse_python(source: str, label: str):
    """Lex and parse with separate bags, mirroring the two MutyX lists."""

    lex_diagnostics = DiagnosticBag(file=label, source=source)
    tokens = Lexer(source, file=label, diagnostics=lex_diagnostics).tokenize()
    parse_diagnostics = DiagnosticBag(file=label, source=source)
    program = Parser(tokens, file=label, diagnostics=parse_diagnostics).parse()
    return program, lex_diagnostics, parse_diagnostics


def expected_source(label: str, source: str) -> str:
    program, lex_diagnostics, parse_diagnostics = parse_python(source, label)
    rows = [f"=== {label}"] + render(program)
    for diagnostic in lex_diagnostics.errors:
        rows.append(f"ERR|{diagnostic.code}|{diagnostic.line}|{diagnostic.column}")
    for diagnostic in parse_diagnostics.errors:
        rows.append(f"PERR|{diagnostic.code}|{diagnostic.line}|{diagnostic.column}")
    return "\n".join(rows)


def expected_file(path: str) -> str:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return expected_source(path, handle.read())


def run_port(paths: list[str] | None = None, text: str | None = None) -> str:
    environment = dict(os.environ)
    environment.pop("MUTYX_AST_TEXT", None)
    if text is not None:
        environment["MUTYX_AST_TEXT"] = text
    environment["MUTYX_AST_FILES"] = "\n".join(paths or [])
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/astdump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX parser failed to run:\n" + (result.stdout + result.stderr)[-3000:]
        )
    return result.stdout.rstrip("\n")


def compare(self: unittest.TestCase, paths: list[str]) -> None:
    expected = "\n".join(expected_file(path) for path in paths)
    actual = run_port(paths)
    if actual == expected:
        return
    expected_lines = expected.split("\n")
    actual_lines = actual.split("\n")
    problems: list[str] = []
    for index in range(max(len(expected_lines), len(actual_lines))):
        want = expected_lines[index] if index < len(expected_lines) else "<missing>"
        got = actual_lines[index] if index < len(actual_lines) else "<missing>"
        if want != got:
            problems.append(f"line {index + 1}:\n  python: {want[:400]}\n  mutyx : {got[:400]}")
        if len(problems) == 6:
            break
    self.fail(
        f"the MutyX parser and the Python parser disagree on {len(problems)}+ rows\n"
        + "\n".join(problems)
    )


class RepositoryTreeTests(unittest.TestCase):
    def test_every_mutyx_source_parses_identically(self):
        paths = repository_sources()
        self.assertGreater(len(paths), 30)
        compare(self, paths)


class CaseTreeTests(unittest.TestCase):
    def test_syntax_cases_and_errors_match(self):
        with tempfile.TemporaryDirectory() as directory:
            paths: list[str] = []
            for name, source in CASES.items():
                path = os.path.join(directory, name + ".mtyx")
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    handle.write(source)
                paths.append(path)
            compare(self, paths)


class CoverageTests(unittest.TestCase):
    def test_the_corpus_builds_every_node_kind(self):
        kinds: set[str] = set()

        def collect(source: str, label: str) -> None:
            program, _, _ = parse_python(source, label)
            stack = [program]
            while stack:
                node = stack.pop()
                kinds.add(type(node).__name__)
                stack.extend(children_of(node))

        for path in repository_sources():
            with open(os.path.join(ROOT, path), "r", encoding="utf-8-sig") as handle:
                collect(handle.read(), path)
        for name, source in CASES.items():
            collect(source, name)

        import compiler.ast_nodes as ast_module

        concrete = {
            name
            for name in dir(ast_module)
            if name[:1].isupper() and name not in {"Node", "Expression", "Statement"}
        }
        self.assertEqual(sorted(concrete - kinds), [], "node kinds never built by tests")


if __name__ == "__main__":
    unittest.main()
