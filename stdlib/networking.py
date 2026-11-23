"""Module ``networking`` — TCP sockets (``include networking``).

Managed mode only for now: the native back end has no socket code, so
``mutyx llvm build`` rejects these calls with ``MTX5002`` instead of linking
something that would behave differently (see ``docs/networking.md``).

The API is deliberately blocking and Text-shaped, because that is what the
language can express today:

    include networking

    entity server = networking.listen(0)          # 0 = ask the OS for a port
    display "listening on " + core.to_text(networking.port(server))
    entity client = networking.accept(server)     # blocks
    display networking.recv(client, 1024)
    networking.send(client, "hello")
    networking.close(client)
    networking.close(server)

Sockets are numbers: a handle is an opaque id, never a file descriptor. Each
handle owns one connection (or one listening socket), and ``close`` releases
it. Handles start at 1 and are never reused, so a stale handle fails with
MTX4006 rather than talking to a different socket.

Security: ``listen`` binds the loopback interface only. ``listen_public`` binds
every interface and is an explicit opt-in. There is no sandbox, no timeout and
no TLS — a blocking call blocks the whole program.
"""

from __future__ import annotations

import socket

from compiler.diagnostics import MTX_RUNTIME_IO_ERROR
from .registry import StdlibError, builtin, on_shutdown

#: Port 0 asks the operating system for a free port.
_ANY_PORT = 0

_sockets: dict[int, socket.socket] = {}
_next_handle = 1


@on_shutdown
def _close_all() -> None:
    """Close every socket the program still owns.

    A program that fails before `close` (a runtime error, an `exit`, a failed
    assertion) would otherwise leak the socket and the port until the process
    dies. The VM runs this in a `finally`, so handles do not outlive a run.
    """
    for handle in list(_sockets):
        connection = _sockets.pop(handle, None)
        if connection is None:
            continue
        try:
            connection.close()
        except OSError:  # pragma: no cover - closing is best effort
            pass


def _register(sock: socket.socket) -> int:
    global _next_handle
    handle = _next_handle
    _next_handle += 1
    _sockets[handle] = sock
    return handle


def _lookup(handle: int, what: str) -> socket.socket:
    sock = _sockets.get(int(handle))
    if sock is None:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR,
            f"networking.{what} got handle {handle}, which is not an open socket.",
        )
    return sock


def _fail(action: str, exc: OSError) -> StdlibError:
    return StdlibError(
        MTX_RUNTIME_IO_ERROR,
        f"networking: {action} failed: {exc.strerror or exc}.",
    )


def _bind(port: int, host: str, public: bool) -> int:
    if port < 0 or port > 65535:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR,
            f"networking.listen needs a port in 0..65535, got {port}.",
        )
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if public:
            sock.bind(("" if family == socket.AF_INET else "::", port))
        else:
            sock.bind((host, port))
        sock.listen(16)
    except OSError as exc:
        sock.close()
        raise _fail(f"cannot listen on port {port}", exc) from None
    return _register(sock)


@builtin("networking", "listen", ["Number"], "Number")
def _listen(vm, args):
    """Listen on the loopback interface; use ``listen_public`` for all of them."""
    return _bind(int(args[0]), "127.0.0.1", False)


@builtin("networking", "listen_public", ["Number"], "Number")
def _listen_public(vm, args):
    return _bind(int(args[0]), "0.0.0.0", True)


@builtin("networking", "port", ["Number"], "Number")
def _port(vm, args):
    """The port a listening socket is bound to (useful after ``listen(0)``)."""
    try:
        return int(_lookup(args[0], "port").getsockname()[1])
    except OSError as exc:
        raise _fail("cannot read the local port", exc) from None


@builtin("networking", "accept", ["Number"], "Number")
def _accept(vm, args):
    """Block until a client connects; returns the connection's handle."""
    listener = _lookup(args[0], "accept")
    try:
        connection, _ = listener.accept()
    except OSError as exc:
        raise _fail("accept failed", exc) from None
    return _register(connection)


@builtin("networking", "connect", ["Text", "Number"], "Number")
def _connect(vm, args):
    host, port = args[0], int(args[1])
    if port < 0 or port > 65535:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR,
            f"networking.connect needs a port in 0..65535, got {port}.",
        )
    try:
        sock = socket.create_connection((host, port), timeout=None)
    except OSError as exc:
        raise _fail(f"cannot connect to {host}:{port}", exc) from None
    return _register(sock)


@builtin("networking", "send", ["Number", "Text"], "Number")
def _send(vm, args):
    """Write the Text as UTF-8; returns how many bytes went out."""
    sock = _lookup(args[0], "send")
    payload = str(args[1]).encode("utf-8")
    try:
        sock.sendall(payload)
    except OSError as exc:
        raise _fail("send failed", exc) from None
    return len(payload)


@builtin("networking", "recv", ["Number", "Number"], "Text")
def _recv(vm, args):
    """Read up to *limit* bytes; an empty Text means the peer closed."""
    sock = _lookup(args[0], "recv")
    limit = int(args[1])
    if limit <= 0:
        raise StdlibError(
            MTX_RUNTIME_IO_ERROR,
            f"networking.recv needs a positive limit, got {limit}.",
        )
    try:
        chunk = sock.recv(limit)
    except OSError as exc:
        raise _fail("recv failed", exc) from None
    return chunk.decode("utf-8", "replace")


@builtin("networking", "address", ["Number"], "Text")
def _address(vm, args):
    """The peer's ``host:port``, or ``""`` for a listening socket."""
    sock = _lookup(args[0], "address")
    try:
        peer = sock.getpeername()
    except OSError:
        return ""
    return f"{peer[0]}:{peer[1]}"


@builtin("networking", "close", ["Number"], "Void")
def _close(vm, args):
    sock = _lookup(args[0], "close")
    _sockets.pop(int(args[0]), None)
    try:
        sock.close()
    except OSError:
        pass
    return None
