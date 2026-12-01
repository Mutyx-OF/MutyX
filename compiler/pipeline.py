"""End-to-end MutyX compilation pipeline.

    source -> lexer -> parser -> semantic analysis -> IR -> bytecode

Used by the CLI, the tests and any embedding tool.  Diagnostics are always
collected into a :class:`DiagnosticBag`; the pipeline never prints.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from .bytecode import BytecodeFormatError, BytecodeProgram
from .codegen import BytecodeGenerator, CodegenError
from .diagnostics import (
    MTX_IO_ERROR,
    MTX_SOURCE_TOO_COMPLEX,
    DiagnosticBag,
    Phase,
)
from .includes import expand_file_includes
from .lexer import Lexer
from .parser import Parser
from .semantic import AnalysisResult, analyze

SOURCE_EXTENSION = ".mtyx"
BYTECODE_EXTENSION = ".mtyxc"
MAX_SOURCE_BYTES = 8 * 1024 * 1024


@dataclass
class CompilationResult:
    diagnostics: DiagnosticBag
    program: BytecodeProgram | None = None
    analysis: AnalysisResult | None = None
    source: str = ""
    file: str = "<source>"

    @property
    def ok(self) -> bool:
        return self.program is not None and not self.diagnostics.has_errors()


def compile_source(
    source: str,
    file: str = "<source>",
    emit_bytecode: bool = True,
    compiled_at: str | None = None,
    base_dir: str | None = None,
) -> CompilationResult:
    diagnostics = DiagnosticBag(file=file, source=source)
    try:
        tokens = Lexer(source, file=file, diagnostics=diagnostics).tokenize()
        program_ast = Parser(tokens, file=file, diagnostics=diagnostics).parse()
        program_ast = expand_file_includes(
            program_ast,
            file=file,
            base_dir=base_dir or os.getcwd(),
            diagnostics=diagnostics,
        )
        analysis = analyze(program_ast, file=file, diagnostics=diagnostics)
    except RecursionError:
        return _source_too_complex(diagnostics, source, file)

    result = CompilationResult(
        diagnostics=diagnostics, analysis=analysis, source=source, file=file
    )
    if not emit_bytecode or diagnostics.has_errors():
        return result

    try:
        bytecode = BytecodeGenerator(
            analysis, file=file, compiled_at=compiled_at
        ).generate()
        bytecode.validate()
    except CodegenError as exc:
        diagnostics.error(
            exc.code,
            exc.message,
            line=exc.line,
            column=exc.column,
            suggestion=exc.suggestion,
        )
        return result
    except BytecodeFormatError as exc:
        diagnostics.error(
            exc.code, exc.message, suggestion=exc.suggestion, phase=Phase.COMPILER
        )
        return result
    except RecursionError:
        return _source_too_complex(diagnostics, source, file, analysis)

    result.program = bytecode
    return result


def _source_too_complex(
    diagnostics: DiagnosticBag,
    source: str,
    file: str,
    analysis: AnalysisResult | None = None,
) -> CompilationResult:
    """Report a pathological source as MTX1015 instead of crashing.

    The parser and the analyser are recursive, so a source with thousands of
    nested parentheses — or one expression with thousands of operators — can
    exhaust the interpreter's stack.  That is a property of the input, not an
    internal invariant violation, so it is reported with the normal diagnostic
    block rather than escaping as a Python traceback.
    """

    diagnostics.error(
        MTX_SOURCE_TOO_COMPLEX,
        "This source is nested too deeply for the compiler to analyse.",
        suggestion=(
            "Split the expression into smaller steps: store part of it in an "
            "entity, or move half of it into its own task."
        ),
        phase=Phase.COMPILER,
    )
    return CompilationResult(
        diagnostics=diagnostics, analysis=analysis, source=source, file=file
    )


def read_source(path: str) -> str:
    if os.path.getsize(path) > MAX_SOURCE_BYTES:
        raise OSError(
            f"source file is larger than the {MAX_SOURCE_BYTES} byte limit"
        )
    with open(path, "r", encoding="utf-8-sig") as handle:
        return handle.read()


def compile_file(
    path: str, emit_bytecode: bool = True, compiled_at: str | None = None
) -> CompilationResult:
    file_name = os.path.basename(path)
    try:
        source = read_source(path)
    except OSError as exc:
        diagnostics = DiagnosticBag(file=file_name)
        diagnostics.error(
            MTX_IO_ERROR,
            f"Cannot read source file '{path}': {getattr(exc, 'strerror', None) or exc}",
            suggestion="Check that the file exists and is readable.",
        )
        return CompilationResult(diagnostics=diagnostics, file=file_name)
    return compile_source(
        source,
        file=file_name,
        emit_bytecode=emit_bytecode,
        compiled_at=compiled_at,
        base_dir=os.path.dirname(os.path.abspath(path)),
    )


def output_path_for(source_path: str) -> str:
    base, _ = os.path.splitext(source_path)
    return base + BYTECODE_EXTENSION


def write_bytecode(program: BytecodeProgram, path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(directory):
        raise OSError(f"output directory does not exist: {directory}")
    program.write(path)
