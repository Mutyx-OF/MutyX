"""MutyX Systems — the freestanding native execution mode.

Current stage: **native compiler subset (i386 and x86_64 long mode)**.  `.mtyx`
source is checked by a Systems-specific analyser, lowered to x86 machine code,
assembled into a relocatable object, linked with a kernel/runtime object and
booted as an ELF32 multiboot image.  The 64-bit target enters long mode through
a GDT/PAE/page-table/far-jump sequence and runs a true 64-bit ABI: REX.W
values, 8-byte pointers/frames, 64-bit Numbers, and a heap/stack in a high
window above 4 GiB.  Pointers, `unsafe`, alloc/free, volatile access and port
I/O work.  Interrupts, exceptions, a general paging API and kernel services do
not exist yet.

See ``systems/README.md`` and ``docs/native.md`` for the honest scope.
"""

from __future__ import annotations

STAGE = "native compiler subset (i386 + 64-bit x86_64 ABI)"
IMPLEMENTED = (
    "MutyX source -> native i386 and x86_64 code generation",
    "Systems-specific checker and diagnostics",
    "two-pass x86 assembler and relocatable objects",
    "static linker with kernel/runtime objects",
    "unsafe blocks, pointers, alloc/free, volatile, port I/O",
    "GDT/PAE/page-table/far-jump long-mode entry",
    "REX.W 64-bit values, pointers and high (above 4 GiB) heap/stack",
    "ELF32 multiboot v1 image writer",
    "QEMU boot harness",
)
NOT_IMPLEMENTED = (
    "null-pointer literals/tests and guard pages",
    "interrupts, paging APIs, exceptions, devices",
    "custom bootloader and kernel services",
    "Systems Text values, structures, lists, imports",
    "Systems standard library",
    "Vareon",
)

__all__ = ["STAGE", "IMPLEMENTED", "NOT_IMPLEMENTED"]
