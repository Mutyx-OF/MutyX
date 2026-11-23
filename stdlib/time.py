"""Module ``time`` — clock access and sleeping (``include time``)."""

from __future__ import annotations

import time as _time

from compiler.diagnostics import MTX_ARGUMENT_ERROR
from .registry import StdlibError, builtin


@builtin("time", "now", [], "Number")
def _now(vm, args):
    """Unix time in whole seconds."""
    return int(_time.time())


@builtin("time", "millis", [], "Number")
def _millis(vm, args):
    """Monotonic-ish millisecond clock (Unix epoch, milliseconds)."""
    return int(_time.time() * 1000)


@builtin("time", "sleep", ["Number"], "Void")
def _sleep(vm, args):
    """Block the VM for *milliseconds*."""
    millis = args[0]
    if millis < 0:
        raise StdlibError(
            MTX_ARGUMENT_ERROR, "time.sleep requires a non-negative duration."
        )
    if millis > 60_000:
        raise StdlibError(
            MTX_ARGUMENT_ERROR, "time.sleep is limited to 60,000 milliseconds."
        )
    _time.sleep(millis / 1000.0)
    return None
