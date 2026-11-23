"""Standalone upgrade-direction: 32-bit -> 64-bit long-mode entry proof.

The multiboot loader enters in 32-bit protected mode.  The machine setup
(GDT, PAE, identity page tables, far jump) lives in
`systems/runtime/longmode_entry.py` and is shared with the 64-bit kernel
object in `kernel64.py`; this module only adds the 64-bit code that proves the
transition happened: it prints a banner to the QEMU debug console and halts.

This is the image built by `native demo64`.
"""

from __future__ import annotations

from systems.backend.assembler import EAX, NativeAssembler
from systems.backend.linker import NativeObject, link_objects
from systems.target.x86_64 import STACK_TOP

from .longmode_entry import emit_gdt, emit_long_mode_entry, emit_long_mode_prologue

BANNER = "MUTYX 64-BIT LONG MODE\n"


def build_longmode_object() -> NativeObject:
    asm = NativeAssembler()

    asm.label("_start")
    emit_long_mode_entry(asm, "__entry64")

    # ---- 64-bit code -------------------------------------------------
    asm.label("__entry64")
    emit_long_mode_prologue(asm, STACK_TOP)
    for character in BANNER:
        asm.mov_reg_imm(EAX, ord(character))
        asm.out_imm8_al(0xE9)
    asm.cli()
    asm.label("__longmode_halt")
    asm.hlt()
    asm.jmp_label("__longmode_halt")

    emit_gdt(asm)
    code, data, relocations = asm.assemble_object()
    return NativeObject(
        name="longmode",
        code=code,
        data=data,
        code_symbols=asm.symbols,
        data_symbols=asm.data_symbols,
        relocations=relocations,
    )


def build_longmode_image() -> bytes:
    return link_objects([build_longmode_object()]).image()
