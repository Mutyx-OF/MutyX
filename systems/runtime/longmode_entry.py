"""Shared 32-bit -> 64-bit long-mode setup.

Both the standalone entry proof (`longmode.py`) and the 64-bit kernel object
(`kernel64.py`) start in 32-bit protected mode and need exactly the same
machine setup before any 64-bit instruction can run.  This module owns that
setup once:

1. :func:`emit_gdt` writes the GDT and the ``GDTR`` operand pointing at it.
2. :func:`emit_long_mode_entry` installs that GDT, enables ``CR4.PAE`` and
   ``EFER.LME``, builds identity page tables, enables paging and far-jumps to
   the 64-bit entry label.
3. :func:`emit_long_mode_prologue` runs at the start of that 64-bit code: it
   loads the flat data segments and points ``RSP`` at the stack top.

The identity map covers the first 4 MiB with two 2 MiB pages, which is where
the image, the i386 stack and the page tables live.  A second PDPT entry maps
virtual 4 GiB..4 GiB+16 MiB onto physical 4 MiB..20 MiB with eight 2 MiB
pages: that high window backs the 64-bit heap and stack, so their addresses
are genuinely above 32 bits.  The memory map in `systems/target/x86_64.py`
keeps the i386 heap below its stack and the page tables above it.
"""

from __future__ import annotations

import struct

from systems.backend.assembler import EAX, ECX, ESP, NativeAssembler
from systems.target.x86_64 import (
    GDT_64_CODE,
    GDT_FLAT_DATA,
    HIGH_PHYS_BASE,
    HIGH_VIRT_BASE,
    HIGH_WINDOW,
    PAGE_TABLE_PD,
    PAGE_TABLE_PD_HIGH,
    PAGE_TABLE_PDPT,
    PAGE_TABLE_PML4,
    STACK_TOP,
)

#: PDPT slot that covers virtual 4 GiB (each PDPT entry spans 1 GiB).
HIGH_PDPT_INDEX = (HIGH_VIRT_BASE >> 30) & 0x1FF
#: Number of 2 MiB pages the high window needs.
HIGH_PAGE_COUNT = HIGH_WINDOW // 0x200000
HIGH_PAGE_SIZE = 0x200000

#: Selector of the 64-bit code descriptor (GDT entry 1).
CODE_SELECTOR = 0x08
#: Selector of the flat data descriptor (GDT entry 2).
DATA_SELECTOR = 0x10
#: Selector indices used with ``mov segment, ax``: ES, SS, DS.
SEGMENT_DS = 3
SEGMENT_ES = 0
SEGMENT_SS = 2


def emit_gdt(asm: NativeAssembler) -> None:
    """Emit the GDT descriptors and the ``GDTR`` operand into the data section."""
    asm.data_label("__gdt")
    asm.data_bytes(b"\x00" * 8)  # null descriptor
    asm.data_bytes(struct.pack("<Q", GDT_64_CODE))  # 64-bit code (L=1, D=0)
    asm.data_bytes(struct.pack("<Q", GDT_FLAT_DATA))  # flat data
    asm.data_label("__gdtr")
    asm.data_bytes(struct.pack("<H", 3 * 8 - 1))
    asm.data_dword_label("__gdt")


def emit_long_mode_entry(
    asm: NativeAssembler, entry_label: str = "__entry64"
) -> None:
    """Emit the 32-bit setup that switches the CPU into 64-bit long mode.

    Must be emitted while still in 32-bit code.  Control continues at
    ``entry_label``, which must be emitted after this function and must start
    with :func:`emit_long_mode_prologue`.
    """
    asm.cli()
    asm.lgdt_label("__gdtr")

    # CR4.PAE
    asm.mov_from_cr(EAX, 4)
    asm.or_reg_imm(EAX, 0x20)
    asm.mov_to_cr(4, EAX)

    # EFER.LME
    asm.mov_reg_imm(ECX, 0xC0000080)
    asm.rdmsr()
    asm.or_reg_imm(EAX, 0x100)
    asm.wrmsr()

    # Identity map 0..4 MiB with two 2 MiB pages.
    asm.mov_reg_imm(EAX, PAGE_TABLE_PDPT | 0x003)
    asm.store_abs(EAX, PAGE_TABLE_PML4)
    asm.mov_reg_imm(EAX, PAGE_TABLE_PD | 0x003)
    asm.store_abs(EAX, PAGE_TABLE_PDPT)
    asm.mov_reg_imm(EAX, 0x00000083)  # present, writable, 2 MiB page, address 0
    asm.store_abs(EAX, PAGE_TABLE_PD)
    asm.mov_reg_imm(EAX, 0x00200083)  # present, writable, 2 MiB page at 2 MiB
    asm.store_abs(EAX, PAGE_TABLE_PD + 8)

    # High virtual window: 4 GiB..4 GiB+16 MiB -> physical 4 MiB..20 MiB.
    asm.mov_reg_imm(EAX, PAGE_TABLE_PD_HIGH | 0x003)
    asm.store_abs(EAX, PAGE_TABLE_PDPT + HIGH_PDPT_INDEX * 8)
    for index in range(HIGH_PAGE_COUNT):
        address = HIGH_PHYS_BASE + index * HIGH_PAGE_SIZE
        asm.mov_reg_imm(EAX, address | 0x83)  # present, writable, 2 MiB page
        asm.store_abs(EAX, PAGE_TABLE_PD_HIGH + index * 8)

    # CR3 + paging
    asm.mov_reg_imm(EAX, PAGE_TABLE_PML4)
    asm.mov_to_cr(3, EAX)
    asm.mov_from_cr(EAX, 0)
    asm.or_reg_imm(EAX, 0x80000001)  # CR0.PG | CR0.PE
    asm.mov_to_cr(0, EAX)

    # The far jump loads CS with the 64-bit descriptor: long mode starts here.
    asm.far_jmp(CODE_SELECTOR, entry_label)


def emit_long_mode_prologue(asm: NativeAssembler, stack_top: int = STACK_TOP) -> None:
    """Emit the 64-bit register setup that follows the far jump.

    ``stack_top`` defaults to the i386 stack so the standalone demo keeps its
    layout; the 64-bit kernel passes the high-window stack top, which needs a
    64-bit ``mov``.
    """
    asm.mov_ax_imm(DATA_SELECTOR)
    asm.mov_seg_ax(SEGMENT_DS)
    asm.mov_seg_ax(SEGMENT_ES)
    asm.mov_seg_ax(SEGMENT_SS)
    asm.mov_reg_imm(ESP, stack_top, wide=True)
