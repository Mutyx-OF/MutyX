"""Module ``threads`` — concurrent tasks on operating-system threads.

MutyX programs run on one VM stack.  This module adds **structured
concurrency**: ``threads.spawn`` runs a task on a real OS thread, in its own
``VirtualMachine`` over the same immutable bytecode, with its own heap, operand
stack, frames and GC.  Values cross the thread boundary **by value** (arguments
are copied in, the result is copied out), so threads never share mutable heap
objects and there are no data races on Text, lists or structures.

That makes the model simple to reason about, and it also means the threads
cannot communicate through shared memory: pass data in as arguments and collect
it with ``join_*``.

Example::

    include threads
    include time

    task fetch(id: Number) -> Number {
        time.sleep(100)          # stand-in for blocking I/O
        return id * 2
    }

    entity a = threads.spawn("fetch", [1])
    entity b = threads.spawn("fetch", [2])
    display threads.join_number(a) + threads.join_number(b)

A task is named by its declared name in a Text, and its arguments are a list.
A handle is a positive Number owned by the running program.  ``join_number``,
``join_text``, ``join_decimal`` and ``join_boolean`` wait for the task and
return its result with the right type; ``wait`` discards it; ``done`` polls
without blocking.  A task that fails with a MutyX runtime error makes the join
fail with that same code and message, from the joining thread.

``spawn`` tasks that are never joined are still joined when the program ends
(up to a short timeout), so a run cannot leak Python threads.  Worker threads
are daemons, so a task that never finishes cannot keep the host process alive.

Host note: CPython runs Python bytecode under one global interpreter lock, so
these threads provide **concurrency, not parallel CPU throughput**.  Overlapping
work that blocks (``time.sleep``, networking, files) really does overlap;
pure-compute tasks interleave.  ``threads.cpu_count`` reports the host's
processors for programs that want to size a pool.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field

from compiler.diagnostics import (
    MTX_ARGUMENT_ERROR,
    MTX_RUNTIME_TYPE_ERROR,
)
from runtime.memory import ListObject, StructObject, TextObject

from .registry import StdlibError, builtin, type_name_of

#: Marker used to carry a structure across a thread boundary as plain data.
_STRUCT_TAG = "__mutyx_struct__"

#: How long program shutdown waits for a task it was never asked to join.
SHUTDOWN_TIMEOUT = 2.0


# --------------------------------------------------------------------------
# Value marshalling: MutyX heap object <-> plain Python data
# --------------------------------------------------------------------------


def _freeze(value):
    """Copy a MutyX value into plain Python data (leaves the source heap)."""
    if isinstance(value, TextObject):
        return value.value
    if isinstance(value, ListObject):
        return [_freeze(item) for item in value.items]
    if isinstance(value, StructObject):
        return {
            _STRUCT_TAG: value.type_name,
            "fields": [_freeze(item) for item in value.fields],
        }
    return value


def _thaw(vm, value):
    """Allocate a frozen value on *vm*'s heap.

    Every new object is pushed on the VM's operand stack as it is created, so a
    collection triggered by a later allocation cannot reclaim a partially built
    aggregate.  The caller clears the stack once the value is in a frame.
    """
    if isinstance(value, list):
        items = [_thaw(vm, item) for item in value]
        obj = vm.heap.alloc_list(items)
        vm.stack.append(obj)
        return obj
    if isinstance(value, dict) and _STRUCT_TAG in value:
        fields = [_thaw(vm, item) for item in value["fields"]]
        obj = vm.heap.alloc_struct(value[_STRUCT_TAG], fields)
        vm.stack.append(obj)
        return obj
    if isinstance(value, str):
        obj = vm.heap.alloc_text(value)
        vm.stack.append(obj)
        return obj
    return value


def _type_matches(type_name: str, value) -> bool:
    if type_name == "Any":
        return True
    if type_name == "Number":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "Decimal":
        return isinstance(value, float)
    if type_name == "Text":
        return isinstance(value, str)
    if type_name == "Boolean":
        return isinstance(value, bool)
    if type_name.endswith("[]"):
        element = type_name[:-2]
        return isinstance(value, list) and all(
            _type_matches(element, item) for item in value
        )
    return isinstance(value, dict) and value.get(_STRUCT_TAG) == type_name


def _native_type_name(value) -> str:
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict) and _STRUCT_TAG in value:
        return value[_STRUCT_TAG]
    return type_name_of(value)


# --------------------------------------------------------------------------
# Handles and the per-VM registry
# --------------------------------------------------------------------------


@dataclass
class _Handle:
    thread: threading.Thread | None = None
    done: threading.Event = field(default_factory=threading.Event)
    result: object = None
    error_code: str | None = None
    error_message: str | None = None


class ThreadRegistry:
    """Threads spawned by one VM, so every program cleans up its own."""

    def __init__(self, vm) -> None:
        self.vm = vm
        self._handles: dict[int, _Handle] = {}
        self._next = 1
        self._lock = threading.Lock()

    def start(self, function_index: int, arguments: list, output) -> int:
        with self._lock:
            handle_id = self._next
            self._next += 1
        handle = _Handle()
        self._handles[handle_id] = handle
        thread = threading.Thread(
            target=self._work,
            args=(handle, function_index, arguments, output),
            name=f"mutyx-thread-{handle_id}",
            daemon=True,
        )
        handle.thread = thread
        thread.start()
        return handle_id

    def _work(self, handle: _Handle, function_index: int, arguments, output) -> None:
        try:
            # Imported here: runtime.vm imports the stdlib registry, so a
            # module-level import would be circular.
            from runtime.vm import VirtualMachine

            child = VirtualMachine(
                self.vm.program,
                output=output,
                gc_threshold=self.vm.heap.gc_threshold,
                decoded_functions=self.vm.decoded,
            )
            thawed = [_thaw(child, item) for item in arguments]
            # The values now live in the frame's locals; nothing allocated
            # between clearing the roots and call_function installing them.
            child.stack.clear()
            handle.result = _freeze(child.call_function(function_index, thawed))
        except BaseException as exc:  # noqa: BLE001 - reported to the joiner
            handle.error_code = getattr(exc, "code", None)
            handle.error_message = getattr(exc, "message", None) or str(exc)
            if not handle.error_message:
                handle.error_message = exc.__class__.__name__
        finally:
            handle.done.set()

    def _require(self, handle_id) -> _Handle:
        if (
            not isinstance(handle_id, int)
            or isinstance(handle_id, bool)
            or handle_id not in self._handles
        ):
            raise StdlibError(
                MTX_ARGUMENT_ERROR,
                f"threads: {handle_id!r} is not a live thread handle.",
            )
        return self._handles[handle_id]

    def join(self, handle_id):
        handle = self._require(handle_id)
        handle.done.wait()
        if handle.error_code is not None:
            raise StdlibError(
                handle.error_code,
                f"thread {handle_id} failed: {handle.error_message}",
            )
        if handle.error_message is not None:
            raise StdlibError(
                MTX_RUNTIME_TYPE_ERROR,
                f"thread {handle_id} failed: {handle.error_message}",
            )
        return handle.result

    def is_done(self, handle_id) -> bool:
        return self._require(handle_id).done.is_set()

    def close(self) -> None:
        """Join whatever the program did not; never block for long."""
        for handle in list(self._handles.values()):
            thread = handle.thread
            if thread is not None and thread.is_alive():
                thread.join(timeout=SHUTDOWN_TIMEOUT)
        self._handles.clear()


def _registry(vm) -> ThreadRegistry:
    registry = getattr(vm, "thread_registry", None)
    if registry is None:
        registry = ThreadRegistry(vm)
        vm.thread_registry = registry
    return registry


def _find_task(vm, name: str) -> int:
    # Imported here: compiler.bytecode imports the stdlib registry, which
    # imports this module, so a module-level import would be circular.
    from compiler.bytecode import FUNCTION_KIND_TASK

    for index, info in enumerate(vm.program.functions):
        if info.kind == FUNCTION_KIND_TASK and info.name == name:
            return index
    available = sorted(
        info.name
        for info in vm.program.functions
        if info.kind == FUNCTION_KIND_TASK and info.name != "__script__"
    )
    if available:
        message = (
            f"threads.spawn: there is no task named '{name}'. "
            f"Declared tasks: {', '.join(available)}."
        )
    else:
        message = "threads.spawn: this program declares no tasks to spawn."
    raise StdlibError(MTX_ARGUMENT_ERROR, message)


# --------------------------------------------------------------------------
# Builtins
# --------------------------------------------------------------------------


@builtin("threads", "spawn", ["Text", "Any[]"], "Number")
def _spawn(vm, args):
    name, arguments = args
    if not isinstance(arguments, ListObject):
        raise StdlibError(
            MTX_RUNTIME_TYPE_ERROR,
            "threads.spawn expects a list of arguments.",
        )
    function_index = _find_task(vm, name)
    info = vm.program.functions[function_index]
    frozen = [_freeze(item) for item in arguments.items]
    if len(frozen) != info.arity:
        raise StdlibError(
            MTX_ARGUMENT_ERROR,
            f"threads.spawn: task '{name}' takes {info.arity} argument(s), "
            f"but {len(frozen)} were given.",
        )
    for position, (type_name, value) in enumerate(zip(info.param_types, frozen)):
        if not _type_matches(type_name, value):
            raise StdlibError(
                MTX_ARGUMENT_ERROR,
                f"threads.spawn: argument {position + 1} of '{name}' must be "
                f"{type_name}, but got {_native_type_name(value)}.",
            )
    return _registry(vm).start(function_index, frozen, vm.write)


def _join_raw(vm, handle):
    return _registry(vm).join(handle)


@builtin("threads", "join_number", ["Number"], "Number")
def _join_number(vm, args):
    value = _join_raw(vm, args[0])
    if isinstance(value, bool) or not isinstance(value, int):
        raise StdlibError(
            MTX_RUNTIME_TYPE_ERROR,
            f"threads.join_number: the task returned {_native_type_name(value)}, "
            "not Number.",
        )
    return value


@builtin("threads", "join_text", ["Number"], "Text")
def _join_text(vm, args):
    value = _join_raw(vm, args[0])
    if not isinstance(value, str):
        raise StdlibError(
            MTX_RUNTIME_TYPE_ERROR,
            f"threads.join_text: the task returned {_native_type_name(value)}, "
            "not Text.",
        )
    return value


@builtin("threads", "join_decimal", ["Number"], "Decimal")
def _join_decimal(vm, args):
    value = _join_raw(vm, args[0])
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StdlibError(
            MTX_RUNTIME_TYPE_ERROR,
            f"threads.join_decimal: the task returned {_native_type_name(value)}, "
            "not Decimal.",
        )
    return float(value)


@builtin("threads", "join_boolean", ["Number"], "Boolean")
def _join_boolean(vm, args):
    value = _join_raw(vm, args[0])
    if not isinstance(value, bool):
        raise StdlibError(
            MTX_RUNTIME_TYPE_ERROR,
            f"threads.join_boolean: the task returned {_native_type_name(value)}, "
            "not Boolean.",
        )
    return value


@builtin("threads", "wait", ["Number"], "Void")
def _wait(vm, args):
    _join_raw(vm, args[0])
    return None


@builtin("threads", "done", ["Number"], "Boolean")
def _done(vm, args):
    return _registry(vm).is_done(args[0])


@builtin("threads", "cpu_count", [], "Number")
def _cpu_count(vm, args):
    return os.cpu_count() or 1
