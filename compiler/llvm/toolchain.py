"""LLVM toolchain discovery and native linking.

The MutyX LLVM back end emits IR text; this module turns that IR (plus the
freestanding runtime) into a native executable for the selected target.

No Python dependency on LLVM is required: ``clang`` is discovered at runtime
(``MUTYX_CLANG``, ``PATH``, the LLVM installer, MSYS2 clang64/ucrt64/mingw64)
and drives ``lld``.

Targets are x86_64 only for now:

==========  ===========================  ==============
``--target``  triple                       output
==========  ===========================  ==============
``windows``   ``x86_64-w64-windows-gnu``   ``.exe``
``linux``     ``x86_64-unknown-linux-gnu``  (no suffix)
``freebsd``   ``x86_64-unknown-freebsd``    (no suffix)
==========  ===========================  ==============

Linux and FreeBSD output is fully static and freestanding (raw ``syscall``),
so it links with ``lld`` alone and needs no target sysroot.  The Windows target
needs the mingw-w64 import libraries that ship with clang/LLVM installs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass

from .runtime_c import RUNTIME_SOURCE

TOOLCHAIN_HINT = (
    "Install LLVM/Clang (winget install LLVM.LLVM, or "
    "'pacman -S mingw-w64-clang-x86_64-clang mingw-w64-clang-x86_64-lld' in "
    "MSYS2), put clang on PATH, or set MUTYX_CLANG to clang's full path."
)


@dataclass(frozen=True)
class Target:
    name: str
    triple: str
    suffix: str
    windows: bool
    description: str


TARGETS: dict[str, Target] = {
    "windows": Target(
        "windows",
        "x86_64-w64-windows-gnu",
        ".exe",
        True,
        "Windows x86_64 (PE32+ console executable)",
    ),
    "linux": Target(
        "linux",
        "x86_64-unknown-linux-gnu",
        "",
        False,
        "Linux x86_64 (static ELF)",
    ),
    "freebsd": Target(
        "freebsd",
        "x86_64-unknown-freebsd",
        "",
        False,
        "FreeBSD x86_64 (static ELF)",
    ),
}


class ToolchainError(Exception):
    """The LLVM toolchain is missing or refused to build the program."""

    def __init__(self, message: str, detail: str = "") -> None:
        self.message = message
        self.detail = detail
        super().__init__(message)


@dataclass
class BuildResult:
    output: str
    clang: str
    target: Target
    size: int
    log: str
    ir_path: str | None = None


def host_target_name() -> str:
    if os.name == "nt" or sys.platform.startswith("win"):
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    if "freebsd" in sys.platform:
        return "freebsd"
    return "linux"


def target_for(name: str) -> Target | None:
    return TARGETS.get(name)


def _candidates():
    override = os.environ.get("MUTYX_CLANG")
    if override:
        yield override
    found = shutil.which("clang")
    if found:
        yield found
    for variable in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(variable)
        if base:
            yield os.path.join(base, "LLVM", "bin", "clang.exe")
    yield r"C:\msys64\clang64\bin\clang.exe"
    yield r"C:\msys64\ucrt64\bin\clang.exe"
    yield r"C:\msys64\mingw64\bin\clang.exe"
    yield "/usr/bin/clang"
    yield "/usr/local/bin/clang"


def find_clang() -> str | None:
    """Return a usable clang executable path, or ``None``."""
    for candidate in _candidates():
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _toolchain_environment(clang: str) -> dict:
    environment = os.environ.copy()
    directory = os.path.dirname(os.path.abspath(clang))
    existing = environment.get("PATH", "")
    environment["PATH"] = directory + os.pathsep + existing if existing else directory
    return environment


def build_command(
    clang: str,
    target: Target,
    runtime_path: str,
    ir_path: str,
    output: str,
    gui: bool = False,
) -> list[str]:
    """The clang/lld command line for one program.

    ``gui`` selects the Windows subsystem: a ``window.open`` program is a
    desktop application, so it must not be given a console window it never
    uses.  Everything else keeps the console subsystem and its stdio.
    """
    command = [
        clang,
        f"--target={target.triple}",
        "-O2",
        "-ffreestanding",
        "-fno-builtin",
        "-fno-stack-protector",
        "-fno-asynchronous-unwind-tables",
        "-fno-unwind-tables",
        "-nostdlib",
        "-fuse-ld=lld",
        "-Wl,--build-id=none",
    ]
    if target.windows:
        command += [
            "-Wl,/subsystem:windows" if gui else "-Wl,/subsystem:console",
            "-Wl,/entry:mainCRTStartup",
            "-Wl,/nodefaultlib",
            "-lkernel32",
            # CommandLineToArgvW provides the native system.args() contract.
            "-lshell32",
            # Winsock for the `networking` module (WSAStartup, socket, send...).
            "-lws2_32",
            # The `window` module: window management plus GDI drawing. Always
            # linked, because the runtime always contains the window code and
            # a console program that opens a window must still link.
            "-luser32",
            "-lgdi32",
            "-lopengl32",
        ]
    else:
        # FreeBSD's driver omits '-m elf_x86_64'; lld only understands GNU
        # emulation options such as --eh-frame-hdr after it knows the emulation.
        command += ["-static", "-Wl,-m,elf_x86_64", "-Wl,-e,_start"]
    command += [runtime_path, ir_path, "-o", output]
    return command


def compile_program(
    ir_text: str,
    output_path: str,
    target: Target,
    source_name: str = "<source>",
    clang: str | None = None,
    keep_ir: bool = False,
    gui: bool = False,
) -> BuildResult:
    """Compile *ir_text* into a native executable at *output_path*."""
    compiler = clang or find_clang()
    if compiler is None:
        raise ToolchainError(
            "No LLVM toolchain found: the LLVM back end needs clang and lld.",
            TOOLCHAIN_HINT,
        )

    directory = os.path.dirname(os.path.abspath(output_path))
    if directory and not os.path.isdir(directory):
        raise ToolchainError(f"The output directory does not exist: {directory}")

    workdir = tempfile.mkdtemp(prefix="mutyx-llvm-")
    runtime_path = os.path.join(workdir, "mutyx_runtime.c")
    ir_path = os.path.join(workdir, "module.ll")
    try:
        with open(runtime_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(RUNTIME_SOURCE)
        with open(ir_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(ir_text)

        command = build_command(
            compiler, target, runtime_path, ir_path, output_path, gui=gui
        )
        try:
            process = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_toolchain_environment(compiler),
            )
        except OSError as exc:
            raise ToolchainError(
                f"Cannot run the LLVM toolchain at '{compiler}': {exc}"
            ) from None

        log = (process.stdout or "") + (process.stderr or "")
        if process.returncode != 0 or not os.path.isfile(output_path):
            raise ToolchainError(
                f"clang could not build '{source_name}' for {target.name}.",
                log.strip() or "clang produced no diagnostics.",
            )

        saved_ir: str | None = None
        if keep_ir:
            saved_ir = os.path.splitext(output_path)[0] + ".ll"
            shutil.copyfile(ir_path, saved_ir)

        return BuildResult(
            output=output_path,
            clang=compiler,
            target=target,
            size=os.path.getsize(output_path),
            log=log.strip(),
            ir_path=saved_ir,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def toolchain_info() -> dict[str, str | bool | None]:
    """Diagnostics shown by ``mutyx llvm info``."""
    clang = find_clang()
    lld = None
    if clang is not None:
        directory = os.path.dirname(os.path.abspath(clang))
        for name in ("ld.lld", "ld.lld.exe", "lld-link.exe", "lld"):
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate):
                lld = candidate
                break
    return {
        "clang": clang,
        "lld": lld,
        "target": host_target_name(),
        "available": clang is not None,
    }
