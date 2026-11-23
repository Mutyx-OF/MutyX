"""``.mtyxc`` loading and verification.

The loader is the only entry point that reads bytecode from disk.  It applies
the full validator (:meth:`BytecodeProgram.validate`) before the VM is allowed
to execute anything, then adapts format errors into MutyX diagnostics.
"""

from __future__ import annotations

import os

from compiler.bytecode import (
    HEADER_SIZE,
    TRAILER_SIZE,
    BytecodeFormatError,
    BytecodeProgram,
)
from compiler.diagnostics import (
    MTX_IO_ERROR,
    MTX_TRUNCATED_BYTECODE,
    Diagnostic,
    Phase,
)

MAX_BYTECODE_BYTES = 32 * 1024 * 1024


class BytecodeLoadError(Exception):
    """Raised when a ``.mtyxc`` file cannot be loaded."""

    def __init__(self, code: str, message: str, suggestion: str | None = None) -> None:
        self.code = code
        self.message = message
        self.suggestion = suggestion
        super().__init__(f"{code}: {message}")

    def to_diagnostic(self, file: str | None = None) -> Diagnostic:
        return Diagnostic(
            code=self.code,
            message=self.message,
            file=file,
            suggestion=self.suggestion,
            phase=Phase.LOADER,
        )


def load_bytes(data: bytes, file: str = "<bytecode>") -> BytecodeProgram:
    if len(data) < HEADER_SIZE + TRAILER_SIZE:
        raise BytecodeLoadError(
            MTX_TRUNCATED_BYTECODE,
            "File is too short to be a MutyX bytecode image.",
            suggestion="Rebuild the program with 'mutyx build'.",
        )
    try:
        program = BytecodeProgram.from_bytes(data)
        program.validate()
    except BytecodeFormatError as exc:
        raise BytecodeLoadError(exc.code, exc.message, exc.suggestion) from None
    return program


def load_file(path: str) -> BytecodeProgram:
    try:
        size = os.path.getsize(path)
        if size > MAX_BYTECODE_BYTES:
            raise BytecodeLoadError(
                MTX_IO_ERROR,
                f"Bytecode file is larger than the {MAX_BYTECODE_BYTES} byte limit.",
            )
        with open(path, "rb") as handle:
            data = handle.read()
    except BytecodeLoadError:
        raise
    except OSError as exc:
        raise BytecodeLoadError(
            MTX_IO_ERROR,
            f"Cannot read bytecode file '{path}': {getattr(exc, 'strerror', None) or exc}",
            suggestion="Check that the file exists and is readable.",
        ) from None

    try:
        program = BytecodeProgram.from_bytes(data)
        program.validate()
    except BytecodeFormatError as exc:
        raise BytecodeLoadError(exc.code, exc.message, exc.suggestion) from None
    return program
