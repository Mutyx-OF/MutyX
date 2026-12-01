"""Differential test: the MutyX pipeline against ``compiler/pipeline.py``.

``bootstrap/pipeline.mtyx`` ports the successful path of ``compile_source``:
source -> lexer -> parser -> includes -> semantic pass 1 -> pass 2 -> IR and
code generation -> ``BytecodeProgram.to_bytes``.

Every ``.mtyx`` source in the repository that Python compiles is compiled a
second time by the MutyX pipeline, and the emitted image must be identical byte
for byte.  That makes this test the end-to-end counterpart of the stage tests:
it fails if any ported stage disagrees, and it also covers the wiring between
them (function order, code offsets, debug offsets, the constant pool and the
metadata object), which the per-stage dumps never exercise together.

Two details are passed explicitly because MutyX cannot read them from the host:

* the path (forward slashes, which the includes port handles and Python
  accepts) is used both for reading and as the metadata ``source`` string;
* ``MUTYX_COMPILED_AT`` is the timestamp Python's ``BytecodeGenerator``
  would otherwise take from the clock.

``read_source`` is Python's, so both sides see the same text (UTF-8 with an
optional BOM stripped).  Sources Python cannot compile are skipped by the
byte comparison and covered instead by ``DiagnosticReportingTests``, which
requires the failure report (first code plus every rendered block, including
the quoted source line and included-file attribution) to match Python's
``DiagnosticBag.render`` line for line.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from compiler.pipeline import compile_source, read_source
from tests.support import ROOT
from tests.test_lexer_port import repository_sources

#: Bytes per ``B|`` row; the driver prints the same 64-byte rows.
CHUNK = 64
COMPILED_AT = "1970-01-01T00:00:00+00:00"
DRIVER = os.path.join(ROOT, "bootstrap", "compiledump.mtyx")


def source_paths() -> list[str]:
    # The includes port splits on '/', and Python accepts the same spelling,
    # so one string is handed to both implementations.
    return [os.path.abspath(path).replace("\\", "/") for path in repository_sources()]


def expected_rows(path: str) -> list[str] | None:
    """The rows ``bootstrap/compiledump.mtyx`` must print, or None if Python fails."""
    result = compile_source(
        read_source(path),
        file=path,
        base_dir=os.path.dirname(path),
        compiled_at=COMPILED_AT,
    )
    if not result.ok:
        return None
    data = result.program.to_bytes()
    rows = [f"=== {path}"]
    for offset in range(0, len(data), CHUNK):
        rows.append(f"B|{offset}|{data[offset:offset + CHUNK].hex()}")
    return rows


def expected_failure_rows(path: str) -> list[str]:
    """The rows a failing source must produce: code, then the rendered report."""
    result = compile_source(
        read_source(path),
        file=path,
        base_dir=os.path.dirname(path),
        compiled_at=COMPILED_AT,
    )
    if result.ok:
        raise AssertionError(f"expected {path} to fail compilation")
    rows = [f"=== {path}", f"ERR|{result.diagnostics.errors[0].code}"]
    rows.extend(
        f"D|{line}"
        for line in result.diagnostics.render(color=False).split("\n")
    )
    return rows


#: Sources written into a temporary directory by DiagnosticReportingTests.
#: They cover the lexical, syntax and include stages (including an included
#: file's own error, which is labelled with that file) and the semantic
#: reports whose suggestion text the port carries: a type mismatch
#: (mismatch_suggestion), unknown entity/task/type and a missing field (the
#: did-you-mean fallbacks), an argument count/type, a missing return, and the
#: module suggestions (available modules, a module's function list, and a
#: function that must be qualified).  The operator fixtures cover the branches
#: compiler/semantic.py words per operator: boolean (``and``), bitwise (``&``),
#: equality (``==``), ordering (``<``) and the two unary forms (``not``, ``~``),
#: each with its own problem line.  Two expressions in one file prove the
#: report is every diagnostic, not the first.
FAILING_SOURCES = {
    "unterminated.mtyx": 'entity a = "abc\n',
    "bad_syntax.mtyx": "entity = 1\n",
    "bad_char.mtyx": "entity a = @\n",
    "void_assign.mtyx": "entity a = 1\na = ping()\na = pong()\n\ntask ping() {\n}\n\ntask pong() {\n}\n",
    "duplicate_param.mtyx": "task f(a: Number, a: Number) {\n}\n",
    "include_cycle.mtyx": 'include "include_cycle.mtyx"\n',
    "include_bad.mtyx": 'include "included_syntax.mtyx"\n',
    "included_syntax.mtyx": "entity = 1\n",
    "mismatch.mtyx": 'entity count = 1\nentity label = "x"\ncount = label\n',
    "unknown_entity.mtyx": "display missing\n",
    "unknown_task.mtyx": "display nope()\n",
    "unknown_type.mtyx": "task f(x: Missing) -> Void {\n}\n",
    "no_field.mtyx": "structure Point {\n    x: Number\n}\n\nentity p = Point(1)\ndisplay p.y\n",
    "missing_return.mtyx": "task f() -> Number {\n    display 1\n}\n",
    "argument_count.mtyx": "task f(n: Number) {\n}\n\nf()\n",
    "argument_type.mtyx": 'task f(n: Number) {\n}\n\nf("x")\n',
    "unknown_module.mtyx": "display nope.call()\n",
    "module_function.mtyx": "include math\n\ndisplay math.nope()\n",
    "unqualified_builtin.mtyx": "include math\n\ndisplay sqrt(4)\n",
    "boolean_operator.mtyx": "entity a = 1 and true\n",
    "bitwise_operator.mtyx": "entity a = 1.5 & 2\n",
    "equality_operator.mtyx": 'entity a = 1 == "x"\n',
    "comparison_operator.mtyx": 'entity a = "x" < 1\n',
    "unary_not.mtyx": "entity a = not 1\n",
    "unary_bit_not.mtyx": "entity a = ~1.5\n",
}


def run_port(paths: list[str]) -> list[str]:
    environment = dict(os.environ)
    environment["MUTYX_COMPILE_FILES"] = "\n".join(paths)
    environment["MUTYX_COMPILED_AT"] = COMPILED_AT
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/compiledump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        timeout=3600,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX pipeline failed to run:\n"
            + (result.stdout + result.stderr).decode("utf-8", "replace")[-4000:]
        )
    # Windows text-mode stdout turns every "\n" into "\r\n"; the compare is
    # about the image bytes, not the host's line terminator.
    return (
        result.stdout.decode("utf-8")
        .replace("\r\n", "\n")
        .rstrip("\n")
        .split("\n")
    )


class PipelineTests(unittest.TestCase):
    def test_every_source_compiles_to_identical_bytes(self):
        expected: list[str] = []
        files: list[str] = []
        for path in source_paths():
            rows = expected_rows(path)
            if rows is None:
                continue
            expected.extend(rows)
            files.append(path)

        self.assertGreaterEqual(len(files), 50, "expected the compiler corpus")
        # Keep the corpus honest: a file with includes, one with Decimal
        # constants and builtins, and one that declares a structure must all
        # be in the compared set.
        names = {os.path.basename(path) for path in files}
        self.assertLessEqual(
            {"bytedump.mtyx", "calculator.mtyx", "types.mtyx"}, names
        )

        actual = run_port(files)
        if actual == expected:
            return

        problems: list[str] = []
        for index in range(max(len(expected), len(actual))):
            want = expected[index] if index < len(expected) else "<missing>"
            got = actual[index] if index < len(actual) else "<missing>"
            if want != got:
                if want.startswith("B|") and got.startswith("B|"):
                    want, got = want[:160], got[:160]
                problems.append(
                    f"line {index + 1}:\n  python: {want[:300]}\n  mutyx : {got[:300]}"
                )
            if len(problems) == 8:
                break
        self.fail(
            "the MutyX pipeline and compiler/pipeline.py disagree\n"
            + "\n".join(problems)
        )


class DiagnosticReportingTests(unittest.TestCase):
    def test_failures_render_every_diagnostic(self):
        directory = tempfile.mkdtemp(prefix="mutyx-pipeline-")
        self.addCleanup(shutil.rmtree, directory, True)
        paths: list[str] = []
        for name, source in FAILING_SOURCES.items():
            path = os.path.join(directory, name).replace("\\", "/")
            with open(path, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(source)
            paths.append(path)

        expected: list[str] = []
        for path in paths:
            expected.extend(expected_failure_rows(path))

        actual = run_port(paths)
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
            if len(problems) == 8:
                break
        self.fail(
            "the MutyX failure report and compiler/pipeline.py disagree\n"
            + "\n".join(problems)
        )


if __name__ == "__main__":
    unittest.main()
