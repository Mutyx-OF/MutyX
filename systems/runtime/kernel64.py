"""x86_64 kernel entry and runtime object.

The multiboot loader enters in 32-bit protected mode.  The long-mode transition
(GDT, PAE, page tables, far jump) comes from
`systems/runtime/longmode_entry.py` and is shared with the standalone demo, so
it exists in exactly one place.  After the transition this object runs 64-bit
code: it points ``RSP`` at the stack above 4 GiB, calls the compiled program's
``__script__`` using the 8-byte stack ABI and halts.

Unlike the i386 path, every value, pointer and frame slot here is 64-bit and
every operation on them is REX.W-prefixed.  The heap bump pointer and freelist
live in the high window (virtual 4 GiB), so allocation returns addresses that
cannot even be represented in 32 bits.
"""

from __future__ import annotations

from systems.backend.assembler import EAX, EBX, ECX, EDI, EDX, ESI, NativeAssembler
from systems.backend.linker import NativeObject, link_objects
from systems.target.x86_64 import HEAP64_BASE, HEAP64_LIMIT, STACK64_TOP

from .kernel import (
    HALT_MARKER,
    _emit_print_bool,
    _emit_print_number,
    _emit_print_text,
    _emit_strings,
)
from .longmode_entry import emit_gdt, emit_long_mode_entry, emit_long_mode_prologue


def build_kernel64_object() -> NativeObject:
    asm = NativeAssembler()

    asm.label("_start")
    emit_long_mode_entry(asm, "__entry64")

    # ---- 64-bit code -------------------------------------------------
    asm.label("__entry64")
    emit_long_mode_prologue(asm, STACK64_TOP)
    asm.call_label("__script__")
    asm.mov_reg_imm(EAX, HALT_MARKER)
    asm.out_imm8_al(0xE9)
    asm.cli()
    asm.label("__halt64")
    asm.hlt()
    asm.jmp_label("__halt64")

    _emit_print_number(asm, wide=True)
    _emit_print_text(asm, wide=True)
    _emit_print_bool(asm, wide=True)
    _emit_allocator64(asm)
    # 24 bytes hold every 64-bit magnitude and sign; the spare 8 keep the
    # buffer end inside the buffer so the listing does not label it with the
    # next data symbol.
    _emit_strings(asm, number_buffer=32)
    _emit_heap_data64(asm)
    emit_gdt(asm)

    code, data, relocations = asm.assemble_object()
    return NativeObject(
        name="kernel64",
        code=code,
        data=data,
        code_symbols=asm.symbols,
        data_symbols=asm.data_symbols,
        relocations=relocations,
    )


def _emit_allocator64(asm: NativeAssembler) -> None:
    """First-fit allocator over 64-bit pointers and 16-byte headers.

    Header layout: ``[0]`` block size including the header, ``[8]`` next free
    block.  The payload starts at ``header + 16`` and is 16-byte aligned.
    New blocks come from ``__heap64_ptr`` and stop at ``__heap64_limit``; a
    refused allocation leaves the bump pointer untouched and returns 0.
    """
    asm.label("__rt_alloc")
    asm.push_reg(EBX, True)
    asm.push_reg(ESI, True)
    asm.push_reg(EDI, True)
    asm.add_reg_imm(EAX, 15, True)
    asm.and_reg_imm(EAX, -16, True)
    asm.add_reg_imm(EAX, 16, True)
    asm.mov_reg_reg(ECX, EAX, True)
    asm.load_global(ESI, "__heap64_free_head", wide=True)
    asm.xor_reg_reg(EDI, EDI, True)
    loop = "__ra64_loop"
    found = "__ra64_found"
    bump = "__ra64_bump"
    unlink = "__ra64_unlink"
    exhausted = "__ra64_exhausted"
    done = "__ra64_return"
    asm.label(loop)
    asm.test_reg_reg(ESI, ESI, True)
    asm.jcc_label("z", bump)
    asm.cmp_ptr_reg(ESI, 0, ECX, True)
    asm.jcc_label("ae", found)
    asm.mov_reg_reg(EDI, ESI, True)
    asm.mov_reg_ptr_disp(ESI, ESI, 8, True)
    asm.jmp_label(loop)
    asm.label(found)
    asm.mov_reg_ptr_disp(EDX, ESI, 8, True)
    asm.test_reg_reg(EDI, EDI, True)
    asm.jcc_label("nz", unlink)
    asm.store_global(EDX, "__heap64_free_head", wide=True)
    asm.jmp_label(done)
    asm.label(unlink)
    asm.mov_ptr_disp_reg(EDI, 8, EDX, True)
    asm.label(done)
    asm.mov_reg_reg(EAX, ESI, True)
    asm.add_reg_imm(EAX, 16, True)
    asm.pop_reg(EDI, True)
    asm.pop_reg(ESI, True)
    asm.pop_reg(EBX, True)
    asm.ret()
    asm.label(bump)
    asm.mov_reg_reg(ECX, EAX, True)
    asm.load_global(EAX, "__heap64_ptr", wide=True)
    asm.mov_reg_reg(EDX, EAX, True)
    asm.add_reg_reg(EDX, ECX, True)
    asm.load_global(EBX, "__heap64_limit", wide=True)
    asm.cmp_reg_reg(EDX, EBX, True)
    asm.jcc_label("a", exhausted)
    asm.store_global(EDX, "__heap64_ptr", wide=True)
    asm.mov_ptr_reg(EAX, ECX, True)
    asm.mov_ptr_disp_imm(EAX, 8, 0, True)
    asm.add_reg_imm(EAX, 16, True)
    asm.pop_reg(EDI, True)
    asm.pop_reg(ESI, True)
    asm.pop_reg(EBX, True)
    asm.ret()
    asm.label(exhausted)
    asm.xor_reg_reg(EAX, EAX, True)
    asm.pop_reg(EDI, True)
    asm.pop_reg(ESI, True)
    asm.pop_reg(EBX, True)
    asm.ret()

    asm.label("__rt_free")
    free_done = "__rf64_done"
    asm.test_reg_reg(EAX, EAX, True)
    asm.jcc_label("z", free_done)
    asm.sub_reg_imm(EAX, 16, True)
    asm.load_global(ECX, "__heap64_free_head", wide=True)
    asm.mov_ptr_disp_reg(EAX, 8, ECX, True)
    asm.store_global(EAX, "__heap64_free_head", wide=True)
    asm.label(free_done)
    asm.ret()


def _emit_heap_data64(asm: NativeAssembler) -> None:
    asm.data_label("__heap64_free_head")
    asm.data_qword(0)
    asm.data_label("__heap64_ptr")
    asm.data_qword(HEAP64_BASE)
    asm.data_label("__heap64_limit")
    asm.data_qword(HEAP64_LIMIT)


def build_kernel64_image(program_object=None) -> bytes:
    objects = [build_kernel64_object()]
    if program_object is not None:
        objects.append(program_object)
    return link_objects(objects).image()
