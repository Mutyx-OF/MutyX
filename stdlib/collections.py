"""Module ``collections`` — operations on typed lists (``include collections``).

MutyX lists are mutable, zero-based and passed by reference.  Functions here
change the list in place where that is natural (``push``, ``insert``,
``reverse``, ``sort_numbers``) and return a new value otherwise (``length``,
``index_of``, ``contains``, ``join``).  There is deliberately no ``pop``: use
``collections.remove_at`` and keep the removed value if you need it.

Indices out of range raise MTX4009/MTX4003 through the shared runtime codes.
Lists hold ``Any`` at the API boundary, so both ``Number[]`` and ``Text[]``
work; the MutyX type checker still enforces the element type at call sites.
"""

from __future__ import annotations

from compiler.diagnostics import (
    MTX_ARGUMENT_ERROR,
    MTX_LIST_INDEX,
    MTX_RUNTIME_TYPE_ERROR,
)
from .registry import StdlibError, builtin


def _require_list(value, function: str):
    items = getattr(value, "items", None)
    if not isinstance(items, list):
        raise StdlibError(
            MTX_RUNTIME_TYPE_ERROR,
            f"collections.{function} expects a list.",
        )
    return value


def _unwrap(value):
    """Text elements are TextObject instances; compare their text."""
    return value.value if hasattr(value, "value") else value


def _same(item, value) -> bool:
    left = _unwrap(item)
    right = _unwrap(value)
    if isinstance(left, bool) or isinstance(right, bool):
        return (
            isinstance(left, bool)
            and isinstance(right, bool)
            and left is right
        )
    return left == right


def _check_index(index: int, length: int, allow_end: bool, function: str) -> None:
    upper = length if allow_end else length - 1
    if index < 0 or index > upper:
        raise StdlibError(
            MTX_LIST_INDEX,
            f"collections.{function}: index {index} is out of range "
            f"for a list of length {length}.",
        )


@builtin("collections", "push", ["Any[]", "Any"], "Void")
def _push(vm, args):
    values, value = args
    # Builtins receive unboxed arguments, so a Text must be boxed again before
    # it is stored: a native str in a Text[] would break `a + b` later.
    _require_list(values, "push").items.append(vm.box(value))
    return None


@builtin("collections", "insert", ["Any[]", "Number", "Any"], "Void")
def _insert(vm, args):
    values, index, value = args
    _require_list(values, "insert")
    _check_index(index, len(values.items), True, "insert")
    values.items.insert(index, vm.box(value))
    return None


@builtin("collections", "remove_at", ["Any[]", "Number"], "Any")
def _remove_at(vm, args):
    values, index = args
    _require_list(values, "remove_at")
    _check_index(index, len(values.items), False, "remove_at")
    return values.items.pop(index)


@builtin("collections", "reverse", ["Any[]"], "Void")
def _reverse(vm, args):
    _require_list(args[0], "reverse").items.reverse()
    return None


@builtin("collections", "length", ["Any[]"], "Number")
def _length(vm, args):
    return len(_require_list(args[0], "length").items)


@builtin("collections", "index_of", ["Any[]", "Any"], "Number")
def _index_of(vm, args):
    values, value = args
    _require_list(values, "index_of")
    for index, item in enumerate(values.items):
        if _same(item, value):
            return index
    return -1


@builtin("collections", "contains", ["Any[]", "Any"], "Boolean")
def _contains(vm, args):
    values, value = args
    _require_list(values, "contains")
    return any(_same(item, value) for item in values.items)


@builtin("collections", "join", ["Text[]", "Text"], "Text")
def _join(vm, args):
    values, separator = args
    _require_list(values, "join")
    return separator.join(_unwrap(item) for item in values.items)


@builtin("collections", "sort_numbers", ["Number[]"], "Void")
def _sort_numbers(vm, args):
    values = _require_list(args[0], "sort_numbers")
    if any(isinstance(item, bool) or not isinstance(item, int) for item in values.items):
        raise StdlibError(
            MTX_RUNTIME_TYPE_ERROR,
            "collections.sort_numbers expects a list of Numbers.",
        )
    values.items.sort()
    return None


@builtin("collections", "sort_text", ["Text[]"], "Void")
def _sort_text(vm, args):
    values = _require_list(args[0], "sort_text")
    values.items.sort(key=_unwrap)
    return None


@builtin("collections", "clear", ["Any[]"], "Void")
def _clear(vm, args):
    _require_list(args[0], "clear").items.clear()
    return None


@builtin("collections", "is_empty", ["Any[]"], "Boolean")
def _is_empty(vm, args):
    return not _require_list(args[0], "is_empty").items


# Keep the argument error code referenced so the module's contract is explicit:
# separators/text arguments are validated by the VM before reaching here, but
# future functions may raise MTX4011 directly.
_ = MTX_ARGUMENT_ERROR
