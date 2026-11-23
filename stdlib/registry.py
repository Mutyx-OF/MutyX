"""Standard library registry.

Modules register their native functions here.  The registry is the single
source of truth shared by the semantic analyser (signatures and type checking)
and the virtual machine (implementations).

Design notes
------------
* Implementations are plain Python callables ``impl(vm, args) -> object`` and
  operate on **native** values (``int``, ``float``, ``bool``, ``str``, ``None``).
  The VM converts Text values at the boundary, so this package never imports
  the runtime and stays testable in isolation.
* A Text result returned as ``str`` is allocated on the MutyX heap by the VM.
* Builtins raise :class:`StdlibError` with a MutyX runtime code; the VM turns
  that into a formatted MutyX runtime diagnostic.
* ``Void`` functions return ``None`` and push nothing on the VM stack.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


class StdlibError(Exception):
    """A failure raised by a standard-library function."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class BuiltinFunction:
    module: str
    name: str
    params: tuple[str, ...]
    returns: str
    impl: Callable[[object, list], object]

    @property
    def qualified_name(self) -> str:
        return f"{self.module}.{self.name}"

    @property
    def signature(self) -> str:
        return f"{self.qualified_name}({', '.join(self.params)}) -> {self.returns}"


MODULES: dict[str, dict[str, BuiltinFunction]] = {}

# Modules that exist in the roadmap but are not implemented yet.  Including
# them produces a clear MTX2011 diagnostic instead of a silently missing
# module; MutyX 0.3 does not ship fake functions.
PLANNED_MODULES: dict[str, str] = {}

#: Cleanup hooks, run by the VM when a program finishes however it finishes.
#: A module that owns an operating-system resource registers here so a runtime
#: error before its own cleanup cannot leak the resource.
SHUTDOWN_HANDLERS: list[Callable[[], None]] = []


def on_shutdown(func: Callable[[], None]) -> Callable[[], None]:
    """Register a cleanup hook; usable as a decorator."""
    SHUTDOWN_HANDLERS.append(func)
    return func


def shutdown() -> None:
    """Run every cleanup hook, newest first, swallowing their failures.

    A handler that raises must not turn a program's real error into a second,
    confusing one, and a failed cleanup of one resource must not stop the rest.

    Handlers stay registered and must be idempotent: one process runs many
    programs (the test suite runs hundreds), and a hook that unregistered itself
    on first use would stop protecting the second run.
    """
    for handler in reversed(SHUTDOWN_HANDLERS):
        try:
            handler()
        except Exception:  # pragma: no cover - cleanup is best effort
            continue


def builtin(module: str, name: str, params, returns: str):
    """Decorator registering a native function in *module*."""

    def decorator(func: Callable[[object, list], object]):
        signature = BuiltinFunction(
            module=module,
            name=name,
            params=tuple(params),
            returns=returns,
            impl=func,
        )
        MODULES.setdefault(module, {})[name] = signature
        return func

    return decorator


def get_builtin(qualified_name: str) -> BuiltinFunction | None:
    module, _, name = qualified_name.partition(".")
    return MODULES.get(module, {}).get(name)


def available_modules() -> list[str]:
    return sorted(MODULES)


def module_functions(module: str) -> list[str]:
    return sorted(MODULES.get(module, {}))


# --------------------------------------------------------------------------
# Value formatting shared by 'display', core.to_text and the VM
# --------------------------------------------------------------------------


def format_value(value: object) -> str:
    """Render a MutyX runtime value the way ``display`` prints it."""
    if value is None:
        return "void"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:  # NaN
            return "nan"
        if value == float("inf"):
            return "inf"
        if value == float("-inf"):
            return "-inf"
        return repr(value)
    if isinstance(value, str):
        return value
    return str(value)


def type_name_of(value: object) -> str:
    if value is None:
        return "Void"
    if isinstance(value, bool):
        return "Boolean"
    if isinstance(value, int):
        return "Number"
    if isinstance(value, float):
        return "Decimal"
    if isinstance(value, str):
        return "Text"
    return type(value).__name__
