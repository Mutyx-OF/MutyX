"""The freestanding MutyX Systems bootstrap image.

This is the Phase 9 hand-encoded demo: an ELF32 multiboot v1 image that QEMU
boots directly and that writes a banner to the debug console. It is kept for
`native demo`; compiled `.mtyx` programs go through the Systems compiler and
linker instead. It makes no kernel claim.
"""

from __future__ import annotations

from pathlib import Path

from ..backend.elf import build_multiboot_image
from ..backend.encoder import CodeBuffer

BANNER = (
    "MUTYX NATIVE\n"
    "Architecture: x86_64\n"
    "Freestanding bootstrap\n"
    "Systems mode: hand-encoded demo; use 'native build' for .mtyx source\n"
)


def build_code(banner: str = BANNER) -> bytes:
    """Encode the banner writer and the final halt loop."""
    buffer = CodeBuffer()
    buffer.write_debug_text(banner)
    buffer.halt_forever()
    return buffer.code


def build_demo_image(banner: str = BANNER) -> bytes:
    """Build the bootable bootstrap ELF image."""
    return build_multiboot_image(build_code(banner))


def write_demo_image(path: str | Path, banner: str = BANNER) -> int:
    """Write the bootstrap image and return its size in bytes."""
    image = build_demo_image(banner)
    Path(path).write_bytes(image)
    return len(image)
