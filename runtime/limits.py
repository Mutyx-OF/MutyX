"""Resource limits shared by managed and native modes.

``compiler/llvm/runtime_c.py`` substitutes these numbers into the generated C,
so the native arena and the byte-read limit enforced by both modes are derived
from one place and cannot drift apart again.
"""

from __future__ import annotations

#: Native arena capacity in bytes. It is reserved from the OS at runtime,
#: rather than embedded in the executable's ``.bss``. The compiler pipeline
#: keeps intermediate values alive until process exit, so standalone builds
#: need more headroom than application binaries.
ARENA_BYTES = 2 * 1024 * 1024 * 1024

#: Largest file ``filesystem.read_bytes`` accepts, in bytes.
#:
#: A native byte list costs eight bytes per element and the reader's doubling
#: buffer holds up to twice the file, so a read needs roughly ``10 * limit``
#: arena space, or about 56 MiB. The limit makes the documented ``MTX4006``
#: reachable instead of arena exhaustion.
READ_BYTES_LIMIT = 5 * 1024 * 1024
