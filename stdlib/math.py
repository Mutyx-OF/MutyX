"""Module ``math`` — numeric helpers (``include math``).

All functions are statically typed.  Because MutyX only widens automatically
(``Number -> Decimal``), the integer helpers take ``Number`` and the exact
helpers take ``Decimal``.
"""

from __future__ import annotations

import math as _math

from compiler.diagnostics import MTX_MATH_DOMAIN
from .registry import StdlibError, builtin


@builtin("math", "abs", ["Number"], "Number")
def _abs(vm, args):
    return abs(int(args[0]))


@builtin("math", "min", ["Number", "Number"], "Number")
def _min(vm, args):
    return min(int(args[0]), int(args[1]))


@builtin("math", "max", ["Number", "Number"], "Number")
def _max(vm, args):
    return max(int(args[0]), int(args[1]))


@builtin("math", "sqrt", ["Decimal"], "Decimal")
def _sqrt(vm, args):
    value = args[0]
    if value < 0:
        raise StdlibError(
            MTX_MATH_DOMAIN, "math.sqrt requires a non-negative value."
        )
    return _math.sqrt(value)


@builtin("math", "pow", ["Decimal", "Decimal"], "Decimal")
def _pow(vm, args):
    base, exponent = args
    try:
        result = _math.pow(base, exponent)
    except (OverflowError, ValueError):
        raise StdlibError(
            MTX_MATH_DOMAIN, "math.pow result is not a finite Decimal."
        ) from None
    if _math.isinf(result) or result != result:
        raise StdlibError(
            MTX_MATH_DOMAIN, "math.pow result is not a finite Decimal."
        )
    return result


@builtin("math", "floor", ["Decimal"], "Number")
def _floor(vm, args):
    value = args[0]
    if _math.isinf(value) or value != value:
        raise StdlibError(
            MTX_MATH_DOMAIN, "math.floor requires a finite Decimal."
        )
    return int(_math.floor(value))


@builtin("math", "ceil", ["Decimal"], "Number")
def _ceil(vm, args):
    value = args[0]
    if _math.isinf(value) or value != value:
        raise StdlibError(
            MTX_MATH_DOMAIN, "math.ceil requires a finite Decimal."
        )
    return int(_math.ceil(value))


@builtin("math", "round", ["Decimal"], "Number")
def _round(vm, args):
    value = args[0]
    if _math.isinf(value) or value != value:
        raise StdlibError(
            MTX_MATH_DOMAIN, "math.round requires a finite Decimal."
        )
    return int(round(value))


@builtin("math", "pi", [], "Decimal")
def _pi(vm, args):
    return _math.pi
