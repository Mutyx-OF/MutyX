"""The MutyX command-line interface.

Commands (MutyX 0.3)::

    mutyx build hello.mtyx     # compile to hello.mtyxc
    mutyx run hello.mtyx       # compile in memory and execute
    mutyx run hello.mtyxc      # execute an existing bytecode image
    mutyx check hello.mtyx     # type-check only
    mutyx version              # toolchain versions
    mutyx help                 # usage

Exit codes: 0 success · 1 compile/load/runtime failure · 2 usage error.
The program's own exit code is propagated by ``run``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

from compiler.diagnostics import (
    BOLD,
    CYAN,
    DIM,
    MTX_NATIVE_COMPILE,
    PURPLE,
    RED,
    DiagnosticBag,
    color_enabled,
    paint,
)
from compiler.llvm import (
    TARGETS,
    IRError,
    ToolchainError,
    UnsupportedFeature,
    compile_program,
    find_clang,
    generate_module,
    host_target_name,
    toolchain_info,
)
from compiler.llvm.toolchain import TOOLCHAIN_HINT
from compiler.pipeline import (
    BYTECODE_EXTENSION,
    SOURCE_EXTENSION,
    compile_file,
    output_path_for,
    read_source,
    write_bytecode,
)
from runtime.loader import BytecodeLoadError, load_file
from runtime.vm import VirtualMachine
from systems.backend.disassemble import decode, format_listing
from systems.backend.elf import NativeImageError, parse_multiboot_image
from systems.backend.qemu import boot_image, find_qemu
from systems.compiler.driver import compile_native_source
from systems.runtime.bootstrap import BANNER, build_demo_image
from systems.runtime.longmode import BANNER as LONGMODE_BANNER
from systems.runtime.longmode import build_longmode_image

MUTYX_VERSION = "0.5.0"
LANGUAGE_VERSION = "0.3.0"
RUNTIME_VERSION = "1.1.0"
BYTECODE_FORMAT_VERSION = "1.1"

_COMMANDS = (
    ("build <file.mtyx>", "Compile MutyX source into MutyX bytecode (.mtyxc)."),
    (
        "run <file> [arguments...]",
        "Run a .mtyx source (in memory) or a .mtyxc image; later arguments go to system.args().",
    ),
    ("check <file.mtyx>", "Type-check a source file without writing bytecode."),
    ("inspect <file> [-f N]", "Show the bytecode listing of a source or .mtyxc file."),
    (
        "native <build|build64|demo|demo64|disasm|info|run|run64>",
        "Systems mode: compile MutyX to i386 or x86_64, inspect and boot images.",
    ),
    (
        "llvm <build|run|ir|info>",
        "Compile MutyX to native executables (Windows, Linux, FreeBSD) via LLVM.",
    ),
    ("version", "Show the MutyX toolchain versions."),
    ("help", "Show this help message."),
)


def _configure_streams() -> None:
    """Emit UTF-8 regardless of the host console code page."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):  # pragma: no cover - exotic streams
            pass


def _color() -> bool:
    return color_enabled(sys.stdout)


def _banner(color: bool) -> str:
    return (
        paint("MUTYX", BOLD, PURPLE, enabled=color)
        + " "
        + paint(MUTYX_VERSION, BOLD, CYAN, enabled=color)
    )


def help_text(color: bool | None = None) -> str:
    if color is None:
        color = _color()
    lines = [
        _banner(color) + paint("  -  managed language toolchain", DIM, enabled=color),
        "",
        paint("Usage", BOLD, PURPLE, enabled=color),
        "  mutyx <command> [arguments]",
        "",
        paint("Commands", BOLD, PURPLE, enabled=color),
    ]
    for command, description in _COMMANDS:
        lines.append(f"  {command:<48} {description}")
    lines.extend(
        [
            "",
            paint("Build options", BOLD, PURPLE, enabled=color),
            "  -o, --output <path>   Write bytecode to a custom path.",
            "",
            paint("Global options", BOLD, PURPLE, enabled=color),
            "  --no-color            Disable ANSI colour output.",
            "",
            paint("Examples", BOLD, PURPLE, enabled=color),
            "  mutyx build hello.mtyx",
            "  mutyx run hello.mtyx",
            "  mutyx run hello.mtyx --verbose two words",
            "  mutyx run hello.mtyxc",
            "  mutyx check hello.mtyx",
            "  mutyx inspect hello.mtyx",
            "  mutyx native build hello.mtyx -o hello.elf",
            "  mutyx native demo -o mutyx-native.elf",
            "  mutyx native info hello.elf",
            "  mutyx native disasm hello.mtyx",
            "  mutyx native disasm hello.mtyx --target x86_64 -o hello.lst",
            "  mutyx native run",
            "  mutyx native run hello.mtyx",
            "  mutyx native build64 hello.mtyx -o hello-x86_64.elf",
            "  mutyx native run64 hello.mtyx",
            "  mutyx native demo64 -o mutyx-longmode.elf",
            "  mutyx native run64",
            "  mutyx llvm build hello.mtyx",
            "  mutyx llvm run hello.mtyx",
            "  mutyx llvm build hello.mtyx --target linux -o hello",
            "  mutyx llvm build gui/demo.mtyx --gui -o demo.exe",
            "  mutyx llvm ir hello.mtyx",
        ]
    )
    return "\n".join(lines)


def version_text(color: bool | None = None) -> str:
    if color is None:
        color = _color()
    return "\n".join(
        [
            _banner(color),
            paint("Managed language - compiler, bytecode and virtual machine", DIM, enabled=color),
            "",
            f"Language version : {LANGUAGE_VERSION}",
            f"Runtime          : MutyX VM {RUNTIME_VERSION}",
            f"Bytecode format  : {BYTECODE_FORMAT_VERSION}",
            "Managed mode     : available (this toolchain)",
            "LLVM backend     : native Windows/Linux/FreeBSD executables (needs clang)",
            "Systems mode     : compiled i386 and 64-bit long-mode subsets (paused)",
            "Vareon OS        : not started (requires MutyX Systems first)",
        ]
    )


def _fail(message: str, color: bool, color_name: str = RED) -> None:
    header = paint("MUTYX CLI ERROR", BOLD, color_name, enabled=color)
    print(f"{header}\n\n{message}", file=sys.stderr)


def _show_diagnostics(diagnostics, color: bool) -> None:
    rendered = diagnostics.render(color=color)
    if rendered:
        print(rendered, file=sys.stderr)


def _split_arguments(arguments: list[str]):
    """Split ``-o path`` out of an argument list. Returns (paths, output, error)."""
    paths: list[str] = []
    output: str | None = None
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in ("-o", "--output"):
            if index + 1 >= len(arguments):
                return paths, None, "'-o/--output' requires a path."
            output = arguments[index + 1]
            index += 2
            continue
        paths.append(argument)
        index += 1
    return paths, output, None


def _build(arguments: list[str], color: bool) -> int:
    paths, output, error = _split_arguments(arguments)
    if error is not None:
        _fail(error, color)
        return 2
    if len(paths) != 1:
        _fail("'build' expects exactly one .mtyx source file.", color)
        return 2
    source_path = paths[0]
    if not source_path.lower().endswith(SOURCE_EXTENSION):
        _fail(
            f"'build' expects a {SOURCE_EXTENSION} source file, but got '{source_path}'.\n"
            "Use 'mutyx run' to execute an existing .mtyxc file.",
            color,
        )
        return 2

    result = compile_file(source_path)
    if not result.ok:
        _show_diagnostics(result.diagnostics, color)
        return 1

    target = output or output_path_for(source_path)
    try:
        write_bytecode(result.program, target)
    except OSError as exc:
        _fail(f"Cannot write '{target}': {exc}", color)
        return 1

    size = os.path.getsize(target)
    headline = paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " BUILD OK", BOLD, CYAN, enabled=color
    )
    print(headline)
    print(f"  source    : {source_path}")
    print(f"  bytecode  : {target} ({size} bytes)")
    print(f"  functions : {len(result.program.functions)}")
    print(f"  constants : {len(result.program.constants)}")
    return 0


def _run(arguments: list[str], color: bool) -> int:
    """Run a source or image; the arguments after the file go to the program.

    Nothing after the file is parsed as a CLI option: a program that expects
    its own ``-o`` or ``--help`` has to receive it unchanged.
    """
    if not arguments:
        _fail(
            "'run' expects a file (.mtyx or .mtyxc); anything after it is "
            "passed to the program.",
            color,
        )
        return 2
    path = arguments[0]
    program_arguments = arguments[1:]
    lowercase = path.lower()

    if lowercase.endswith(SOURCE_EXTENSION):
        compiled = compile_file(path)
        if not compiled.ok:
            _show_diagnostics(compiled.diagnostics, color)
            return 1
        program = compiled.program
    elif lowercase.endswith(BYTECODE_EXTENSION):
        try:
            program = load_file(path)
        except BytecodeLoadError as exc:
            diagnostic = exc.to_diagnostic(os.path.basename(path))
            print(diagnostic.render(color=color), file=sys.stderr)
            return 1
    else:
        _fail(
            f"Cannot run '{path}': expected a {SOURCE_EXTENSION} or "
            f"{BYTECODE_EXTENSION} file.",
            color,
        )
        return 2

    machine = VirtualMachine(program, arguments=program_arguments)
    execution = machine.run()
    if execution.error is not None:
        diagnostic = execution.error.to_diagnostic(os.path.basename(path))
        print(diagnostic.render(color=color), file=sys.stderr)
        return 1
    return execution.exit_code


def _check(arguments: list[str], color: bool) -> int:
    paths, _, error = _split_arguments(arguments)
    if error is not None:
        _fail(error, color)
        return 2
    if len(paths) != 1:
        _fail("'check' expects exactly one .mtyx source file.", color)
        return 2
    path = paths[0]
    if not path.lower().endswith(SOURCE_EXTENSION):
        _fail(f"'check' expects a {SOURCE_EXTENSION} source file.", color)
        return 2

    result = compile_file(path, emit_bytecode=False)
    if result.diagnostics.has_errors():
        _show_diagnostics(result.diagnostics, color)
        return 1
    _show_diagnostics(result.diagnostics, color)  # warnings, if any
    headline = paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " CHECK OK", BOLD, CYAN, enabled=color
    )
    print(f"{headline}\n  {path}: no problems found.")
    return 0


def _inspect(arguments: list[str], color: bool) -> int:
    paths: list[str] = []
    function_index: int | None = None
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in ("-f", "--function"):
            if index + 1 >= len(arguments):
                _fail("'-f/--function' requires a function index.", color)
                return 2
            try:
                function_index = int(arguments[index + 1])
            except ValueError:
                _fail("'-f/--function' requires an integer index.", color)
                return 2
            index += 2
            continue
        paths.append(argument)
        index += 1

    if len(paths) != 1:
        _fail("'inspect' expects exactly one file (.mtyx or .mtyxc).", color)
        return 2
    path = paths[0]
    lowercase = path.lower()

    if lowercase.endswith(SOURCE_EXTENSION):
        compiled = compile_file(path)
        if not compiled.ok:
            _show_diagnostics(compiled.diagnostics, color)
            return 1
        program = compiled.program
    elif lowercase.endswith(BYTECODE_EXTENSION):
        try:
            program = load_file(path)
        except BytecodeLoadError as exc:
            print(
                exc.to_diagnostic(os.path.basename(path)).render(color=color),
                file=sys.stderr,
            )
            return 1
    else:
        _fail(
            f"Cannot inspect '{path}': expected a {SOURCE_EXTENSION} or "
            f"{BYTECODE_EXTENSION} file.",
            color,
        )
        return 2

    if function_index is not None and not (
        0 <= function_index < len(program.functions)
    ):
        _fail(
            f"Function index {function_index} is out of range "
            f"(0..{len(program.functions) - 1}).",
            color,
        )
        return 2

    metadata = program.metadata
    headline = paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " INSPECT", BOLD, CYAN, enabled=color
    )
    print(headline)
    print(f"  file       : {path}")
    print(
        "  format     : "
        f"{program.format_version[0]}.{program.format_version[1]}"
    )
    print(
        "  runtime    : "
        f"{program.runtime_version[0]}.{program.runtime_version[1]}"
    )
    print(f"  entry      : #{program.entry} {program.functions[program.entry].name}")
    print(f"  functions  : {len(program.functions)}")
    print(f"  constants  : {len(program.constants)}")
    print(f"  code bytes : {len(program.code)}")
    if metadata.get("source"):
        print(f"  source     : {metadata['source']}")
    if metadata.get("modules"):
        print(f"  modules    : {', '.join(metadata['modules'])}")
    if metadata.get("builtins"):
        print(f"  builtins   : {', '.join(metadata['builtins'])}")
    print()
    print(program.disassemble(function_index))
    return 0


NATIVE_IMAGE_NAME = "mutyx-native.elf"
_NATIVE_BANNER_END = BANNER.strip().splitlines()[-1]


def _native_error(message: str, color: bool) -> None:
    header = paint("MUTYX NATIVE ERROR", BOLD, RED, enabled=color)
    print(f"{header}\n\n{message}", file=sys.stderr)


def _report_native_info(path: str, image: bytes, color: bool) -> int:
    try:
        info = parse_multiboot_image(image)
    except NativeImageError as exc:
        _native_error(f"{exc.code}: {exc.message}", color)
        return 1
    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " NATIVE INFO", BOLD, CYAN, enabled=color
    ))
    print(f"  image      : {path}")
    print("  format     : ELF32 / multiboot v1 (i386, protected mode)")
    print(f"  entry      : 0x{info.entry:08X}")
    print(f"  load       : 0x{info.load_address:08X}")
    print(f"  image size : {info.image_size} bytes")
    print(
        f"  code       : {info.code_size} bytes "
        f"(file offset 0x{info.code_offset:X})"
    )
    print(
        "  multiboot  : ok "
        f"(header at file offset 0x{info.multiboot_offset:X})"
    )
    return 0


def _native_demo(arguments: list[str], color: bool) -> int:
    paths, output, error = _split_arguments(arguments)
    if error is not None:
        _native_error(error, color)
        return 2
    if paths:
        _native_error("'native demo' takes no input file; use -o to choose the output.", color)
        return 2
    target = output or NATIVE_IMAGE_NAME
    image = build_demo_image()
    try:
        with open(target, "wb") as handle:
            handle.write(image)
    except OSError as exc:
        _native_error(f"Cannot write '{target}': {exc}", color)
        return 1
    info = parse_multiboot_image(image)
    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " NATIVE BUILD OK", BOLD, CYAN, enabled=color
    ))
    print(f"  image     : {target} ({len(image)} bytes)")
    print("  format    : ELF32 / multiboot v1 (i386, protected mode)")
    print(f"  entry     : 0x{info.entry:08X}")
    print(f"  load      : 0x{info.load_address:08X}")
    print(f"  code      : {info.code_size} bytes")
    print(
        "  note      : hand-encoded demo; 'native build' compiles .mtyx source"
    )
    return 0


def _native_build64(arguments: list[str], color: bool) -> int:
    paths, output, error = _split_arguments(arguments)
    if error is not None:
        _native_error(error, color)
        return 2
    if len(paths) != 1:
        _native_error("'native build64' expects exactly one .mtyx source file.", color)
        return 2
    source_path = paths[0]
    try:
        source = read_source(source_path)
    except OSError as exc:
        _native_error(f"Cannot read '{source_path}': {exc}", color)
        return 1
    result = compile_native_source(
        source, file=os.path.basename(source_path), target="x86_64"
    )
    if not result.ok:
        _show_diagnostics(result.diagnostics, color)
        return 1
    assert result.program is not None
    target = output or os.path.splitext(source_path)[0] + "-x86_64.elf"
    try:
        image = result.program.image()
        with open(target, "wb") as handle:
            handle.write(image)
    except OSError as exc:
        _native_error(f"Cannot write '{target}': {exc}", color)
        return 1
    info = result.program.info()
    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " NATIVE BUILD OK", BOLD, CYAN, enabled=color
    ))
    print(f"  source    : {source_path}")
    print(f"  image     : {target} ({len(image)} bytes)")
    print(
        "  target    : x86_64 long mode, 64-bit ABI "
        "(entered from a 32-bit multiboot stub)"
    )
    print(f"  entry     : 0x{info.entry:08X}")
    print(f"  code      : {len(result.program.code)} bytes")
    print(f"  data      : {len(result.program.data)} bytes")
    return 0


def _native_demo64(arguments: list[str], color: bool) -> int:
    paths, output, error = _split_arguments(arguments)
    if error is not None:
        _native_error(error, color)
        return 2
    if paths:
        _native_error("'native demo64' takes no input file; use -o for the output.", color)
        return 2
    target = output or "mutyx-longmode.elf"
    image = build_longmode_image()
    try:
        with open(target, "wb") as handle:
            handle.write(image)
    except OSError as exc:
        _native_error(f"Cannot write '{target}': {exc}", color)
        return 1
    info = parse_multiboot_image(image)
    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " LONG MODE BUILD OK", BOLD, CYAN, enabled=color
    ))
    print(f"  image     : {target} ({len(image)} bytes)")
    print("  mode      : 32-bit multiboot entry -> 64-bit long mode")
    print(f"  entry     : 0x{info.entry:08X}")
    print("  note      : long-mode entry proof; the compiler is still i386")
    return 0


def _native_run64(arguments: list[str], color: bool) -> int:
    paths, output, error = _split_arguments(arguments)
    if error is not None:
        _native_error(error, color)
        return 2
    if len(paths) > 1:
        _native_error("'native run64' takes no input file or one .mtyx file.", color)
        return 2
    source_path = paths[0] if paths else None
    if source_path is not None and not source_path.endswith(".mtyx"):
        _native_error("'native run64' accepts a .mtyx source file.", color)
        return 2
    qemu = find_qemu()
    if qemu is None:
        _native_error(
            "QEMU was not found. Install qemu-system-x86_64, put it on PATH, "
            "or set MUTYX_QEMU to its full path.",
            color,
        )
        return 1
    if source_path is not None:
        try:
            source = read_source(source_path)
        except OSError as exc:
            _native_error(f"Cannot read '{source_path}': {exc}", color)
            return 1
        result = compile_native_source(
            source, file=os.path.basename(source_path), target="x86_64"
        )
        if not result.ok or result.program is None:
            _show_diagnostics(result.diagnostics, color)
            return 1
        image = result.program.image()
        expected = "\x04"
        label = source_path
    else:
        image = build_longmode_image()
        expected = LONGMODE_BANNER.strip()
        label = "long-mode entry demo"
    with tempfile.TemporaryDirectory() as directory:
        target = output or os.path.join(directory, "mutyx-longmode.elf")
        try:
            with open(target, "wb") as handle:
                handle.write(image)
        except OSError as exc:
            _native_error(f"Cannot write '{target}': {exc}", color)
            return 1
        print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
            " LONG MODE BOOT", BOLD, CYAN, enabled=color
        ))
        print(f"  image  : {label}")
        print(f"  qemu   : {qemu}")
        print()
        _, boot_output = boot_image(
            qemu, target, timeout=20.0, expect=expected
        )
    if source_path is not None:
        print(boot_output.replace("\x04", "").rstrip())
        if "\x04" not in boot_output:
            _native_error(
                "The program did not reach its halt marker in 64-bit mode.",
                color,
            )
            return 1
        return 0
    print(boot_output.rstrip())
    if LONGMODE_BANNER.strip() not in boot_output:
        _native_error("The image did not reach 64-bit code.", color)
        return 1
    return 0


def _native_disasm(arguments: list[str], color: bool) -> int:
    paths: list[str] = []
    output: str | None = None
    target_name = "i386"
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in ("-o", "--output", "--target", "-t"):
            if index + 1 >= len(arguments):
                _native_error(f"'{argument}' requires a value.", color)
                return 2
            if argument in ("-o", "--output"):
                output = arguments[index + 1]
            else:
                target_name = arguments[index + 1]
            index += 2
            continue
        paths.append(argument)
        index += 1
    if len(paths) != 1:
        _native_error(
            "'native disasm' expects exactly one .mtyx source file.\n"
            "It compiles the source in memory, so the listing keeps its symbols.",
            color,
        )
        return 2
    if target_name not in ("i386", "x86_64"):
        _native_error(
            f"Unknown disassembly target '{target_name}'.", color
        )
        return 2
    source_path = paths[0]
    if not source_path.lower().endswith(".mtyx"):
        _native_error("'native disasm' accepts a .mtyx source file.", color)
        return 2
    try:
        source = read_source(source_path)
    except OSError as exc:
        _native_error(f"Cannot read '{source_path}': {exc}", color)
        return 1
    result = compile_native_source(
        source, file=os.path.basename(source_path), target=target_name
    )
    if not result.ok or result.program is None:
        _show_diagnostics(result.diagnostics, color)
        return 1
    linked = result.program.linked
    code = linked.payload[: linked.code_size]
    instructions = decode(code, base=linked.entry)
    first = linked.entry
    last = first + len(code)
    target_text = (
        "x86_64 long mode (64-bit values, high heap/stack)"
        if target_name == "x86_64"
        else "i386 protected mode (4-byte slots)"
    )
    header = (
        paint("MUTYX", BOLD, PURPLE, enabled=color)
        + paint(" NATIVE DISASM", BOLD, CYAN, enabled=color),
        f"  source   : {source_path}",
        f"  target   : {target_text}",
        f"  code     : 0x{first:08X} .. 0x{last - 1:08X} "
        f"({len(code)} bytes, {len(instructions)} instructions)",
        f"  symbols  : {len(linked.symbols)} (labels and runtime symbols)",
    )
    listing = format_listing(instructions, first, linked.symbols, header)
    if output is None:
        print(listing)
        return 0
    try:
        with open(output, "w", encoding="utf-8") as handle:
            handle.write(listing + "\n")
    except OSError as exc:
        _native_error(f"Cannot write '{output}': {exc}", color)
        return 1
    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " NATIVE DISASM OK", BOLD, CYAN, enabled=color
    ))
    print(f"  source  : {source_path}")
    print(f"  listing : {output}")
    print(f"  code    : {len(code)} bytes, {len(instructions)} instructions")
    return 0


def _native_info(arguments: list[str], color: bool) -> int:
    if len(arguments) != 1:
        _native_error("'native info' expects exactly one image file.", color)
        return 2
    path = arguments[0]
    try:
        with open(path, "rb") as handle:
            image = handle.read()
    except OSError as exc:
        _native_error(f"Cannot read '{path}': {exc}", color)
        return 1
    return _report_native_info(path, image, color)


def _native_build(arguments: list[str], color: bool) -> int:
    paths, output, error = _split_arguments(arguments)
    if error is not None:
        _native_error(error, color)
        return 2
    if len(paths) != 1:
        _native_error("'native build' expects exactly one .mtyx source file.", color)
        return 2
    source_path = paths[0]
    try:
        source = read_source(source_path)
    except OSError as exc:
        _native_error(f"Cannot read '{source_path}': {exc}", color)
        return 1
    file_name = os.path.basename(source_path)
    result = compile_native_source(source, file=file_name)
    if not result.ok:
        _show_diagnostics(result.diagnostics, color)
        return 1
    assert result.program is not None
    target = output or os.path.splitext(source_path)[0] + ".elf"
    try:
        image = result.program.image()
        with open(target, "wb") as handle:
            handle.write(image)
    except OSError as exc:
        _native_error(f"Cannot write '{target}': {exc}", color)
        return 1
    info = result.program.info()
    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " NATIVE BUILD OK", BOLD, CYAN, enabled=color
    ))
    print(f"  source    : {source_path}")
    print(f"  image     : {target} ({len(image)} bytes)")
    print("  target    : i386 / ELF32 multiboot v1")
    print(f"  entry     : 0x{info.entry:08X}")
    print(f"  code      : {len(result.program.code)} bytes")
    print(f"  data      : {len(result.program.data)} bytes")
    return 0


def _native_run(arguments: list[str], color: bool) -> int:
    paths, output, error = _split_arguments(arguments)
    if error is not None:
        _native_error(error, color)
        return 2
    if len(paths) > 1:
        _native_error("'native run' takes no input file or one .mtyx file.", color)
        return 2
    source_path = paths[0] if paths else None
    if source_path is not None and not source_path.endswith(".mtyx"):
        _native_error("'native run' accepts a .mtyx source file.", color)
        return 2
    qemu = find_qemu()
    if qemu is None:
        _native_error(
            "QEMU was not found. Install qemu-system-x86_64, put it on PATH, "
            "or set MUTYX_QEMU to its full path.",
            color,
        )
        return 1

    if source_path is not None:
        try:
            source = read_source(source_path)
        except OSError as exc:
            _native_error(f"Cannot read '{source_path}': {exc}", color)
            return 1
        result = compile_native_source(source, file=os.path.basename(source_path))
        if not result.ok or result.program is None:
            _show_diagnostics(result.diagnostics, color)
            return 1
        image = result.program.image()
        expected = "\x04"
        label = source_path
    else:
        image = build_demo_image()
        expected = _NATIVE_BANNER_END
        label = "demo bootstrap"
    with tempfile.TemporaryDirectory() as directory:
        target = output or os.path.join(directory, NATIVE_IMAGE_NAME)
        try:
            with open(target, "wb") as handle:
                handle.write(image)
        except OSError as exc:
            _native_error(f"Cannot write '{target}': {exc}", color)
            return 1
        print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
            " NATIVE BOOT", BOLD, CYAN, enabled=color
        ))
        print(f"  image  : {label}")
        print(f"  qemu   : {qemu}")
        print()
        _, boot_output = boot_image(
            qemu, target, timeout=20.0, expect=expected
        )

    output_text = boot_output.replace("\x04", "")
    print(output_text.rstrip())
    if source_path is not None:
        if "\x04" not in boot_output:
            _native_error(
                "The program did not reach its halt marker before the timeout.",
                color,
            )
            return 1
        return 0
    if BANNER.splitlines()[0] not in boot_output:
        _native_error(
            "The image produced no MutyX Systems banner. "
            "Check that QEMU can load multiboot ELF images.",
            color,
        )
        return 1
    return 0


def _native(arguments: list[str], color: bool) -> int:
    if not arguments:
        _native_error(
            "'native' expects a subcommand: build, demo, info or run.", color
        )
        return 2
    action, rest = arguments[0], arguments[1:]
    if action == "build":
        return _native_build(rest, color)
    if action == "build64":
        return _native_build64(rest, color)
    if action == "demo64":
        return _native_demo64(rest, color)
    if action == "run64":
        return _native_run64(rest, color)
    if action == "demo":
        return _native_demo(rest, color)
    if action == "disasm":
        return _native_disasm(rest, color)
    if action == "info":
        return _native_info(rest, color)
    if action == "run":
        return _native_run(rest, color)
    _native_error(
        f"Unknown native action '{action}'. Use build, build64, demo, demo64, "
        "disasm, info, run or run64.",
        color,
    )
    return 2


def _llvm_parse(arguments: list[str], color: bool):
    """Parse LLVM command options.

    Returns ``(paths, output, target_name, keep_ir, gui, error)``.
    """
    paths: list[str] = []
    output: str | None = None
    target_name = host_target_name()
    keep_ir = False
    gui = False
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in ("-o", "--output", "--target", "-t"):
            if index + 1 >= len(arguments):
                return (
                    [], None, target_name, keep_ir, gui,
                    f"'{argument}' requires a value.",
                )
            value = arguments[index + 1]
            if argument in ("-o", "--output"):
                output = value
            else:
                target_name = value
            index += 2
            continue
        if argument == "--keep-ir":
            keep_ir = True
            index += 1
            continue
        if argument == "--gui":
            gui = True
            index += 1
            continue
        if argument.startswith("-"):
            return [], None, target_name, keep_ir, gui, f"Unknown option '{argument}'."
        paths.append(argument)
        index += 1
    if target_name not in TARGETS:
        return (
            [],
            None,
            target_name,
            keep_ir,
            gui,
            f"Unknown target '{target_name}'. Available targets: "
            + ", ".join(sorted(TARGETS))
            + ".",
        )
    return paths, output, target_name, keep_ir, gui, None


def _llvm_ir(source_path: str, target, color: bool) -> str | None:
    """Lower a source file to LLVM IR, reporting diagnostics on failure."""
    compiled = compile_file(source_path, emit_bytecode=False)
    if compiled.diagnostics.has_errors():
        _show_diagnostics(compiled.diagnostics, color)
        return None
    name = os.path.basename(source_path)
    try:
        return generate_module(compiled.analysis, file=name, triple=target.triple)
    except UnsupportedFeature as exc:
        bag = DiagnosticBag(file=name)
        bag.error(
            exc.code,
            exc.message,
            line=exc.line,
            column=exc.column,
            suggestion=exc.suggestion,
        )
        _show_diagnostics(bag, color)
        return None
    except IRError as exc:  # pragma: no cover - internal invariant
        bag = DiagnosticBag(file=name)
        bag.error(MTX_NATIVE_COMPILE, f"Internal LLVM back end failure: {exc}")
        _show_diagnostics(bag, color)
        return None


def _llvm_build(arguments: list[str], color: bool, run: bool) -> int:
    action = "run" if run else "build"
    paths, output, target_name, keep_ir, gui, error = _llvm_parse(arguments, color)
    if error is not None:
        _native_error(error, color)
        return 2
    if len(paths) != 1:
        _native_error(
            f"'llvm {action}' expects exactly one {SOURCE_EXTENSION} source file.",
            color,
        )
        return 2
    source_path = paths[0]
    if not source_path.lower().endswith(SOURCE_EXTENSION):
        _native_error(
            f"'llvm {action}' expects a {SOURCE_EXTENSION} source file, "
            f"but got '{source_path}'.",
            color,
        )
        return 2
    if gui and target_name != "windows":
        _native_error(
            "--gui builds a Windows desktop application: the window layer "
            "only exists for --target windows.",
            color,
        )
        return 2
    target = TARGETS[target_name]
    clang = find_clang()
    if clang is None:
        _native_error(
            "No LLVM toolchain found: the LLVM back end needs clang and lld.\n\n"
            + TOOLCHAIN_HINT,
            color,
        )
        return 1
    if run and target_name != host_target_name():
        _native_error(
            f"Cannot run a {target_name} executable on this "
            f"{host_target_name()} host.\n"
            "Use 'llvm build' to produce the binary, then run it on that system.",
            color,
        )
        return 2

    ir_text = _llvm_ir(source_path, target, color)
    if ir_text is None:
        return 1

    name = os.path.basename(source_path)
    if run:
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-run-") as directory:
            destination = os.path.join(
                directory, os.path.splitext(name)[0] + target.suffix
            )
            try:
                build = compile_program(
                    ir_text,
                    destination,
                    target,
                    name,
                    clang=clang,
                    keep_ir=keep_ir,
                    gui=gui,
                )
            except ToolchainError as exc:
                detail = f"\n\n{exc.detail}" if exc.detail else ""
                _native_error(f"{exc.message}{detail}", color)
                return 1
            print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
                " LLVM RUN", BOLD, CYAN, enabled=color
            ))
            print(f"  source : {source_path}")
            print(f"  target : {target.description}")
            print(f"  binary : {destination}")
            print()
            sys.stdout.flush()
            try:
                completed = subprocess.run([destination])
            except OSError as exc:
                _native_error(f"Cannot execute '{destination}': {exc}", color)
                return 1
            return completed.returncode

    destination = output or os.path.splitext(source_path)[0] + target.suffix
    try:
        build = compile_program(
            ir_text, destination, target, name, clang=clang, keep_ir=keep_ir, gui=gui
        )
    except ToolchainError as exc:
        detail = f"\n\n{exc.detail}" if exc.detail else ""
        _native_error(f"{exc.message}{detail}", color)
        return 1

    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " LLVM BUILD OK", BOLD, CYAN, enabled=color
    ))
    print(f"  source  : {source_path}")
    target_description = target.description
    if gui and target.windows:
        target_description = "Windows x86_64 (PE32+ GUI executable)"
    print(f"  target  : {target_description}")
    print(f"  triple  : {target.triple}")
    print(f"  binary  : {destination} ({build.size} bytes)")
    print(f"  clang   : {build.clang}")
    if build.ir_path:
        print(f"  ir      : {build.ir_path}")
    return 0


def _llvm_dump_ir(arguments: list[str], color: bool) -> int:
    paths, output, target_name, _, _, error = _llvm_parse(arguments, color)
    if error is not None:
        _native_error(error, color)
        return 2
    if len(paths) != 1:
        _native_error(
            f"'llvm ir' expects exactly one {SOURCE_EXTENSION} source file.", color
        )
        return 2
    source_path = paths[0]
    if not source_path.lower().endswith(SOURCE_EXTENSION):
        _native_error(f"'llvm ir' expects a {SOURCE_EXTENSION} source file.", color)
        return 2
    target = TARGETS[target_name]
    ir_text = _llvm_ir(source_path, target, color)
    if ir_text is None:
        return 1
    if output is None:
        print(ir_text, end="")
        return 0
    try:
        with open(output, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(ir_text)
    except OSError as exc:
        _native_error(f"Cannot write '{output}': {exc}", color)
        return 1
    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " LLVM IR OK", BOLD, CYAN, enabled=color
    ))
    print(f"  source  : {source_path}")
    print(f"  triple  : {target.triple}")
    print(f"  module  : {output} ({len(ir_text)} bytes)")
    return 0


def _llvm_info(arguments: list[str], color: bool) -> int:
    if arguments:
        _native_error("'llvm info' takes no arguments.", color)
        return 2
    info = toolchain_info()
    print(paint("MUTYX", BOLD, PURPLE, enabled=color) + paint(
        " LLVM INFO", BOLD, CYAN, enabled=color
    ))
    print(f"  host target : {info['target']}")
    print(f"  clang       : {info['clang'] or 'not found'}")
    print(f"  lld         : {info['lld'] or 'not found'}")
    print("  targets     :")
    for name in sorted(TARGETS):
        target = TARGETS[name]
        print(f"    {name:<8} {target.triple:<28} {target.description}")
    if not info["available"]:
        print()
        print(TOOLCHAIN_HINT)
        return 1
    return 0


def _llvm(arguments: list[str], color: bool) -> int:
    if not arguments:
        _native_error(
            "'llvm' expects a subcommand: build, run, ir or info.", color
        )
        return 2
    action, rest = arguments[0], arguments[1:]
    if action == "build":
        return _llvm_build(rest, color, run=False)
    if action == "run":
        return _llvm_build(rest, color, run=True)
    if action == "ir":
        return _llvm_dump_ir(rest, color)
    if action == "info":
        return _llvm_info(rest, color)
    _native_error(
        f"Unknown llvm action '{action}'. Use build, run, ir or info.", color
    )
    return 2


def main(argv: list[str] | None = None) -> int:
    _configure_streams()
    arguments = list(sys.argv[1:] if argv is None else argv)
    if "--no-color" in arguments:
        arguments = [argument for argument in arguments if argument != "--no-color"]
        os.environ["MUTYX_NO_COLOR"] = "1"
    color = _color()

    if not arguments:
        print(help_text(color))
        return 0

    command, rest = arguments[0], arguments[1:]

    if command in ("help", "-h", "--help"):
        print(help_text(color))
        return 0
    if command in ("version", "-v", "--version"):
        print(version_text(color))
        return 0
    if command == "build":
        return _build(rest, color)
    if command == "run":
        return _run(rest, color)
    if command == "check":
        return _check(rest, color)
    if command == "inspect":
        return _inspect(rest, color)
    if command == "native":
        return _native(rest, color)
    if command == "llvm":
        return _llvm(rest, color)

    _fail(f"Unknown command '{command}'.", color)
    print("", file=sys.stderr)
    print(help_text(color), file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
