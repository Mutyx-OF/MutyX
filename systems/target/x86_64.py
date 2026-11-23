"""x86_64 target constants for the Systems bootstrap.

Every image is a 32-bit protected-mode multiboot v1 executable, because
QEMU's ``-kernel`` multiboot loader enters it directly without a bootloader of
our own.  The i386 target stays there; the x86_64 target switches to long mode
and runs 64-bit code with its heap and stack in the high window.  This module
is deliberately the single place where those target assumptions live.

ABI assumptions for the bootstrap (documented, not guessed):

* The boot environment is the state multiboot v1 guarantees: 32-bit protected
  mode, interrupts disabled, flat 32-bit code/data segments, paging off
  (``CR0.PG = 0``).  QEMU sets those up for ``-kernel`` multiboot images.
* The compiled kernel/program   path uses a documented i386 ABI (``systems/compiler/abi.py``) or the 64-bit
  variant: 8-byte values and frames, a stack above 4 GiB and an allocator that
  bumps through the high virtual window.  The 32-bit path keeps its stack at
  ``0x00200000`` and an allocator that grows from ``__heap_start`` but never
  past ``__heap_end`` (the stack bottom), so it cannot overwrite the stack or
  the page tables.
* Output goes to the QEMU debug console on port ``0xE9``.  Real VGA/serial
  drivers and interrupt handling come later.
"""

from __future__ import annotations

# -- multiboot v1 ---------------------------------------------------------
MULTIBOOT_MAGIC = 0x1BADB002
MULTIBOOT_FLAGS = 0x00000000
MULTIBOOT_CHECKSUM = (-(MULTIBOOT_MAGIC + MULTIBOOT_FLAGS)) & 0xFFFFFFFF
MULTIBOOT_HEADER_SIZE = 12
MULTIBOOT_SEARCH_LIMIT = 8192

# -- image layout ---------------------------------------------------------
LOAD_ADDRESS = 0x00100000          # 1 MiB, the conventional multiboot load base
FILE_OFFSET = 0x1000               # segment file offset (page aligned)
PAGE_SIZE = 0x1000
CODE_OFFSET = 16                   # multiboot header (12 bytes) + 4 pad

# -- ELF32 ----------------------------------------------------------------
ELF_CLASS_32 = 1
ELF_DATA_LITTLE_ENDIAN = 1
ELF_VERSION_CURRENT = 1
ELF_TYPE_EXEC = 2
ELF_MACHINE_386 = 3
ELF_HEADER_SIZE = 52
PROGRAM_HEADER_SIZE = 32
PT_LOAD = 1
PF_X = 0x1
PF_R = 0x4
SEGMENT_FLAGS = PF_R | PF_X

# -- runtime memory map ---------------------------------------------------
# Every native program is laid out inside the first 4 MiB, which is what the
# long-mode entry identity-maps:
#
#   0x00100000  loaded image (code, data, then the heap)
#   0x001F0000  __heap_end: first byte the allocator may not use
#   0x00200000  stack top (grows down, 64 KiB reserved)
#   0x00300000  long-mode page tables (PML4, PDPT, PD) - one page each
#
# The heap limit is the stack bottom, so a failed allocation can never reach
# the stack; the page tables sit above the stack, outside the heap entirely.
STACK_TOP = 0x00200000             # initial RSP/ESP, stack grows downwards
STACK_RESERVE = 0x00010000         # 64 KiB reserved below the stack top
HEAP_END = STACK_TOP - STACK_RESERVE  # exclusive heap limit (__heap_end)
PAGE_TABLE_PML4 = 0x00300000
PAGE_TABLE_PDPT = 0x00301000
PAGE_TABLE_PD = 0x00302000
PAGE_TABLE_PD_HIGH = 0x00303000    # second PD: the 64-bit high window
IDENTITY_LIMIT = 0x00400000        # 0..4 MiB identity mapped by the entry

# -- 64-bit high virtual window -------------------------------------------
# The 64-bit ABI keeps the image in the low identity map (its code uses
# absolute 32-bit addresses) but puts the heap and the stack above 4 GiB.
# Virtual 4 GiB..4 GiB+16 MiB maps physical 4 MiB..20 MiB with eight 2 MiB
# pages in PAGE_TABLE_PD_HIGH, so allocation and stack traffic genuinely use
# 64-bit addresses while the machine has only 128 MiB of RAM.
HIGH_VIRT_BASE = 0x0000000100000000  # 4 GiB: first byte of the high window
HIGH_PHYS_BASE = 0x00400000          # 4 MiB: physical backing of that window
HIGH_WINDOW = 0x01000000             # 16 MiB mapped by the window
STACK64_TOP = HIGH_VIRT_BASE + HIGH_WINDOW
STACK64_RESERVE = 0x00010000         # 64 KiB reserved below the 64-bit stack top
HEAP64_BASE = HIGH_VIRT_BASE         # first byte the 64-bit allocator may use
HEAP64_LIMIT = STACK64_TOP - STACK64_RESERVE  # exclusive heap limit

# -- long-mode descriptors ------------------------------------------------
# 64-bit code: present, DPL0, code, long mode (L=1, D=0), granularity 4 KiB.
GDT_64_CODE = 0x00AF9A000000FFFF
# Flat 32/64-bit data: present, DPL0, writable, granularity 4 KiB.
GDT_FLAT_DATA = 0x00CF92000000FFFF

# -- devices --------------------------------------------------------------
DEBUG_PORT = 0xE9
