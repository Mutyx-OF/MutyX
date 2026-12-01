"""The MutyX standard library.

Modules are loaded for their registration side effects.  ``core`` is always
available; every other module must be requested with ``include <module>``.

Implemented: ``core``, ``math``, ``text``, ``time``, ``random``, ``graphics3d``,
``filesystem``, ``system``, ``collections``, ``threads``, ``networking`` and
``window`` (a real desktop window: Tk in managed mode, Win32 in native mode).
Nothing is registered as planned-but-missing any more; a module either exists
or including it is ``MTX2003``.
"""

from __future__ import annotations

from . import (  # noqa: F401  (imported for registration side effects)
    collections,
    core,
    filesystem,
    graphics3d,
    math,
    networking,
    random,
    system,
    text,
    threads,
    time,
    window,
)
from .registry import (  # noqa: F401
    MODULES,
    PLANNED_MODULES,
    BuiltinFunction,
    StdlibError,
    available_modules,
    format_value,
    get_builtin,
    module_functions,
)

__all__ = [
    "MODULES",
    "PLANNED_MODULES",
    "BuiltinFunction",
    "StdlibError",
    "available_modules",
    "format_value",
    "get_builtin",
    "module_functions",
]
