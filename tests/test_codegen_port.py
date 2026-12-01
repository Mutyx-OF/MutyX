"""Differential test: the MutyX code generator against ``compiler/codegen.py``.

``bootstrap/codegen.mtyx`` lowers the annotated AST (pass 2) to IR, and it is
held to the Python generator on every ``.mtyx`` source in the repository:

* the **function table** â€” name, kind, parameter types, return type, code
  offset and length, max locals, max stack (the last one recomputed by the
  port's own IR analysis);
* the **generated code itself**, compared as hex, for every function;
* the **debug line table**;
* the **constant pool** â€” order, tags and deduplication.  Decimal entries are
  compared by tag and position only: their payload is a host float, and MutyX
  cannot reproduce one (the same gap that blocks `bytecode.py`);
* the **metadata** â€” modules, builtins, structures and the function list.

The port raises no diagnostics that the corpus exercises (an unannotated call
or a missing loop slot is an internal invariant), so codegen error paths are
not compared; the analysis errors that normally precede them are covered by
`tests/test_semantic_pass2_port.py`.
"""

from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
import unittest

from compiler.codegen import BytecodeGenerator, CodegenError
from compiler.diagnostics import DiagnosticBag
from compiler.includes import expand_file_includes
from compiler.lexer import Lexer
from compiler.parser import Parser
from compiler.semantic import SemanticAnalyzer
from tests.support import ROOT
from tests.test_lexer_port import repository_sources

COMPILED_AT = "1970-01-01T00:00:00+00:00"


def tag_key(value) -> tuple[str, str]:
    if isinstance(value, bool):
        return "bool", "true" if value else "false"
    if isinstance(value, int):
        return "number", str(value)
    if isinstance(value, float):
        # The pool key is the bit pattern, which is what MutyX's
        # math.float_bits produces, so the payload is compared exactly.
        return "decimal", str(struct.unpack("<q", struct.pack("<d", value))[0])
    return "text", value


def expected_source(path: str) -> str | None:
    path = os.path.abspath(path)
    with open(path, "r", encoding="utf-8-sig") as handle:
        source = handle.read()

    bag = DiagnosticBag(file=path, source=source)
    tokens = Lexer(source, file=path, diagnostics=bag).tokenize()
    program = Parser(tokens, file=path, diagnostics=bag).parse()
    expanded = expand_file_includes(
        program, file=path, base_dir=os.path.dirname(path), diagnostics=bag
    )
    result = SemanticAnalyzer(expanded, file=path, diagnostics=bag).analyze()
    if bag.errors:
        return None

    generator = BytecodeGenerator(result, file=path, compiled_at=COMPILED_AT)
    try:
        image = generator.generate()
    except CodegenError:
        return None

    rows = [f"=== {path}"]
    for index, function in enumerate(image.functions):
        params = ",".join(function.param_types)
        rows.append(
            "F|{}|{}|{}|{}|{}|{}|{}|{}|{}".format(
                index,
                function.name,
                function.kind,
                params,
                function.return_type,
                function.code_offset,
                function.code_length,
                function.max_locals,
                function.max_stack,
            )
        )
        start = function.code_offset
        end = start + function.code_length
        rows.append(f"C|{index}|{image.code[start:end].hex()}")
        pairs = ",".join(
            f"{offset}:{line}" for offset, line in image.debug_lines
            if start <= offset < end
        )
        rows.append(f"D|{index}|{pairs}")

    for index, value in enumerate(image.constants):
        tag, key = tag_key(value)
        rows.append(f"P|{index}|{tag}|{key}")

    metadata = image.metadata
    structures = ";".join(
        "{}={}".format(
            entry["name"], ",".join(f"{name}:{ty}" for name, ty in entry["fields"])
        )
        for entry in metadata["structs"]
    )
    functions = ";".join(
        "{}:{}".format("", "") if False else
        "{}({})->{}".format(entry["name"], ",".join(entry["params"]), entry["returns"])
        for entry in metadata["functions"]
    )
    rows.append(
        "M|language={}|compiler={}|format={}|modules={}|builtins={}|structs={}|functions={}".format(
            metadata["language"],
            metadata["compiler"],
            metadata["format"],
            ",".join(metadata["modules"]),
            ",".join(metadata["builtins"]),
            structures,
            functions,
        )
    )
    return "\n".join(rows)


def run_port(paths: list[str]) -> str:
    environment = dict(os.environ)
    environment["MUTYX_CODEGEN_FILES"] = "\n".join(os.path.abspath(p) for p in paths)
    # Captured as bytes on purpose: `text=True` would apply universal newlines
    # and turn a text constant containing "\r" into a line break, which is a
    # difference in the harness rather than in the generated program.
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/codedump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        timeout=900,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX code generator failed to run:\n"
            + (result.stdout + result.stderr).decode("utf-8", "replace")[-4000:]
        )
    return result.stdout.decode("utf-8").rstrip("\r\n")


class RepositoryCodegenTests(unittest.TestCase):
    def test_every_source_generates_identical_code(self):
        expected_rows: list[str] = []
        files: list[str] = []
        used = 0
        functions = 0
        for path in repository_sources():
            expected = expected_source(path)
            if expected is None:
                continue
            used += 1
            functions += expected.count("\nF|") + 1
            expected_rows.append(expected)
            files.append(path)
        self.assertGreaterEqual(used, 50)
        self.assertGreater(functions, 150)

        # A fresh managed process per small batch keeps the runtime bounded:
        # codedump intentionally exercises the compiler repeatedly, and its
        # managed heap grows with each source processed in one invocation.
        batch_size = 8
        for start in range(0, len(files), batch_size):
            expected_text = "\n".join(expected_rows[start:start + batch_size])
            # Windows text stdout expands each output newline to CRLF.
            # Translate only line-feed bytes; Text constants may contain CR.
            if os.linesep == "\r\n":
                expected_text = expected_text.replace("\n", "\r\n")
            actual = run_port(files[start:start + batch_size])
            if actual == expected_text:
                continue
            expected_lines = expected_text.split("\n")
            actual_lines = actual.split("\n")
            problems: list[str] = []
            for index in range(max(len(expected_lines), len(actual_lines))):
                want = expected_lines[index] if index < len(expected_lines) else "<missing>"
                got = actual_lines[index] if index < len(actual_lines) else "<missing>"
                if want != got:
                    if want.startswith("C|") and got.startswith("C|"):
                        want, got = want[:160], got[:160]
                    problems.append(
                        f"batch source {start + 1}, line {index + 1}:\n"
                        f"  python: {want[:300]}\n  mutyx : {got[:300]}"
                    )
                if len(problems) == 8:
                    break
            self.fail(
                "the MutyX code generator and compiler/codegen.py disagree\n"
                + "\n".join(problems)
            )


if __name__ == "__main__":
    unittest.main()

