"""MutyX runtime diagnostics (``MTX4xxx``)."""

from __future__ import annotations

from compiler.diagnostics import Diagnostic, Phase


class MutyxRuntimeError(Exception):
    """A MutyX-level runtime failure (not a Python error)."""

    def __init__(
        self,
        code: str,
        message: str,
        suggestion: str | None = None,
        line: int = 0,
        function: str | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.suggestion = suggestion
        self.line = line
        self.function = function
        super().__init__(f"{code}: {message}")

    def to_diagnostic(self, file: str | None = None) -> Diagnostic:
        note = f"Function: {self.function}" if self.function else None
        return Diagnostic(
            code=self.code,
            message=self.message,
            line=self.line or 1,
            column=1,
            file=file,
            suggestion=self.suggestion,
            phase=Phase.RUNTIME,
            note=note,
        )

    def __str__(self) -> str:
        location = f" (line {self.line})" if self.line else ""
        return f"{self.code}{location}: {self.message}"
