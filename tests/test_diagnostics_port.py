"""Differential test: ``bootstrap/diagnostics.mtyx`` against the Python one.

``compiler/diagnostics.py`` owns the block a user sees when compilation fails:
the header line (phase and severity), the code/file/line/column block, the
problem, an optional note and suggestion, the quoted source line with its
caret, and the ANSI colors the CLI turns on for a terminal.  The port in
``bootstrap/diagnostics.mtyx`` also carries the bag (clamping, the error
filter, first-error lookup) and the row format the stage ports write.

``bootstrap/diagdump.mtyx`` builds one bag from a JSON case list - so messages,
notes and suggestions are not duplicated in two languages - and prints
``bag.render`` plain, ``bag.render`` colored, ``bag.render_errors`` and the
first-error/has-errors queries.  The test builds the same bag with Python and
requires every line to match, including the escape sequences.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

from compiler.diagnostics import Diagnostic, DiagnosticBag, Phase, Severity
from tests.support import ROOT

DRIVER = os.path.join(ROOT, "bootstrap", "diagdump.mtyx")

#: Line 1 and 2 are short, line 3 is longer than MAX_QUOTED_LINE, line 4 is
#: empty.  The cases below exercise each of those.
SOURCE = "entity a = 1\nentity b = 2\n" + "x" * 220 + "\n\n"

CASES = [
    {
        "kind": "error",
        "code": "MTX2004",
        "message": "Cannot assign Text to Number.",
        "line": 2,
        "column": 11,
        "suggestion": "Use a compatible Number expression.",
    },
    {
        "kind": "warning",
        "code": "MTX2010",
        "message": "This is only a warning.",
        "line": 1,
        "column": 1,
    },
    {
        # A diagnostic from an included file: no source-line quote.
        "kind": "custom",
        "code": "MTX1002",
        "message": "String is not terminated.",
        "line": 1,
        "column": 7,
        "file": "other.mtyx",
        "suggestion": "Close the string.",
    },
    {
        # file "" is Python's None: the bag's own file decides, so it quotes.
        "kind": "custom",
        "code": "MTX2002",
        "message": "Unknown identifier 'b'.",
        "line": 2,
        "column": 1,
        "file": "",
    },
    {
        # Past the end of the source: no quote.
        "kind": "error",
        "code": "MTX2002",
        "message": "Unknown identifier.",
        "line": 99,
        "column": 3,
    },
    {
        # Line and column below 1 are clamped by the bag.
        "kind": "error",
        "code": "MTX2001",
        "message": "Unknown type.",
        "line": 0,
        "column": 0,
    },
    {
        # The 220-character line is not echoed.
        "kind": "error",
        "code": "MTX1001",
        "message": "Invalid character.",
        "line": 3,
        "column": 5,
    },
    {
        # An empty source line is still quoted, with the caret under column 1.
        "kind": "custom",
        "code": "MTX2008",
        "message": "Missing return.",
        "line": 4,
        "column": 1,
        "file": "",
        "note": "A task that returns a value needs a return statement.",
    },
    {
        "kind": "error",
        "code": "MTX3003",
        "message": "Unsupported bytecode version.",
        "line": 2,
        "column": 3,
        "phase": "LOADER",
    },
    {
        "kind": "custom",
        "code": "MTX4003",
        "message": "Number overflow.",
        "line": 2,
        "column": 2,
        "file": "",
        "severity": "WARNING",
        "phase": "RUNTIME",
        "note": "The result was clamped.",
        "suggestion": "Use a smaller value.",
    },
]


def build_bag() -> DiagnosticBag:
    bag = DiagnosticBag(file="main.mtyx", source=SOURCE)
    for case in CASES:
        kind = case["kind"]
        phase = Phase(case.get("phase", "COMPILER"))
        if kind == "warning":
            bag.warning(
                case["code"],
                case["message"],
                line=case.get("line", 1),
                column=case.get("column", 1),
                suggestion=case.get("suggestion") or None,
                phase=phase,
            )
        elif kind == "custom":
            bag.diagnostics.append(
                Diagnostic(
                    code=case["code"],
                    message=case["message"],
                    line=case.get("line", 1),
                    column=case.get("column", 1),
                    file=case.get("file") or None,
                    suggestion=case.get("suggestion") or None,
                    severity=Severity(case.get("severity", "ERROR")),
                    phase=phase,
                    note=case.get("note") or None,
                )
            )
        else:
            bag.error(
                case["code"],
                case["message"],
                line=case.get("line", 1),
                column=case.get("column", 1),
                suggestion=case.get("suggestion") or None,
                phase=phase,
                note=case.get("note") or None,
            )
    return bag


def expected_rows() -> list[str]:
    bag = build_bag()
    rows: list[str] = []
    for prefix, rendered in (
        ("P", bag.render(color=False)),
        ("C", bag.render(color=True)),
        ("E", bag.render_errors(color=False)),
    ):
        rows.extend(f"{prefix}|{line}" for line in rendered.split("\n"))
    first = bag.first_error
    rows.append(f"F|{first.code if first else ''}")
    rows.append(f"H|{'true' if bag.has_errors() else 'false'}")
    return rows


def run_port() -> list[str]:
    handle, path = tempfile.mkstemp(suffix=".json", prefix="mutyx-diag-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump({"source": SOURCE, "cases": CASES}, stream)
        environment = dict(os.environ)
        environment["MUTYX_DIAG_CASES"] = path
        result = subprocess.run(
            [sys.executable, "mutyx.py", "run", "bootstrap/diagdump.mtyx"],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            timeout=600,
        )
    finally:
        os.unlink(path)
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX diagnostics port failed to run:\n"
            + (result.stdout + result.stderr).decode("utf-8", "replace")[-4000:]
        )
    return (
        result.stdout.decode("utf-8")
        .replace("\r\n", "\n")
        .rstrip("\n")
        .split("\n")
    )


class DiagnosticsPortTests(unittest.TestCase):
    def test_every_rendering_matches_python(self):
        expected = expected_rows()
        actual = run_port()
        if actual == expected:
            return

        problems: list[str] = []
        for index in range(max(len(expected), len(actual))):
            want = expected[index] if index < len(expected) else "<missing>"
            got = actual[index] if index < len(actual) else "<missing>"
            if want != got:
                problems.append(
                    f"line {index + 1}:\n  python: {want!r}\n  mutyx : {got!r}"
                )
            if len(problems) == 6:
                break
        self.fail(
            "the MutyX diagnostics port and compiler/diagnostics.py disagree\n"
            + "\n".join(problems)
        )


if __name__ == "__main__":
    unittest.main()
