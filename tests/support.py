"""Helpers shared by the test modules."""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from compiler.pipeline import compile_source  # noqa: E402
from runtime.vm import VirtualMachine  # noqa: E402


class ProgramError(AssertionError):
    """A MutyX program failed to compile or run during a test."""


def compile_program(source: str, file: str = "<test>", base_dir: str | None = None):
    result = compile_source(source, file=file, base_dir=base_dir or ROOT)
    if not result.ok:
        raise ProgramError("compile failed:\n" + result.diagnostics.render())
    return result.program


def run_source(source: str, gc_threshold: int = 64 * 1024, file: str = "<test>"):
    """Compile and run *source*; return (output, result, vm)."""
    program = compile_program(source, file=file)
    chunks: list[str] = []
    vm = VirtualMachine(program, output=chunks.append, gc_threshold=gc_threshold)
    result = vm.run()
    if not result.ok:
        raise ProgramError(f"runtime error: {result.error}")
    return "".join(chunks), result, vm


def run_lines(source: str, gc_threshold: int = 64 * 1024) -> list[str]:
    output, _, _ = run_source(source, gc_threshold=gc_threshold)
    return output.splitlines()
