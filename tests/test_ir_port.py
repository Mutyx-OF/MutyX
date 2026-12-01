"""Differential test: the MutyX IR layer against ``compiler/ir.py``.

``bootstrap/ir.mtyx`` ports the two pieces of real logic in the IR module:

* ``compute_max_stack`` — exact operand-stack high-water mark by depth
  propagation over the control-flow graph, including underflow, inconsistent
  depth, unresolved-label and jump-past-the-end errors;
* ``assemble`` — encoding at a code base, label→offset resolution, operand
  format sizes and debug lines.

The input is the IR that the Python code generator actually produces for every
``.mtyx`` source in the repository, written as text and re-analysed by the
MutyX port; the output is compared line for line — max stack, hex bytes and
debug pairs, or the error text.  Bytes are compared as hex because managed
MutyX has no byte-string type.

Not covered here (they belong to `codegen.py` and `bytecode.py`): lowering the
AST to IR, constant pools, function tables, metadata and CRC.  Labels are
input data, so ``mark``'s "marked twice" error is not reachable from the
protocol and is not compared.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

from compiler.bytecode import BytecodeFormatError  # noqa: F401  (path check)
from compiler.codegen import BytecodeGenerator, CodegenError
from compiler.diagnostics import DiagnosticBag
from compiler.includes import expand_file_includes
from compiler.ir import IRBuildError, IRFunction, Instruction, Label
from compiler.lexer import Lexer
from compiler.parser import Parser
from compiler.semantic import SemanticAnalyzer
from runtime.instructions import Op
from tests.support import ROOT
from tests.test_lexer_port import repository_sources

PROTOCOL_FIELDS = ("op", "o1", "o2", "has1", "has2", "pops", "pushes", "line")


def functions_for(path: str) -> list[IRFunction] | None:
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
    generator = BytecodeGenerator(result, file=path, compiled_at="1970-01-01T00:00:00+00:00")
    try:
        script = generator._build_script()
        tasks = [generator._build_task(info) for info in result.tasks]
    except (CodegenError, IRBuildError):
        return None
    return [script] + tasks


def encode_instruction(instruction: Instruction) -> str:
    operands = list(instruction.operands)
    o1 = o2 = 0
    has1 = has2 = False
    if operands:
        has1 = True
        o1 = -(operands[0].id + 1) if isinstance(operands[0], Label) else operands[0]
    if len(operands) > 1:
        has2 = True
        o2 = -(operands[1].id + 1) if isinstance(operands[1], Label) else operands[1]
    return ";".join(
        [
            instruction.op.name,
            str(o1),
            str(o2),
            "true" if has1 else "false",
            "true" if has2 else "false",
            str(instruction.pops),
            str(instruction.pushes),
            str(instruction.line),
        ]
    )


def protocol_and_expected(functions: list[IRFunction]) -> tuple[list[str], list[str]]:
    protocol: list[str] = []
    expected: list[str] = []
    code_base = 0
    for function in functions:
        labels = ",".join(
            f"{label.id}:{index}" for label, index in function.labels.items()
        )
        instructions = ",".join(encode_instruction(i) for i in function.instructions)
        protocol.append(
            "FUNC|{}|{}|{}|{}|{}|{}".format(
                function.name,
                function.kind,
                function.max_locals,
                code_base,
                labels,
                instructions,
            )
        )
        try:
            max_stack = function.compute_max_stack()
            blob, debug = function.assemble(code_base)
        except IRBuildError as error:
            expected.append(f"E|{function.name}|{error}")
            continue
        expected.append(
            "R|{}|{}|{}|{}".format(
                function.name,
                max_stack,
                blob.hex(),
                ",".join(f"{offset}:{line}" for offset, line in debug),
            )
        )
        code_base += len(blob)
    return protocol, expected


def crafted_functions() -> list[IRFunction]:
    """Malformed IR that only the analysis can reject."""

    underflow = IRFunction(name="underflow", kind="task")
    underflow.emit(Op.ADD)

    unresolved = IRFunction(name="unresolved", kind="task")
    unresolved.emit(Op.JUMP, unresolved.new_label())

    mismatch = IRFunction(name="mismatch", kind="task")
    mismatch.emit(Op.CONST)  # CONST takes one operand

    beyond = IRFunction(name="beyond", kind="task")
    far = beyond.new_label()
    beyond.emit(Op.CONST, 0)
    beyond.emit(Op.JUMP, far)
    beyond.labels[far] = 5  # past the two instructions

    inconsistent = IRFunction(name="inconsistent", kind="task")
    target = inconsistent.new_label()
    inconsistent.emit(Op.CONST, 0)  # depth 1
    inconsistent.emit(Op.JUMP_IF_FALSE, target)  # depth 0 on both edges
    inconsistent.emit(Op.CONST, 1)  # depth 1 into the target
    inconsistent.mark(target)
    inconsistent.emit(Op.RET)

    valid = IRFunction(name="valid", kind="task")
    loop = valid.new_label()
    done = valid.new_label()
    valid.mark(loop)
    valid.emit(Op.CONST, 0, line=2)
    valid.emit(Op.JUMP_IF_FALSE, done, line=2)
    valid.emit(Op.CONST, 1, line=3)
    valid.emit(Op.DISPLAY, 1, line=3)
    valid.emit(Op.JUMP, loop, line=3)
    valid.mark(done)
    valid.emit(Op.RET, line=4)

    return [underflow, unresolved, mismatch, beyond, inconsistent, valid]


def run_port(files: list[str]) -> str:
    environment = dict(os.environ)
    environment["MUTYX_IR_FILES"] = "\n".join(files)
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/irdump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX IR pass failed to run:\n"
            + (result.stdout + result.stderr)[-3000:]
        )
    return result.stdout.rstrip("\n")


def compare(self: unittest.TestCase, files: list[str], expected: list[str]) -> None:
    actual = run_port(files)
    text = "\n".join(expected)
    if actual == text:
        return
    expected_lines = text.split("\n")
    actual_lines = actual.split("\n")
    problems: list[str] = []
    for index in range(max(len(expected_lines), len(actual_lines))):
        want = expected_lines[index] if index < len(expected_lines) else "<missing>"
        got = actual_lines[index] if index < len(actual_lines) else "<missing>"
        if want != got:
            problems.append(
                f"line {index + 1}:\n  python: {want[:300]}\n  mutyx : {got[:300]}"
            )
        if len(problems) == 8:
            break
    self.fail("the MutyX IR layer and compiler/ir.py disagree\n" + "\n".join(problems))


class RepositoryIRTests(unittest.TestCase):
    def test_every_source_has_identical_ir_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            protocol: list[str] = []
            expected: list[str] = []
            files: list[str] = []
            used = 0
            functions = 0
            for path in repository_sources():
                ir_functions = functions_for(path)
                if ir_functions is None:
                    continue
                rows, wants = protocol_and_expected(ir_functions)
                used += 1
                functions += len(ir_functions)
                protocol.append(f"=== {os.path.abspath(path)}")
                protocol.extend(rows)
                expected.extend(wants)
                target = os.path.join(directory, f"ir{used}.txt")
                with open(target, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write("\n".join([f"=== {os.path.abspath(path)}"] + rows) + "\n")
                files.append(target)
            self.assertGreaterEqual(used, 45)
            self.assertGreater(functions, 150)
            compare(self, files, expected)


class CraftedIRTests(unittest.TestCase):
    def test_error_cases_and_a_hand_built_loop(self):
        with tempfile.TemporaryDirectory() as directory:
            rows, expected = protocol_and_expected(crafted_functions())
            path = os.path.join(directory, "crafted.txt")
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("\n".join(["=== crafted"] + rows) + "\n")
            compare(self, [path], expected)
            self.assertTrue(any(row.startswith("E|underflow|") for row in expected))
            self.assertTrue(any(row.startswith("R|valid|") for row in expected))


if __name__ == "__main__":
    unittest.main()
