"""Resource limits shared by managed and native modes.

``compiler/llvm/runtime_c.py`` substitutes these numbers into the generated C,
so the native arena and the byte-read limit enforced by both modes are derived
from one place and cannot drift apart again.
"""

from __future__ import annotations

#: Native arena size in bytes (a static ``.bss`` array in the runtime).
ARENA_BYTES = 64 * 1024 * 1024

#: Largest file ``filesystem.read_bytes`` accepts, in bytes.
#:
#: A native byte list costs eight bytes per element and the reader's doubling
#: buffer holds up to twice the file, so a read needs roughly ``10 * limit``
#: arena space: 5 MiB needs about 56 MiB of the 64 MiB arena.  The limit is
#: what makes the documented ``MTX4006`` reachable instead of arena
#: exhaustion.
READ_BYTES_LIMIT = 5 * 1024 * 1024
