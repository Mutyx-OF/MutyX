"""Module ``text`` — Text operations (``include text``).

Text values are immutable; every function that "modifies" a Text returns a new
Text allocated on the MutyX heap (and therefore managed by the collector).
Indices are zero-based; ``text.char_at`` raises MTX4009 when out of range.
"""

from __future__ import annotations

from compiler.diagnostics import (
    MTX_ARGUMENT_ERROR,
    MTX_INDEX_ERROR,
    MTX_RUNTIME_TYPE_ERROR,
)
from .registry import StdlibError, builtin


@builtin("text", "length", ["Text"], "Number")
def _length(vm, args):
    return len(args[0])


@builtin("text", "upper", ["Text"], "Text")
def _upper(vm, args):
    return args[0].upper()


@builtin("text", "lower", ["Text"], "Text")
def _lower(vm, args):
    return args[0].lower()


@builtin("text", "trim", ["Text"], "Text")
def _trim(vm, args):
    return args[0].strip()


@builtin("text", "contains", ["Text", "Text"], "Boolean")
def _contains(vm, args):
    return args[1] in args[0]


@builtin("text", "starts_with", ["Text", "Text"], "Boolean")
def _starts_with(vm, args):
    return args[0].startswith(args[1])


@builtin("text", "ends_with", ["Text", "Text"], "Boolean")
def _ends_with(vm, args):
    return args[0].endswith(args[1])


@builtin("text", "index_of", ["Text", "Text"], "Number")
def _index_of(vm, args):
    return args[0].find(args[1])


@builtin("text", "replace", ["Text", "Text", "Text"], "Text")
def _replace(vm, args):
    text, old, new = args
    if old == "":
        raise StdlibError(
            MTX_ARGUMENT_ERROR, "text.replace does not accept an empty search text."
        )
    return text.replace(old, new)


@builtin("text", "repeat", ["Text", "Number"], "Text")
def _repeat(vm, args):
    text, count = args
    if count < 0:
        raise StdlibError(
            MTX_ARGUMENT_ERROR, "text.repeat requires a non-negative count."
        )
    if len(text) * count > 10_000_000:
        raise StdlibError(
            MTX_ARGUMENT_ERROR,
            "text.repeat would allocate more than 10,000,000 characters.",
        )
    return text * count


@builtin("text", "slice", ["Text", "Number", "Number"], "Text")
def _slice(vm, args):
    text, start, end = args
    if start < 0 or end > len(text) or start > end:
        raise StdlibError(
            MTX_INDEX_ERROR,
            f"text.slice range [{start}, {end}) is invalid for a Text of length {len(text)}.",
        )
    return text[start:end]


@builtin("text", "split", ["Text", "Text"], "Text[]")
def _split(vm, args):
    text, separator = args
    if separator == "":
        raise StdlibError(
            MTX_ARGUMENT_ERROR, "text.split does not accept an empty separator."
        )
    return text.split(separator)


@builtin("text", "code_at", ["Text", "Number"], "Number")
def _code_at(vm, args):
    """Code of the character at *index* (ASCII texts round-trip exactly)."""
    text, index = args
    if index < 0 or index >= len(text):
        raise StdlibError(
            MTX_INDEX_ERROR,
            f"Text index {index} is out of range for a Text of length {len(text)}.",
        )
    return ord(text[index])


@builtin("text", "from_code", ["Number"], "Text")
def _from_code(vm, args):
    """One ASCII character (1..127).

    Native Text is UTF-8 bytes, so a code above 127 would occupy two bytes and
    code 0 would end the string; accepting them would make the two modes
    disagree. Both reject them with MTX4011 instead.
    """
    code = args[0]
    if code < 1 or code > 127:
        raise StdlibError(
            MTX_ARGUMENT_ERROR,
            f"text.from_code requires an ASCII code 1..127, but got {code}.",
        )
    return chr(code)


@builtin("text", "from_codes", ["Number[]"], "Text")
def _from_codes(vm, args):
    """One Text from a list of ASCII codes (1..127), in a single allocation.

    This is the bulk form of `text.from_code`, and the reason it exists: a
    program that builds a string one character at a time reallocates and copies
    on every concatenation, so a screen of 1200 cells would cost thousands of
    allocations per frame. Native mode allocates the result once; here the join
    does the same. Codes outside 1..127 are rejected, exactly as
    `text.from_code` rejects them, so the two modes agree.
    """
    values = args[0]
    items = getattr(values, "items", None)
    if items is None:
        raise StdlibError(
            MTX_RUNTIME_TYPE_ERROR,
            "text.from_codes expects a list of Numbers.",
        )
    codes = []
    for code in items:
        if not isinstance(code, int) or isinstance(code, bool) or code < 1 or code > 127:
            raise StdlibError(
                MTX_ARGUMENT_ERROR,
                f"text.from_codes requires ASCII codes 1..127, but got {code}.",
            )
        codes.append(chr(code))
    return "".join(codes)


@builtin("text", "char_at", ["Text", "Number"], "Text")
def _char_at(vm, args):
    text, index = args
    if index < 0 or index >= len(text):
        raise StdlibError(
            MTX_INDEX_ERROR,
            f"Text index {index} is out of range for a Text of length {len(text)}.",
        )
    return text[index]
