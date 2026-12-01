"""Differential test: the MutyX semantic pass 2 against the Python analyser.

``bootstrap/analyze.mtyx`` ports the rest of ``compiler/semantic.py``: lexical
scopes and frame slots, every statement kind, expression typing, call
resolution (tasks, structure constructors and the generated builtin table),
termination analysis, and the annotations codegen reads.

This harness runs the *whole* analysis on both sides and compares, per node in
breadth-first order:

* the type of the node (``ty``), its frame ``slot``,
* ``callee_kind`` with the task function index, builtin index or structure
  index a call resolved to, and the call's parameter types,
* ``field_index`` on field access and field assignment,
* ``counter_slot`` / ``list_slot`` / ``index_slot`` / ``item_slot``,
* plus the script and per-task ``max_locals``, the builtin registration order,
  and every diagnostic (code, line, column) in emission order.

Messages and suggestions are not compared: the port uses plain wording rather
than reproducing difflib's nearest-match suggestions, which the earlier stage
notes already explain.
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
from tests.test_parser_port import children_of

CASES: dict[str, str] = {
    # entities and assignment
    "unknown_entity": "display missing\n",
    "entity_mismatch": 'entity n: Number = "x"\n',
    "entity_void": "task z() {\n}\nentity n = z()\n",
    "entity_any": "entity n: Any = 1\n",
    "entity_void_type": "entity n: Void = 1\n",
    "duplicate_entity": "entity a = 1\nentity a = 2\n",
    "assign_unknown": "missing = 1\n",
    "assign_void": "task z() {\n}\nentity n = 1\nn = z()\n",
    "assign_mismatch": 'entity n = 1\nn = "x"\n',
    "assign_compound": 'entity t = "a"\nt += 1\n',
    "assign_number_division": "entity n: Number = 4\nn = n / 2\n",
    # lists
    "empty_list": "entity xs = []\n",
    "list_mismatch": 'entity xs = [1, "a"]\n',
    "list_expected": "entity xs: Number[] = []\n",
    "list_widen": "entity xs: Decimal[] = [1, 2]\n",
    "list_widen_bad": 'entity xs: Number[] = [1.5]\n',
    "index_good": "entity xs = [1, 2]\ndisplay xs[0]\n",
    "index_not_list": "entity n = 1\ndisplay n[0]\n",
    "index_type": 'entity xs = [1]\ndisplay xs["a"]\n',
    "index_assign": "entity xs = [1]\nxs[0] = 2\n",
    "index_assign_type": 'entity xs = [1]\nxs[0] = "x"\n',
    "index_assign_compound": "entity xs = [1]\nxs[0] += 1\n",
    "index_assign_unknown": "xs[0] = 1\n",
    "index_assign_not_list": "entity n = 1\nn[0] = 2\n",
    # structures
    "field_good": "structure P {\n    x: Number\n}\ndisplay P(1).x\n",
    "field_not_struct": "entity n = 1\ndisplay n.x\n",
    "field_unknown": "structure P {\n    x: Number\n}\ndisplay P(1).y\n",
    "field_assign": "structure P {\n    x: Number\n}\nentity p = P(1)\np.x = 2\n",
    "field_assign_type": 'structure P {\n    x: Number\n}\nentity p = P(1)\np.x = "s"\n',
    "field_assign_unknown": "structure P {\n    x: Number\n}\nentity p = P(1)\np.y = 2\n",
    "field_assign_not_struct": "entity n = 1\nn.x = 2\n",
    # control flow
    "when_good": "entity n = 1\nwhen n > 0 {\n    display n\n} else {\n    display 0\n}\n",
    "when_not_boolean": "when 1 {\n    display 1\n}\n",
    "loop_good": "loop 3 {\n    display 1\n}\n",
    "loop_count_type": "loop 1.5 {\n    display 1\n}\n",
    "each_good": "entity xs = [1]\nloop each xs as x {\n    display x\n}\n",
    "each_not_list": "loop each 1 as x {\n    display x\n}\n",
    "break_outside": "break\n",
    "continue_outside": "continue\n",
    "break_inside": "loop 3 {\n    break\n}\n",
    "return_outside": "return 1\n",
    "unsafe": "unsafe {\n    display 1\n}\n",
    # declarations must stay at the top level
    "nested_task": "when true {\n    task f() {\n    }\n}\n",
    "nested_structure": "when true {\n    structure Q {\n        x: Number\n    }\n}\n",
    "nested_include": "when true {\n    include math\n}\n",
    # tasks and returns
    "missing_return": "task f() -> Number {\n    display 1\n}\n",
    "return_void_value": "task f() {\n    return 1\n}\n",
    "return_no_value": "task f() -> Number {\n    return\n}\n",
    "return_wrong": 'task f() -> Number {\n    return "x"\n}\n',
    "return_widen": "task f() -> Decimal {\n    return 1\n}\n",
    "when_all_paths": "task f(n: Number) -> Number {\n    when n > 0 {\n        return 1\n    } else {\n        return 2\n    }\n}\n",
    "when_falls_through": "task f(n: Number) -> Number {\n    when n > 0 {\n        return 1\n    }\n}\n",
    "loop_terminates": "task f() -> Number {\n    loop {\n        return 1\n    }\n}\n",
    "loop_with_break": "task f() -> Number {\n    loop {\n        break\n    }\n}\n",
    "duplicate_param": "task f(a: Number, a: Number) {\n    display a\n}\n",
    # calls
    "call_good": "task f(a: Number) -> Number {\n    return a\n}\ndisplay f(1)\n",
    "call_count": "task f(a: Number) {\n}\nf()\n",
    "call_type": 'task f(a: Number) {\n}\nf("x")\n',
    "call_unknown": "f()\n",
    "call_void_arg": "task z() {\n}\ntask f(a: Number) {\n}\nf(z())\n",
    "call_void_display": "task z() {\n}\ndisplay z()\n",
    "builtin_good": "include math\ndisplay math.floor(1.5)\n",
    "builtin_not_included": "display math.floor(1.5)\n",
    "builtin_unknown": "include math\ndisplay math.nope(1)\n",
    "builtin_unknown_module": "display nope.x()\n",
    "builtin_core_always": "display core.to_text(1)\n",
    "struct_call": "structure P {\n    x: Number,\n    name: Text\n}\nentity p = P(1, \"a\")\n",
    "struct_call_count": "structure P {\n    x: Number\n}\nentity p = P()\n",
    "struct_call_type": "structure P {\n    x: Number\n}\nentity p = P(\"s\")\n",
    # annotations that the dump must carry
    "nested_lists_structure": "structure P {\n    x: Number\n}\nstructure Q {\n    ps: P[]\n}\nentity q = Q([P(1)])\nloop each q.ps as p {\n    q.ps[0] = p\n}\n",
}


def expected_source(path: str) -> str:
    # The port splits include paths on '/', so both sides use that spelling;
    # Python reads the same string (this harness handed Windows backslashes to
    # the port, which silently skipped every file include).
    path = os.path.abspath(path).replace("\\", "/")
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
    result = analyzer.analyze()

    rows = [f"=== {path}"]
    for info in result.structures.values():
        fields = ",".join(f"{name}:{ty}" for name, ty in info.fields)
        rows.append(f"STRUCT|{info.name}|{fields}")
    for info in result.tasks:
        params = ",".join(
            f"{name}:{ty}" for name, ty in zip(info.param_names, info.param_types)
        )
        rows.append(f"TASK|{info.function_index}|{info.name}|{params}|{info.return_type}")
    for module in result.modules:
        rows.append(f"MODULE|{module}")
    rows.append(f"SCRIPT|{result.script_max_locals}")
    for info in result.tasks:
        rows.append(f"TASKMAX|{info.function_index}|{info.max_locals}")
    for index, name in enumerate(result.builtins):
        rows.append(f"BUILTIN|{index}|{name}")

    order: list = []
    queue: list = [expanded]
    position = 0
    while position < len(queue):
        node = queue[position]
        position += 1
        order.append(node)
        queue.extend(children_of(node))

    for index, node in enumerate(order):
        ty = getattr(node, "ty", None)
        params = getattr(node, "param_types", None)
        rows.append(
            "AN|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}|{}".format(
                index,
                "" if ty is None else str(ty),
                getattr(node, "slot", -1),
                getattr(node, "callee_kind", ""),
                getattr(node, "function_index", -1),
                getattr(node, "builtin_index", -1),
                getattr(node, "struct_index", -1),
                getattr(node, "field_index", -1),
                getattr(node, "counter_slot", -1),
                getattr(node, "list_slot", -1),
                getattr(node, "index_slot", -1),
                getattr(node, "item_slot", -1),
                "" if params is None else ";".join(str(t) for t in params),
            )
        )
    for diagnostic in bag.errors:
        rows.append(f"SERR|{diagnostic.code}|{diagnostic.line}|{diagnostic.column}")
    return "\n".join(rows)


def run_port(paths: list[str]) -> str:
    environment = dict(os.environ)
    environment["MUTYX_ANALYZE_FILES"] = "\n".join(
        os.path.abspath(path).replace("\\", "/") for path in paths
    )
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/analyzedump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=900,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX analysis failed to run:\n"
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
        if len(problems) == 8:
            break
    self.fail(
        "the MutyX pass 2 and the Python analyser disagree\n" + "\n".join(problems)
    )


class RepositoryAnalysisTests(unittest.TestCase):
    def test_every_mutyx_source_analyses_identically(self):
        paths = repository_sources()
        self.assertGreater(len(paths), 40)
        compare(self, paths)


class CaseAnalysisTests(unittest.TestCase):
    def test_statement_expression_and_call_cases_match(self):
        with tempfile.TemporaryDirectory() as directory:
            paths: list[str] = []
            for name, source in CASES.items():
                path = os.path.join(directory, name + ".mtyx")
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    handle.write(source)
                paths.append(path)
            compare(self, paths)


class CoverageTests(unittest.TestCase):
    def test_every_pass_two_diagnostic_is_exercised(self):
        codes: set[str] = set()
        for name, source in CASES.items():
            bag = DiagnosticBag(file=name, source=source)
            tokens = Lexer(source, file=name, diagnostics=bag).tokenize()
            program = Parser(tokens, file=name, diagnostics=bag).parse()
            semantic_bag = DiagnosticBag(file=name, source=source)
            SemanticAnalyzer(program, file=name, diagnostics=semantic_bag).analyze()
            codes.update(diagnostic.code for diagnostic in semantic_bag.errors)
        expected = {
            "MTX2002", "MTX2003", "MTX2004", "MTX2005", "MTX2006",
            "MTX2007", "MTX2008", "MTX2009", "MTX2010", "MTX2013",
            "MTX2014", "MTX2015", "MTX2016",
        }
        self.assertEqual(sorted(expected - codes), [], "codes never compared")


if __name__ == "__main__":
    unittest.main()
