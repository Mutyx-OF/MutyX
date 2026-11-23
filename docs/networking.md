# Networking

`include networking` gives MutyX TCP sockets in **both modes**. The managed VM
uses the host's socket API through Python; the native back end talks to the
kernel directly (raw syscalls on Linux and FreeBSD, `ws2_32` on Windows), so a
compiled program needs no runtime library for networking.

```mutyx
include core
include networking

entity server = networking.listen(0)          # 0 = the OS picks a port
display "listening on " + core.to_text(networking.port(server))

entity client = networking.accept(server)     # blocks until someone connects
display networking.recv(client, 1024)
networking.send(client, "hello from MutyX")
networking.close(client)
networking.close(server)
```

## Functions

| Function | Returns | Notes |
| --- | --- | --- |
| `listen(port)` | handle | Binds **loopback only**; port `0` asks the OS for a free port |
| `listen_public(port)` | handle | Binds every interface — an explicit opt-in |
| `port(handle)` | Number | The bound port, useful after `listen(0)` |
| `accept(handle)` | handle | Blocks until a client arrives |
| `connect(host, port)` | handle | Blocks until connected or failed |
| `send(handle, text)` | Number | UTF-8 bytes written (`sendall`, so all of them) |
| `recv(handle, limit)` | Text | At most `limit` bytes; `""` means the peer closed |
| `address(handle)` | Text | `host:port` of the peer, `""` for a listener |
| `close(handle)` | Void | Releases the socket; the handle never becomes valid again |

Sockets are **numbers**. A handle is an opaque id, never a file descriptor, so a
stale handle fails with `MTX4006` instead of quietly talking to another socket.

## Rules and limits

* **Blocking.** `accept`, `connect` and `recv` block the whole program. There is
  no timeout, no non-blocking mode and no select loop, because the language has
  no threads or callbacks to build one from.
* **Text, not bytes.** `recv` decodes UTF-8 with replacement characters, and
  `send` encodes UTF-8. For binary protocols, read files with
  `filesystem.read_bytes` (which gives `Number[]`) and add a byte-layer socket
  API later; nothing pretends to do that today.
* **No TLS and no HTTP.** UDP does not exist: every socket is `SOCK_STREAM`.
* **Host names are a managed-mode feature.** The managed VM resolves whatever
  `connect` is given. The native back end has no resolver - a freestanding
  binary cannot call `getaddrinfo` without a C library - so it parses an IPv4
  literal instead and fails with `MTX4006` ("accepts IPv4 addresses only in
  native mode") for anything else. Pass `127.0.0.1` or a real address; this is
  the single documented difference between the two modes.
* **Errors** are `MTX4006` with a reason: a bad port, a refused connection, a
  closed handle, or a non-positive `recv` limit.
* **Not sandboxed.** `listen_public` really does listen on every interface.
  There is no capability system yet; treat a MutyX server like any other process
  running as you.
* **64 sockets at a time.** The native runtime keeps a fixed table of 64
  slots; `listen` on the 65th open socket fails with `MTX4006`. Managed mode is
  limited only by the host. `close` frees a slot for reuse, and a handle that
  was closed is never reused, so a stale handle keeps failing instead of
  pointing at a new socket.
* **`send` writes every byte.** A single `send` of a few hundred kilobytes comes
  back short, so the native runtime loops until the whole Text is written, the
  way `sendall` does in managed mode; the return value is the byte count.
* **Sockets do not outlive the program.** `close` is still the right thing to
  call, but it is not the only safety net: the VM runs the standard library's
  shutdown hooks in a `finally`, and `networking` closes every socket it still
  owns. A program that errors, exits early or simply forgets `close` releases
  its ports instead of leaking them until the process dies.

## A worked example

The test suite runs both directions:

* a MutyX server (`accept` + `recv` + `send` + `close`) against a Python client;
* a MutyX client (`connect` + `send` + `recv` + `address`) against a Python
  server.

See `tests/test_networking.py`, which also runs both directions in **native
mode**: a compiled client against a Python server, a compiled server against a
Python client, a host name refused with `MTX4006`, and a 300 000-byte payload
that must arrive byte-for-byte. Writing a server that prints its port before
blocking works in a terminal, but stdout is buffered when redirected, so a tool
that needs to announce a port should take it from the environment instead.
