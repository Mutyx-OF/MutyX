"""Module ``core`` — always available, no ``include`` required.

Functions
---------
core.to_text(value: Any) -> Text
    Render any value as Text.
core.to_number(value: Text) -> Number
    Parse an integer, truncating no digits; fails with MTX4007.
core.to_decimal(value: Text) -> Decimal
    Parse a decimal number; fails with MTX4007.
core.assert(condition: Boolean, message: Text) -> Void
    Abort the program with MTX4005 when *condition* is false.
core.gc() -> Number
    Run a garbage collection immediately; returns the number of objects freed.
"""

from __future__ import annotations

from compiler.diagnostics import (
    MTX_ASSERTION_FAILED,
    MTX_CONVERSION_ERROR,
    MTX_MATH_DOMAIN,
)
from .registry import StdlibError, builtin, format_value


def _render(vm, value) -> str:
    """Render with the VM when present so lists/structures format correctly."""
    formatter = getattr(vm, "format_value", None)
    if formatter is not None:
        return formatter(value)
    return format_value(value)


@builtin("core", "to_text", ["Any"], "Text")
def _to_text(vm, args):
    return _render(vm, args[0])


@builtin("core", "_text_from_codes", ["Number[]"], "Text")
def _text_from_codes(vm, args):
    """Decode a bytecode Text constant from Unicode code points.

    This internal bridge is used by the managed loader. Public text.from_codes
    remains ASCII-only so it stays consistent with the native runtime.
    """
    values = getattr(args[0], "items", args[0])
    chars = []
    for value in values:
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
            or value > 0x10FFFF
            or 0xD800 <= value <= 0xDFFF
        ):
            raise StdlibError(
                MTX_ARGUMENT_ERROR,
                "core._text_from_codes requires Unicode scalar values.",
            )
        chars.append(chr(value))
    return "".join(chars)


@builtin("core", "to_number", ["Text"], "Number")
def _to_number(vm, args):
    text = args[0].strip()
    try:
        return int(text, 10)
    except ValueError:
        raise StdlibError(
            MTX_CONVERSION_ERROR,
            f"Cannot convert {args[0]!r} to Number: the text is not an integer.",
        ) from None


@builtin("core", "to_decimal", ["Text"], "Decimal")
def _to_decimal(vm, args):
    text = args[0].strip()
    try:
        value = float(text)
    except ValueError:
        raise StdlibError(
            MTX_CONVERSION_ERROR,
            f"Cannot convert {args[0]!r} to Decimal: the text is not a decimal number.",
        ) from None
    if value != value or value in (float("inf"), float("-inf")):
        raise StdlibError(
            MTX_MATH_DOMAIN,
            f"Cannot convert {args[0]!r} to Decimal: the value is not finite.",
        )
    return value


@builtin("core", "assert", ["Boolean", "Text"], "Void")
def _assert(vm, args):
    condition, message = args
    if not condition:
        raise StdlibError(MTX_ASSERTION_FAILED, message)
    return None


@builtin("core", "write", ["Any"], "Void")
def _write(vm, args):
    """Write a value without a trailing newline (prompts, progress output)."""
    vm.write(_render(vm, args[0]))
    flush = getattr(vm, "flush_output", None)
    if flush is not None:
        flush()
    return None


@builtin("core", "write_error", ["Text"], "Void")
def _write_error(vm, args):
    """Write text to standard error without a trailing newline."""
    vm.write_error(args[0])
    flush = getattr(vm, "flush_error", None)
    if flush is not None:
        flush()
    return None


@builtin("core", "read_line", [], "Text")
def _read_line(vm, args):
    """Read one line from standard input; returns "" at end of input."""
    return vm.read_line()


@builtin("core", "gc", [], "Number")
def _gc(vm, args):
    return int(vm.collect_garbage())
