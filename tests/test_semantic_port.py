"""Differential test: the MutyX semantic pass 1 against the Python analyser.

``bootstrap/semantic.mtyx`` ports the declaration half of
``compiler/semantic.py``: structure and task signatures, type resolution,
duplicate detection and standard-library module resolution.  Expression
typing, scopes and slots (pass 2) are not ported yet, so this harness calls
only ``_collect_declarations`` and ``_handle_includes`` — running the full
``analyze()`` would fold pass-2 diagnostics into the comparison.

What is compared: structures (name and field types in declaration order),
tasks (function index, name, parameter types, return type), the resolved
module list, and every pass-1 diagnostic on code, line and column.

Why declaration order matters: the Python analyser walks the statements once,
so a task may only name a structure declared *before* it.  A two-pass port
would accept forward references; the ``forward_reference`` case pins that.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

from compiler.diagnostics import DiagnosticBag
from compiler.includes import expand_file_includes
from compiler.lexer import Lexer
from compiler.parser import Parser
from compiler.semantic import SemanticAnalyzer
from tests.support import ROOT
from tests.test_lexer_port import repository_sources

DRIVER = os.path.join(ROOT, "bootstrap", "semdump.mtyx")

CASES: dict[str, str] = {
    "duplicate_structure": "structure S {\n    a: Number\n}\nstructure S {\n    b: Number\n}\n",
    "duplicate_task": "task f() {\n}\ntask f() {\n}\n",
    "duplicate_field": "structure S {\n    a: Number,\n    a: Text\n}\n",
    "duplicate_parameter": "task f(a: Number, a: Text) {\n}\n",
    "unknown_type": "structure S {\n    a: Missing\n}\n",
    "nested_list": "task f(a: Number[][]) {\n}\n",
    "void_parameter": "task f(a: Void) {\n}\n",
    "any_return": "task f() -> Any {\n}\n",
    "any_parameter": "task f(a: Any) {\n}\n",
    "unknown_module": "include nonsense\n",
    "modules": "include math\ninclude text\ninclude math\n",
    "builtin_structure_name": "structure Number {\n    a: Number\n}\n",
    "forward_reference": "structure A {\n    b: B\n}\nstructure B {\n    x: Number\n}\n",
    "backward_reference": "structure B {\n    x: Number\n}\nstructure A {\n    b: B\n}\n",
    "list_of_structure": "structure P {\n    x: Number\n}\nstructure Q {\n    ps: P[],\n    names: Text[]\n}\n",
    "void_return": "task f() {\n}\n",
    "signature_kinds": "task f(a: Number, b: Decimal, c: Text, d: Boolean) -> Text[] {\n}\n",
    "duplicate_task_after_structure": "structure S {\n    a: Number\n}\ntask f(s: S) {\n}\ntask f(t: S) {\n}\n",
    "struct_then_task_uses_it": "structure P {\n    x: Number\n}\ntask f(p: P) -> P[] {\n}\n",
}


def normalized(path: str) -> str:
    """The one spelling both sides get: absolute, with '/' separators.

    MutyX has no abspath and its include paths split on '/', so an
    ``os.path.abspath`` string would hand the port backslashes on Windows.
    """
    return os.path.abspath(path).replace("\\", "/")


def expected_source(path: str) -> str:
    path = normalized(path)
    with open(path, "r", encoding="utf-8-sig") as handle:
        source = handle.read()

    lex_bag = DiagnosticBag(file=path, source=source)
    tokens = Lexer(source, file=path, diagnostics=lex_bag).tokenize()
    parse_bag = DiagnosticBag(file=path, source=source)
    program = Parser(tokens, file=path, diagnostics=parse_bag).parse()
    include_bag = DiagnosticBag(file=path, source=source)
    expanded = expand_file_includes(
        program, file=path, base_dir=os.path.dirname(path), diagnostics=include_bag
    )

    bag = DiagnosticBag(file=path, source=source)
    analyzer = SemanticAnalyzer(expanded, file=path, diagnostics=bag)
    analyzer._collect_declarations()
    analyzer._handle_includes()

    rows = [f"=== {path}"]
    for info in analyzer.structures.values():
        fields = ",".join(f"{name}:{ty}" for name, ty in info.fields)
        rows.append(f"STRUCT|{info.name}|{fields}")
    for info in analyzer.tasks.values():
        params = ",".join(
            f"{name}:{ty}" for name, ty in zip(info.param_names, info.param_types)
        )
        rows.append(
            f"TASK|{info.function_index}|{info.name}|{params}|{info.return_type}"
        )
    for module in analyzer.included:
        rows.append(f"MODULE|{module}")
    for diagnostic in bag.errors:
        rows.append(f"SERR|{diagnostic.code}|{diagnostic.line}|{diagnostic.column}")
    return "\n".join(rows)


def run_port(paths: list[str]) -> str:
    environment = dict(os.environ)
    environment["MUTYX_SEM_FILES"] = "\n".join(normalized(path) for path in paths)
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/semdump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX semantic pass failed to run:\n"
            + (result.stdout + result.stderr)[-3000:]
        )
    return result.stdout.rstrip("\n")


def compare(self: unittest.TestCase, paths: list[str]) -> None:
    expected = "\n".join(expected_source(path) for path in paths)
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
            problems.append(
                f"line {index + 1}:\n  python: {want[:400]}\n  mutyx : {got[:400]}"
            )
        if len(problems) == 6:
            break
    self.fail(
        "the MutyX pass 1 and the Python pass 1 disagree on "
        f"{len(problems)}+ rows\n" + "\n".join(problems)
    )


class RepositoryDeclarationTests(unittest.TestCase):
    def test_every_mutyx_source_declares_identically(self):
        paths = repository_sources()
        self.assertGreater(len(paths), 40)
        compare(self, paths)


class CaseDeclarationTests(unittest.TestCase):
    def test_declaration_and_error_cases_match(self):
        with tempfile.TemporaryDirectory() as directory:
            paths: list[str] = []
            for name, source in CASES.items():
                path = os.path.join(directory, name + ".mtyx")
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    handle.write(source)
                paths.append(path)
            compare(self, paths)


class CoverageTests(unittest.TestCase):
    def test_every_pass_one_diagnostic_is_exercised(self):
        codes: set[str] = set()
        for name, source in CASES.items():
            bag = DiagnosticBag(file=name, source=source)
            tokens = Lexer(source, file=name, diagnostics=bag).tokenize()
            program = Parser(tokens, file=name, diagnostics=bag).parse()
            semantic_bag = DiagnosticBag(file=name, source=source)
            analyzer = SemanticAnalyzer(program, file=name, diagnostics=semantic_bag)
            analyzer._collect_declarations()
            analyzer._handle_includes()
            codes.update(diagnostic.code for diagnostic in semantic_bag.errors)
        self.assertEqual(
            sorted({"MTX2001", "MTX2003", "MTX2007", "MTX2012"} - codes),
            [],
            "pass-1 diagnostics never compared by the port test",
        )


if __name__ == "__main__":
    unittest.main()
