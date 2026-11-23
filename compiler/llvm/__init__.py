"""The MutyX LLVM back end.

``.mtyx`` source -> the managed front end (lexer, parser, semantic analysis,
type checking) -> LLVM IR -> native executable.

This exists because MutyX Systems was paused: the language still needs a real
native, multi-platform output path, and an LLVM back end delivers one without
the hand-written x86 encoder.  Managed ``.mtyxc`` output is unchanged and
remains the canonical managed format.
"""

from .backend import (
    SUPPORTED_BUILTINS,
    LLVMLowerer,
    UnsupportedFeature,
    generate_module,
)
from .builder import IRError, Module
from .toolchain import (
    TARGETS,
    BuildResult,
    Target,
    ToolchainError,
    build_command,
    compile_program,
    find_clang,
    host_target_name,
    target_for,
    toolchain_info,
)

__all__ = [
    "SUPPORTED_BUILTINS",
    "BuildResult",
    "IRError",
    "LLVMLowerer",
    "Module",
    "TARGETS",
    "Target",
    "ToolchainError",
    "UnsupportedFeature",
    "build_command",
    "compile_program",
    "find_clang",
    "generate_module",
    "host_target_name",
    "target_for",
    "toolchain_info",
]
