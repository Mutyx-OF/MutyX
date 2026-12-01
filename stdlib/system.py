"""Module ``system`` — host information and process control (``include system``).

Everything here is deliberately small and portable: the native runtime
(``compiler/llvm/runtime_c.py``) implements the same functions with the same
answers where it can, and the two modes agree on the values that a program can
observe — the console falls back to 80x24 for a pipe in both, ``read_key``
returns ``""`` when stdin is not a console in both, and an environment variable
that is not set is ``""`` in both.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import threading

from compiler.diagnostics import MTX_ARGUMENT_ERROR
from .registry import StdlibError, builtin


@builtin("system", "run", ["Text[]"], "Number")
def _run(vm, args):
    """Run an argument vector without a shell.

    Returns the child's exit code, or -1 if the process could not be started.
    Output and the launch flag are read through the three process result
    builtins. For an explicit executable path, its directory is prepended to
    PATH so clang can find adjacent linker tools.
    """
    command = [
        item.value if hasattr(item, "value") else str(item)
        for item in getattr(args[0], "items", args[0])
    ]
    if not command or not command[0]:
        raise StdlibError("MTX4011", "system.run expects a non-empty command.")
    vm._system_process_stdout = ""
    vm._system_process_stderr = ""
    vm._system_process_started = False
    flush = getattr(vm, "flush_output", None)
    if flush is not None:
        flush()
    environment = os.environ.copy()
    # Preserve normal PATH lookup for a bare command name. For an explicit
    # executable path (the LLVM driver passes clang's discovered path), add
    # its directory so clang can locate its adjacent lld binary.
    has_explicit_path = (
        bool(os.path.dirname(command[0]))
        or os.sep in command[0]
        or os.path.isfile(command[0])
    )
    if os.altsep:
        has_explicit_path = has_explicit_path or os.altsep in command[0]
    if has_explicit_path:
        executable_directory = os.path.dirname(os.path.abspath(command[0]))
        existing_path = environment.get("PATH", "")
        environment["PATH"] = (
            executable_directory + os.pathsep + existing_path
            if existing_path
            else executable_directory
        )
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
    except OSError as exc:
        vm._system_process_stderr = str(exc)
        return -1
    vm._system_process_stdout = completed.stdout or ""
    vm._system_process_stderr = completed.stderr or ""
    vm._system_process_started = True
    return completed.returncode


@builtin("system", "run_until", ["Text[]", "Text", "Number"], "Number")
def _run_until(vm, args):
    """Capture a child until a marker appears or the timeout expires.

    Child stdout and stderr are merged, matching the Systems QEMU boot harness.
    The return value is zero on marker detection, -1 on timeout or launch
    failure; captured output and the launch flag use the process result APIs.
    """
    command = [
        item.value if hasattr(item, "value") else str(item)
        for item in getattr(args[0], "items", args[0])
    ]
    marker = args[1].value if hasattr(args[1], "value") else str(args[1])
    timeout_ms = args[2]
    if not command or not command[0]:
        raise StdlibError("MTX4011", "system.run_until expects a non-empty command.")
    if timeout_ms < 0:
        raise StdlibError("MTX4011", "system.run_until timeout must be non-negative.")
    vm._system_process_stdout = ""
    vm._system_process_stderr = ""
    vm._system_process_started = False
    flush = getattr(vm, "flush_output", None)
    if flush is not None:
        flush()
    environment = os.environ.copy()
    has_explicit_path = (
        bool(os.path.dirname(command[0]))
        or os.sep in command[0]
        or os.path.isfile(command[0])
    )
    if os.altsep:
        has_explicit_path = has_explicit_path or os.altsep in command[0]
    if has_explicit_path:
        executable_directory = os.path.dirname(os.path.abspath(command[0]))
        existing_path = environment.get("PATH", "")
        environment["PATH"] = (
            executable_directory + os.pathsep + existing_path
            if existing_path
            else executable_directory
        )
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=environment,
            bufsize=0,
        )
    except OSError as exc:
        vm._system_process_stderr = str(exc)
        return -1
    vm._system_process_started = True
    chunks: list[bytes] = []
    finished = threading.Event()
    expected = marker.encode("utf-8")

    def read_output() -> None:
        assert process.stdout is not None
        while True:
            try:
                chunk = os.read(process.stdout.fileno(), 4096)
            except OSError:
                break
            if not chunk:
                break
            chunks.append(chunk)
            if expected and expected in b"".join(chunks):
                finished.set()
                break
        finished.set()

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    marker_seen = finished.wait(timeout_ms / 1000) and (
        not expected or expected in b"".join(chunks)
    )
    if process.poll() is None:
        process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    reader.join(timeout=2)
    if process.stdout is not None:
        process.stdout.close()
    vm._system_process_stdout = b"".join(chunks).decode("utf-8", errors="replace")
    return 0 if marker_seen else -1


@builtin("system", "process_stdout", [], "Text")
def _process_stdout(vm, args):
    return getattr(vm, "_system_process_stdout", "")


@builtin("system", "process_stderr", [], "Text")
def _process_stderr(vm, args):
    return getattr(vm, "_system_process_stderr", "")


@builtin("system", "process_started", [], "Boolean")
def _process_started(vm, args):
    return bool(getattr(vm, "_system_process_started", False))


def render_frame(frame, width: int, height: int) -> str:
    """ANSI truecolour frame: two spaces per pixel, one escape per colour run.

    The native runtime (``compiler/llvm/runtime_c.py``) emits exactly these
    bytes, so a program renders the same in both modes.
    """
    pixels = getattr(frame, "items", frame)
    if width <= 0 or height <= 0 or width * height > len(pixels):
        raise StdlibError(
            MTX_ARGUMENT_ERROR,
            f"system.blit needs a frame of at least {width * height} pixels.",
        )
    chunks: list[str] = ["\x1b[H"]
    for y in range(height):
        previous = None
        for x in range(width):
            colour = pixels[y * width + x]
            if colour != previous:
                chunks.append(
                    f"\x1b[48;2;{(colour >> 16) & 255};"
                    f"{(colour >> 8) & 255};{colour & 255}m"
                )
                previous = colour
            chunks.append("  ")
        chunks.append("\x1b[0m\n")
    return "".join(chunks)


def render_cells(codes, styles, width: int, height: int) -> str:
    """One Text for a character-cell frame: 256-colour codes and characters.

    A cell holds a Unicode code point, so the toolkit can draw rounded corners
    and box-drawing rules; anything outside ``1..0x10FFFF`` becomes ``?``. The
    native runtime writes the same bytes, one UTF-8 encoding per cell, and
    allocates nothing at all while doing it.
    """
    cells = getattr(codes, "items", codes)
    shades = getattr(styles, "items", styles)
    if width <= 0 or height <= 0 or width * height > len(cells) or width * height > len(
        shades
    ):
        raise StdlibError(
            MTX_ARGUMENT_ERROR,
            f"system.blit_cells needs a frame of at least {width * height} cells.",
        )
    chunks: list[str] = ["\x1b[H"]
    for y in range(height):
        previous = None
        for x in range(width):
            at = y * width + x
            style = shades[at]
            if style != previous:
                chunks.append(
                    f"\x1b[38;5;{(style // 256) % 256};48;5;{style % 256}m"
                )
                previous = style
            code = cells[at]
            chunks.append(chr(code) if 1 <= code <= 0x10FFFF else "?")
        chunks.append("\x1b[0m\n")
    return "".join(chunks)


@builtin(
    "system", "blit_cells", ["Number[]", "Number[]", "Number", "Number"], "Void"
)
def _blit_cells(vm, args):
    codes, styles, width, height = args
    vm.write(render_cells(codes, styles, width, height))
    flush = getattr(vm, "flush_output", None)
    if flush is not None:
        flush()
    return None


@builtin("system", "blit", ["Number[]", "Number", "Number"], "Void")
def _blit(vm, args):
    frame, width, height = args
    vm.write(render_frame(frame, width, height))
    flush = getattr(vm, "flush_output", None)
    if flush is not None:
        flush()
    return None


#: Windows scan codes that follow the \x00 / \xe0 prefix from msvcrt.
_WINDOWS_KEYS = {"H": "up", "P": "down", "K": "left", "M": "right"}


@builtin("system", "is_console", [], "Boolean")
def _is_console(vm, args):
    """True when standard input is a real console, so read_key can poll it."""
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


@builtin("system", "stdout_is_console", [], "Boolean")
def _stdout_is_console(vm, args):
    """True when standard output is attached to a terminal."""
    try:
        return bool(sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


@builtin("system", "read_key", [], "Text")
def _read_key(vm, args):
    """One waiting key as a lower-case name, or "" when nothing is pressed.

    Never blocks. Keys are letters (``"w"``), ``"left"``/``"right"``/
    ``"up"``/``"down"``, ``"escape"``, ``"space"``, ``"enter"``, ``"shift"``.
    The native runtime polls the Windows console the same way and returns ""
    everywhere else, so code that ignores "" behaves identically in both modes.
    """
    if not _is_console(vm, args):
        return ""  # a pipe or a file has no keys to poll

    if os.name == "nt":
        import msvcrt

        if not msvcrt.kbhit():
            return ""
        first = msvcrt.getwch()
        if first in ("\x00", "\xe0"):
            return _WINDOWS_KEYS.get(msvcrt.getwch(), "")
        if first == "\x1b":
            return "escape"
        if first in (" ", "\r", "\n"):
            return {" ": "space", "\r": "enter", "\n": "enter"}[first]
        if first.isalpha():
            return first.lower()
        return ""

    try:
        import select

        ready, _, _ = select.select([sys.stdin], [], [], 0)
        if not ready:
            return ""
        data = os.read(sys.stdin.fileno(), 1)
    except (OSError, ValueError):
        return ""
    if not data:
        return ""
    character = data.decode("utf-8", "ignore")
    if character == "\x1b":
        return "escape"
    if character.isalpha():
        return character.lower()
    return ""


def _console_size() -> tuple[int, int]:
    """Visible console size in character cells; (80, 24) when redirected.

    The native runtime answers the same 80x24 for a pipe (the Windows and
    ioctl queries both fail there), so a program that sizes a frame from this
    renders identically in both modes.
    """
    try:
        if not sys.stdout.isatty():
            return (80, 24)
        size = os.get_terminal_size(sys.stdout.fileno())
        return (int(size.columns), int(size.lines))
    except (AttributeError, OSError, ValueError):
        return (80, 24)


@builtin("system", "console_width", [], "Number")
def _console_width(vm, args):
    return _console_size()[0]


@builtin("system", "console_height", [], "Number")
def _console_height(vm, args):
    return _console_size()[1]


@builtin("system", "os", [], "Text")
def _os(vm, args):
    return platform.system()


@builtin("system", "args", [], "Text[]")
def _args(vm, args):
    """The arguments after the program file, as the host passed them."""
    return list(getattr(vm, "arguments", ()) or ())


@builtin("system", "arch", [], "Text")
def _arch(vm, args):
    return platform.machine()


@builtin("system", "runtime", [], "Text")
def _runtime(vm, args):
    return f"MutyX VM {getattr(vm, 'runtime_version', '0.1')}"


@builtin("system", "env", ["Text"], "Text")
def _env(vm, args):
    """An environment variable, or "" when it is not set."""
    return os.environ.get(str(args[0]), "")


@builtin("system", "exit", ["Number"], "Void")
def _exit(vm, args):
    """End the program with a status code, after the current statement."""
    vm.request_exit(int(args[0]))
    return None
