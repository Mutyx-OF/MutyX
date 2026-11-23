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
import sys

from compiler.diagnostics import MTX_ARGUMENT_ERROR
from .registry import StdlibError, builtin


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
