"""Compile a MutyX source file to a bootable native image."""

from __future__ import annotations

from dataclasses import dataclass, field

from compiler.diagnostics import (
    MTX_NATIVE_COMPILE,
    MTX_NATIVE_UNSUPPORTED,
    DiagnosticBag,
    Phase,
)
from compiler.lexer import Lexer
from compiler.parser import Parser

from systems.backend.assembler import AssemblerError
from systems.backend.elf import ImageInfo, NativeImageError
from systems.backend.linker import LinkedImage, LinkError, link_objects
from systems.runtime.kernel import build_kernel_object
from systems.runtime.kernel64 import build_kernel64_object

from .checker import check_native
from .codegen import CodegenError, NativeCodegen


@dataclass
class NativeProgram:
    code: bytes
    data: bytes
    linked: LinkedImage
    symbols: dict[str, int] = field(default_factory=dict)

    def image(self) -> bytes:
        return self.linked.image()

    def info(self) -> ImageInfo:
        return self.linked.info()


@dataclass
class NativeCompilation:
    diagnostics: DiagnosticBag
    program: NativeProgram | None = None
    source: str = ""
    file: str = "<source>"

    @property
    def ok(self) -> bool:
        return self.program is not None and not self.diagnostics.has_errors()


def compile_native_source(
    source: str, file: str = "<source>", target: str = "i386"
) -> NativeCompilation:
    diagnostics = DiagnosticBag(file=file, source=source)
    tokens = Lexer(source, file=file, diagnostics=diagnostics).tokenize()
    program_ast = Parser(tokens, file=file, diagnostics=diagnostics).parse()
    if diagnostics.has_errors():
        return NativeCompilation(diagnostics=diagnostics, source=source, file=file)

    if target not in {"i386", "x86_64"}:
        diagnostics.error(
            MTX_NATIVE_COMPILE,
            f"Unknown native target '{target}'.",
            suggestion="Use 'i386' or 'x86_64'.",
        )
        return NativeCompilation(diagnostics=diagnostics, source=source, file=file)

    word_size = 8 if target == "x86_64" else 4
    analysis = check_native(program_ast, diagnostics, word_size=word_size)
    if diagnostics.has_errors():
        return NativeCompilation(diagnostics=diagnostics, source=source, file=file)

    try:
        compiled = NativeCodegen(analysis, slot_size=8 if target == "x86_64" else 4).generate()
        kernel = build_kernel64_object() if target == "x86_64" else build_kernel_object()
        linked = link_objects([kernel, compiled])
        program = NativeProgram(
            code=compiled.code,
            data=compiled.data,
            linked=linked,
            symbols=linked.symbols,
        )
        program.info()
    except (CodegenError, NativeImageError, LinkError) as exc:
        message = getattr(exc, "message", str(exc))
        suggestion = getattr(exc, "suggestion", None)
        diagnostics.error(
            MTX_NATIVE_COMPILE,
            f"Native code generation failed: {message}",
            suggestion=suggestion,
            phase=Phase.COMPILER,
        )
        return NativeCompilation(diagnostics=diagnostics, source=source, file=file)
    except AssemblerError as exc:
        diagnostics.error(
            MTX_NATIVE_COMPILE,
            f"Native assembler failed: {exc}",
            phase=Phase.COMPILER,
        )
        return NativeCompilation(diagnostics=diagnostics, source=source, file=file)
    return NativeCompilation(
        diagnostics=diagnostics, program=program, source=source, file=file
    )


def write_native_program(program: NativeProgram, path: str) -> int:
    image = program.image()
    with open(path, "wb") as handle:
        handle.write(image)
    return len(image)
