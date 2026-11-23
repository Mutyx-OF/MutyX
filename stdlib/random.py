"""Module ``random`` — pseudo random numbers (``include random``).

The generator is seeded from the operating system at startup.  ``random.seed``
makes sequences reproducible, which the tests use.
"""

from __future__ import annotations

import random as _random

from compiler.diagnostics import MTX_ARGUMENT_ERROR
from .registry import StdlibError, builtin

_generator = _random.Random()


@builtin("random", "seed", ["Number"], "Void")
def _seed(vm, args):
    _generator.seed(int(args[0]))
    return None


@builtin("random", "int", ["Number", "Number"], "Number")
def _int(vm, args):
    low, high = args
    if low > high:
        raise StdlibError(
            MTX_ARGUMENT_ERROR, "random.int requires low <= high."
        )
    return _generator.randint(low, high)


@builtin("random", "decimal", [], "Decimal")
def _decimal(vm, args):
    return _generator.random()


@builtin("random", "bool", [], "Boolean")
def _bool(vm, args):
    return _generator.random() < 0.5
