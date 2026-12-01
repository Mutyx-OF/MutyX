"""Differential test: the MutyX include expander against the Python one.

``bootstrap/includes.mtyx`` is a port of ``compiler/includes.py``.  Both take a
parsed program plus a file and a base directory, splice in the files named by
``include "..."``, and return the flattened program: declarations only,
include-once, cycle and depth errors, duplicate-declaration reports.

The tree is compared through the same breadth-first arena dump used by the
parser test, plus the three diagnostic streams (lexical, syntax, include) on
code, line and column.

Both sides are given absolute, already-normalised paths.  That is not a
convenience: MutyX's stdlib has no ``abspath`` or ``cwd``, so the port keys the
include-once set on the joined path and normalises ``.``/``..`` itself.  For
relative paths Python's absolute key and the port's relative key can differ,
which would expand one file twice; the port header documents that.  With
absolute paths, which is how ``mutyx.py`` invokes the compiler, the two agree
exactly — and that is what this test pins.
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
from tests.support import ROOT
from tests.test_lexer_port import repository_sources
from tests.test_parser_port import render

DRIVER = os.path.join(ROOT, "bootstrap", "includesdump.mtyx")


def normalized(path: str) -> str:
    """The one spelling both sides get: absolute, with '/' separators.

    MutyX has no abspath and its include paths split on '/', so on Windows an
    ``os.path.abspath`` string would hand the port backslashes it cannot
    resolve.  Python accepts the same spelling, so both use it.
    """
    return os.path.abspath(path).replace("\\", "/")


def expected_source(path: str) -> str:
    path = normalized(path)
    with open(path, "r", encoding="utf-8-sig") as handle:
        source = handle.read()

    lex_diagnostics = DiagnosticBag(file=path, source=source)
    tokens = Lexer(source, file=path, diagnostics=lex_diagnostics).tokenize()
    parse_diagnostics = DiagnosticBag(file=path, source=source)
    program = Parser(tokens, file=path, diagnostics=parse_diagnostics).parse()

    include_diagnostics = DiagnosticBag(file=path, source=source)
    expanded = expand_file_includes(
        program,
        file=path,
        base_dir=os.path.dirname(path),
        diagnostics=include_diagnostics,
    )

    rows = [f"=== {path}"] + render(expanded)
    for diagnostic in lex_diagnostics.errors:
        rows.append(f"ERR|{diagnostic.code}|{diagnostic.line}|{diagnostic.column}")
    for diagnostic in parse_diagnostics.errors:
        rows.append(f"PERR|{diagnostic.code}|{diagnostic.line}|{diagnostic.column}")
    for diagnostic in include_diagnostics.errors:
        rows.append(f"IERR|{diagnostic.code}|{diagnostic.line}|{diagnostic.column}")
    return "\n".join(rows)


def run_port(paths: list[str]) -> str:
    environment = dict(os.environ)
    environment["MUTYX_INC_FILES"] = "\n".join(normalized(path) for path in paths)
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/includesdump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX include expander failed to run:\n"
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
        f"the MutyX expander and the Python expander disagree on {len(problems)}+ rows\n"
        + "\n".join(problems)
    )


class RepositoryIncludeTests(unittest.TestCase):
    def test_every_mutyx_source_expands_identically(self):
        paths = repository_sources()
        self.assertGreater(len(paths), 30)
        compare(self, paths)


class IncludeGraphTests(unittest.TestCase):
    """Library graphs that the repository's own sources do not contain."""

    FILES = {
        # a diamond: base is reached through alpha and beta and must expand once
        "base.mtyx": "include math\ntask shared(a: Number) -> Number {\n    return a\n}\n",
        "alpha.mtyx": 'include "base.mtyx"\ntask alpha_task() {\n    display 1\n}\n',
        "beta.mtyx": 'include "base.mtyx"\ntask beta_task() {\n    display 2\n}\n',
        "main.mtyx": 'include "alpha.mtyx"\ninclude "beta.mtyx"\n'
        'include "base.mtyx"\ninclude math\ndisplay 3\n',
        # an included file's own script must not run; only declarations come in
        "script.mtyx": 'display "runs only when compiled directly"\n'
        "structure Point {\n    x: Number\n}\n"
        "task helper() -> Number {\n    return 1\n}\n",
        "uses_script.mtyx": 'include "script.mtyx"\ndisplay Point(1, 2).x\n',
        # cycles
        "cycle_a.mtyx": 'include "cycle_b.mtyx"\ntask cycle_a() {\n}\n',
        "cycle_b.mtyx": 'include "cycle_a.mtyx"\ntask cycle_b() {\n}\n',
        "self_include.mtyx": 'include "self_include.mtyx"\ntask self_task() {\n}\n',
        # missing file
        "missing.mtyx": 'include "nowhere.mtyx"\ndisplay 1\n',
        # duplicate declarations across two files
        "dup_a.mtyx": "task same_name() {\n}\n",
        "dup_b.mtyx": "task same_name() {\n}\n",
        "dup_main.mtyx": 'include "dup_a.mtyx"\ninclude "dup_b.mtyx"\n',
        # a path written with "." and ".." segments
        "nested/inner.mtyx": "task inner_task() {\n}\n",
        "nested/uses_inner.mtyx": 'include "./inner.mtyx"\ninclude "../nested/inner.mtyx"\n',
    }

    def build(self, directory: str, extra: dict[str, str]) -> list[str]:
        for name, source in {**self.FILES, **extra}.items():
            path = os.path.join(directory, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(source)
        names = list(self.FILES) + list(extra)
        return [os.path.join(directory, name) for name in names]

    def test_include_graphs_match(self):
        with tempfile.TemporaryDirectory() as directory:
            compare(self, self.build(directory, {}))

    def test_depth_limit_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            extra = {}
            for level in range(20):
                nxt = f'include "chain_{level + 1}.mtyx"\n' if level < 19 else "display 1\n"
                extra[f"chain_{level}.mtyx"] = nxt
            paths = self.build(directory, extra)
            compare(self, [path for path in paths if "chain_" in path])


if __name__ == "__main__":
    unittest.main()
