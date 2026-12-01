"""Module ``filesystem`` — real file access (``include filesystem``).

Security: set the ``MUTYX_FS_ROOT`` environment variable to confine every path
to one directory tree.  When it is set, any path that resolves outside the root
is rejected with MTX4006.  Without it, MutyX filesystem calls have the same
access as the user running the VM (a capability system is planned).
"""

from __future__ import annotations

import os

from compiler.diagnostics import MTX_ARGUMENT_ERROR, MTX_RUNTIME_IO_ERROR
from runtime.limits import READ_BYTES_LIMIT
from .registry import StdlibError, builtin

# Same number the native runtime enforces, so both modes fail at the same size.
_MAX_READ_BYTES = READ_BYTES_LIMIT


def _resolve(path: str) -> str:
    absolute = os.path.abspath(path)
    root = os.environ.get("MUTYX_FS_ROOT")
    if root:
        root_abs = os.path.abspath(root)
        try:
            inside = os.path.commonpath([root_abs, absolute]) == root_abs
        except ValueError:  # different drives on Windows
            inside = False
        if not inside:
            raise StdlibError(
                MTX_RUNTIME_IO_ERROR,
                f"Path {path!r} is outside the MUTYX_FS_ROOT sandbox.",
            )
    return absolute


@builtin("filesystem", "read_text", ["Text"], "Text")
def _read_text(vm, args):
    path = _resolve(args[0])
    try:
        size = os.path.getsize(path)
        if size > _MAX_READ_BYTES:
            raise StdlibError(
                MTX_RUNTIME_IO_ERROR,
                f"File {args[0]!r} is larger than the {_MAX_READ_BYTES} byte limit.",
            )
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except StdlibError:
        raise
    except OSError as exc:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR, f"Cannot read {args[0]!r}: {exc.strerror or exc}."
        ) from None


@builtin("filesystem", "read_bytes", ["Text"], "Number[]")
def _read_bytes(vm, args):
    """Read a file as bytes; each element is a Number in 0..255."""
    path = _resolve(args[0])
    try:
        size = os.path.getsize(path)
        if size > _MAX_READ_BYTES:
            raise StdlibError(
                MTX_RUNTIME_IO_ERROR,
                f"File {args[0]!r} is larger than the {_MAX_READ_BYTES} byte limit.",
            )
        with open(path, "rb") as handle:
            return list(handle.read())
    except StdlibError:
        raise
    except OSError as exc:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR, f"Cannot read {args[0]!r}: {exc.strerror or exc}."
        ) from None


@builtin("filesystem", "write_text", ["Text", "Text"], "Void")
def _write_text(vm, args):
    path, content = args
    target = _resolve(path)
    try:
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except OSError as exc:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR, f"Cannot write {path!r}: {exc.strerror or exc}."
        ) from None
    return None


@builtin("filesystem", "write_bytes", ["Text", "Number[]"], "Void")
def _write_bytes(vm, args):
    """Write bytes to a file; each element is a Number in 0..255."""
    path, data = args
    payload = bytearray()
    for value in getattr(data, "items", data):
        if value < 0 or value > 255:
            raise StdlibError(
                MTX_ARGUMENT_ERROR,
                f"filesystem.write_bytes needs a byte value in 0..255, "
                f"but got {value}.",
            )
        payload.append(int(value))
    target = _resolve(path)
    try:
        with open(target, "wb") as handle:
            handle.write(bytes(payload))
    except OSError as exc:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR, f"Cannot write {path!r}: {exc.strerror or exc}."
        ) from None
    return None


@builtin("filesystem", "exists", ["Text"], "Boolean")
def _exists(vm, args):
    return os.path.exists(_resolve(args[0]))


@builtin("filesystem", "is_directory", ["Text"], "Boolean")
def _is_directory(vm, args):
    return os.path.isdir(_resolve(args[0]))


@builtin("filesystem", "file_size", ["Text"], "Number")
def _file_size(vm, args):
    path = _resolve(args[0])
    try:
        return os.path.getsize(path)
    except OSError as exc:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR, f"Cannot inspect {args[0]!r}: {exc.strerror or exc}."
        ) from None


@builtin("filesystem", "remove_file", ["Text"], "Void")
def _remove_file(vm, args):
    path = _resolve(args[0])
    try:
        os.remove(path)
    except OSError as exc:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR, f"Cannot remove {args[0]!r}: {exc.strerror or exc}."
        ) from None
    return None


@builtin("filesystem", "join", ["Text", "Text"], "Text")
def _join(vm, args):
    return os.path.join(args[0], args[1])


@builtin("filesystem", "basename", ["Text"], "Text")
def _basename(vm, args):
    return os.path.basename(args[0])
