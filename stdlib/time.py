"""Module ``time`` — clock access and sleeping (``include time``)."""

from __future__ import annotations

import time as _time
from datetime import datetime, timedelta, timezone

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


#: Added from the epoch rather than ``fromtimestamp``, which refuses a
#: timestamp before 1970 on Windows.
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@builtin("time", "iso8601", ["Number"], "Text")
def _iso8601(vm, args):
    """An ISO-8601 UTC timestamp, the form the compiler stamps into images."""
    try:
        return (_EPOCH + timedelta(seconds=int(args[0]))).isoformat()
    except (OverflowError, ValueError):
        raise StdlibError(
            MTX_ARGUMENT_ERROR,
            "time.iso8601 needs a timestamp the calendar can represent.",
        ) from None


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
