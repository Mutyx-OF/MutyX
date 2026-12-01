"""MutyX diagnostics.

Every diagnostic carries a stable MutyX error code (``MTXnnnn``), a source
location and an optional suggestion.  The renderer produces the block format
required by the language specification:

    MUTYX COMPILER ERROR

    Code: MTX2004
    File: hello.mtyx
    Line: 8
    Column: 14

    Problem:
    Cannot assign Text to Number.

    Suggestion:
    Use a compatible Number expression.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable

# --------------------------------------------------------------------------
# Error code registry
# --------------------------------------------------------------------------

# Lexical (1xxx)
MTX_INVALID_CHARACTER = "MTX1001"
MTX_UNTERMINATED_STRING = "MTX1002"
MTX_INVALID_ESCAPE = "MTX1003"
MTX_MALFORMED_NUMBER = "MTX1004"
MTX_UNTERMINATED_COMMENT = "MTX1005"
MTX_NUMBER_OUT_OF_RANGE = "MTX1006"

# Syntax (1xxx, parser)
MTX_UNEXPECTED_TOKEN = "MTX1010"
MTX_UNEXPECTED_EOF = "MTX1011"
MTX_INVALID_ASSIGNMENT_TARGET = "MTX1012"
MTX_INCLUDE_CYCLE = "MTX1013"
MTX_INCLUDE_DEPTH = "MTX1014"
MTX_SOURCE_TOO_COMPLEX = "MTX1015"

# Semantic / type system (2xxx)
MTX_UNKNOWN_TYPE = "MTX2001"
MTX_UNKNOWN_IDENTIFIER = "MTX2002"
MTX_UNKNOWN_MODULE = "MTX2003"
MTX_TYPE_MISMATCH = "MTX2004"
MTX_UNKNOWN_FUNCTION = "MTX2005"
MTX_ARGUMENT_COUNT = "MTX2006"
MTX_DUPLICATE_DECLARATION = "MTX2007"
MTX_MISSING_RETURN = "MTX2008"
MTX_INVALID_OPERATION = "MTX2009"
MTX_NOT_IMPLEMENTED = "MTX2010"
MTX_MODULE_PLANNED = "MTX2011"
MTX_DUPLICATE_FIELD = "MTX2012"
MTX_WRONG_ARGUMENT_TYPE = "MTX2013"
MTX_CONTROL_FLOW = "MTX2014"
MTX_VOID_EXPRESSION = "MTX2015"
MTX_RETURN_TYPE = "MTX2016"

# Bytecode (3xxx)
MTX_IO_ERROR = "MTX3001"
MTX_BAD_MAGIC = "MTX3002"
MTX_UNSUPPORTED_VERSION = "MTX3003"
MTX_BAD_CONSTANT = "MTX3004"
MTX_BAD_INSTRUCTION = "MTX3005"
MTX_BAD_JUMP = "MTX3006"
MTX_BAD_CONSTANT_REF = "MTX3007"
MTX_BAD_LOCAL = "MTX3008"
MTX_BAD_FUNCTION_REF = "MTX3009"
MTX_CHECKSUM_MISMATCH = "MTX3010"
MTX_TRUNCATED_BYTECODE = "MTX3011"
MTX_BAD_ENTRY = "MTX3012"
MTX_BAD_METADATA = "MTX3013"
MTX_CODEGEN_ERROR = "MTX3014"

# Native / Systems (5xxx)
MTX_NATIVE_IMAGE = "MTX5001"
MTX_NATIVE_UNSUPPORTED = "MTX5002"
MTX_NATIVE_COMPILE = "MTX5003"

# Runtime (4xxx)
MTX_DIVISION_BY_ZERO = "MTX4001"
MTX_RUNTIME_TYPE_ERROR = "MTX4002"
MTX_NUMBER_OVERFLOW = "MTX4003"
MTX_STACK_ERROR = "MTX4004"
MTX_ASSERTION_FAILED = "MTX4005"
MTX_RUNTIME_IO_ERROR = "MTX4006"
MTX_CONVERSION_ERROR = "MTX4007"
MTX_STACK_OVERFLOW = "MTX4008"
MTX_INDEX_ERROR = "MTX4009"
MTX_MATH_DOMAIN = "MTX4010"
MTX_ARGUMENT_ERROR = "MTX4011"
MTX_EXECUTION_LIMIT = "MTX4012"
MTX_LIST_INDEX = "MTX4013"
MTX_UNKNOWN_FIELD = "MTX4014"


class Severity(Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"


class Phase(Enum):
    COMPILER = "COMPILER"
    LOADER = "LOADER"
    RUNTIME = "RUNTIME"


# --------------------------------------------------------------------------
# Color support (MutyX purple + cyan branding)
# --------------------------------------------------------------------------

PURPLE = "\033[38;5;141m"
CYAN = "\033[38;5;51m"
RED = "\033[38;5;203m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"


def color_enabled(stream=None) -> bool:
    """Return True when ANSI color should be used on *stream*."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("MUTYX_NO_COLOR"):
        return False
    if os.environ.get("MUTYX_FORCE_COLOR"):
        return True
    stream = stream if stream is not None else sys.stdout
    return bool(getattr(stream, "isatty", lambda: False)())


def paint(text: str, *styles: str, enabled: bool = True) -> str:
    if not enabled or not styles:
        return text
    return "".join(styles) + text + RESET


# --------------------------------------------------------------------------
# Diagnostic model
# --------------------------------------------------------------------------


@dataclass(kw_only=True)
class Diagnostic:
    code: str
    message: str
    line: int = 1
    column: int = 1
    file: str | None = None
    suggestion: str | None = None
    severity: Severity = Severity.ERROR
    phase: Phase = Phase.COMPILER
    note: str | None = None

    def header(self) -> str:
        return f"MUTYX {self.phase.value} {self.severity.value}"

    def render(self, color: bool = False, source_line: str | None = None) -> str:
        c = color
        lines: list[str] = []
        title_color = RED if self.severity is Severity.ERROR else PURPLE
        lines.append(paint(self.header(), BOLD, title_color, enabled=c))
        lines.append("")
        lines.append(paint(f"Code: {self.code}", CYAN, enabled=c))
        if self.file:
            lines.append(paint(f"File: {self.file}", CYAN, enabled=c))
        lines.append(paint(f"Line: {self.line}", CYAN, enabled=c))
        lines.append(paint(f"Column: {self.column}", CYAN, enabled=c))
        lines.append("")
        lines.append(paint("Problem:", BOLD, PURPLE, enabled=c))
        lines.append(self.message)
        if source_line is not None:
            lines.append("")
            lines.append(paint(f"  {self.line} | {source_line}", DIM, enabled=c))
            caret_offset = 6 + max(self.column - 1, 0)
            lines.append(paint(" " * caret_offset + "^", RED, BOLD, enabled=c))
        if self.note:
            lines.append("")
            lines.append(paint("Note:", BOLD, PURPLE, enabled=c))
            lines.append(self.note)
        if self.suggestion:
            lines.append("")
            lines.append(paint("Suggestion:", BOLD, PURPLE, enabled=c))
            lines.append(self.suggestion)
        return "\n".join(lines)

    def __str__(self) -> str:  # pragma: no cover - convenience
        return self.render(color=False)


class CompilerError(Exception):
    """Raised when compilation must stop because of diagnostics."""

    def __init__(self, diagnostics: "DiagnosticBag") -> None:
        self.diagnostics = diagnostics
        first = diagnostics.first_error
        message = (
            f"{first.code}: {first.message}" if first else "compilation failed"
        )
        super().__init__(message)


class DiagnosticBag:
    """Collects diagnostics for a single compilation unit."""

    def __init__(self, file: str | None = None, source: str | None = None) -> None:
        self.file = file
        self.source = source
        self.diagnostics: list[Diagnostic] = []

    # -- construction -------------------------------------------------
    def error(
        self,
        code: str,
        message: str,
        line: int = 1,
        column: int = 1,
        suggestion: str | None = None,
        phase: Phase = Phase.COMPILER,
        note: str | None = None,
    ) -> Diagnostic:
        diag = Diagnostic(
            code=code,
            message=message,
            line=max(1, line),
            column=max(1, column),
            file=self.file,
            suggestion=suggestion,
            severity=Severity.ERROR,
            phase=phase,
            note=note,
        )
        self.diagnostics.append(diag)
        return diag

    def warning(
        self,
        code: str,
        message: str,
        line: int = 1,
        column: int = 1,
        suggestion: str | None = None,
        phase: Phase = Phase.COMPILER,
    ) -> Diagnostic:
        diag = Diagnostic(
            code=code,
            message=message,
            line=max(1, line),
            column=max(1, column),
            file=self.file,
            suggestion=suggestion,
            severity=Severity.WARNING,
            phase=phase,
        )
        self.diagnostics.append(diag)
        return diag

    def extend(self, other: Iterable[Diagnostic]) -> None:
        for diag in other:
            if diag.file is None:
                diag.file = self.file
            self.diagnostics.append(diag)

    # -- queries ------------------------------------------------------
    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.severity is Severity.ERROR]

    @property
    def first_error(self) -> Diagnostic | None:
        errors = self.errors
        return errors[0] if errors else None

    def has_errors(self) -> bool:
        return bool(self.errors)

    def raise_if_errors(self) -> None:
        if self.has_errors():
            raise CompilerError(self)

    # -- output -------------------------------------------------------
    #: A source line longer than this is not echoed under the diagnostic.
    #: A 10,000-character line of nested parentheses would bury the message it
    #: is supposed to illustrate.
    MAX_QUOTED_LINE = 200

    def _source_line(self, line: int) -> str | None:
        if not self.source:
            return None
        lines = self.source.splitlines()
        if 1 <= line <= len(lines):
            text = lines[line - 1]
            return None if len(text) > self.MAX_QUOTED_LINE else text
        return None

    def render(self, color: bool | None = None) -> str:
        if color is None:
            color = color_enabled()
        chunks = [
            diag.render(color=color, source_line=self._context_for(diag))
            for diag in self.diagnostics
        ]
        return "\n\n".join(chunks)

    def render_errors(self, color: bool | None = None) -> str:
        if color is None:
            color = color_enabled()
        chunks = [
            diag.render(color=color, source_line=self._context_for(diag))
            for diag in self.errors
        ]
        return "\n\n".join(chunks)

    def _context_for(self, diag: Diagnostic) -> str | None:
        """Only quote a source line when the diagnostic belongs to this file.

        Included files get spliced in, so their diagnostics carry their own
        file name; quoting the includer's line N would be the wrong line.
        """
        if diag.file is not None and self.file is not None and diag.file != self.file:
            return None
        return self._source_line(diag.line)
