"""Freestanding kernel-entry and runtime object.

This object owns:

* the multiboot entry ``_start`` (stack setup, call into compiled code, halt),
* the debug-console runtime (print number/text/boolean),
* the first-fit allocator and its bookkeeping data.

Compiled programs are separate objects that call these symbols.  The linker
places this object first so ``_start`` is the ELF entry point, and defines
``__heap_start`` after all data sections.
"""

from __future__ import annotations

from systems.backend.assembler import (
    EAX,
    EBP,
    EBX,
    ECX,
    EDI,
    EDX,
    ESI,
    ESP,
    NativeAssembler,
)
from systems.backend.linker import NativeObject
from systems.target.x86_64 import STACK_TOP

HALT_MARKER = 0x04


def build_kernel_object() -> NativeObject:
    asm = NativeAssembler()

    # entry
    asm.label("_start")
    asm.mov_reg_imm(ESP, STACK_TOP)
    asm.call_label("__script__")
    asm.mov_reg_imm(EAX, HALT_MARKER)
    asm.out_imm8_al(0xE9)
    asm.cli()
    asm.label("__halt_loop")
    asm.hlt()
    asm.jmp_label("__halt_loop")

    _emit_print_number(asm)
    _emit_print_text(asm)
    _emit_print_bool(asm)
    _emit_allocator(asm)
    _emit_data(asm)

    code, data, relocations = asm.assemble_object()
    return NativeObject(
        name="kernel",
        code=code,
        data=data,
        code_symbols=asm.symbols,
        data_symbols=asm.data_symbols,
        relocations=relocations,
    )


def _emit_print_number(asm: NativeAssembler, wide: bool = False) -> None:
    """Print the unsigned/signed magnitude in ``eax``/``rax``.

    The 64-bit variant divides ``rdx:rax`` by ten with ``div rcx`` after a
    zeroed ``rdx`` and needs a 24-byte buffer (20 digits, a sign and a spare).
    """
    width = 24 if wide else 12
    asm.label("__rt_print_number")
    asm.push_reg(EBX, wide)
    asm.push_reg(ESI, wide)
    asm.push_reg(EDI, wide)
    asm.test_reg_reg(EAX, EAX, wide)
    positive = "__pn_positive"
    convert = "__pn_convert"
    print_loop = "__pn_loop"
    done = "__pn_done"
    asm.jcc_label("ns", positive)
    asm.push_reg(EAX, wide)
    asm.mov_reg_imm(EAX, ord("-"))
    asm.out_imm8_al(0xE9)
    asm.pop_reg(EAX, wide)
    asm.neg_reg(EAX, wide)
    asm.label(positive)
    asm.mov_reg_reg(EBX, EAX, wide)
    asm.mov_reg_abs(ESI, "__num_buffer", width)
    asm.test_reg_reg(EBX, EBX, wide)
    asm.jcc_label("nz", convert)
    asm.dec_reg(ESI, wide)
    asm.mov_byte_ptr_imm(ESI, 0, ord("0"))
    asm.jmp_label(print_loop)
    asm.label(convert)
    asm.mov_reg_reg(EAX, EBX, wide)
    asm.xor_reg_reg(EDX, EDX, wide)
    asm.mov_reg_imm(ECX, 10, wide)
    asm.div_reg(ECX, wide)
    asm.add_reg_imm(EDX, ord("0"), wide)
    asm.dec_reg(ESI, wide)
    asm.mov_byte_ptr_reg(ESI, 0, EDX)
    asm.mov_reg_reg(EBX, EAX, wide)
    asm.test_reg_reg(EBX, EBX, wide)
    asm.jcc_label("nz", convert)
    asm.label(print_loop)
    asm.mov_reg_abs(EDI, "__num_buffer", width)
    asm.label("__pn_chars")
    asm.cmp_reg_reg(ESI, EDI, wide)
    asm.jcc_label("ae", done)
    asm.mov_reg_byte_ptr(EAX, ESI)
    asm.out_imm8_al(0xE9)
    asm.inc_reg(ESI, wide)
    asm.jmp_label("__pn_chars")
    asm.label(done)
    asm.mov_reg_imm(EAX, 10)
    asm.out_imm8_al(0xE9)
    asm.pop_reg(EDI, wide)
    asm.pop_reg(ESI, wide)
    asm.pop_reg(EBX, wide)
    asm.ret()


def _emit_print_text(asm: NativeAssembler, wide: bool = False) -> None:
    asm.label("__rt_print_text")
    asm.push_reg(ESI, wide)
    asm.mov_reg_reg(ESI, EAX, wide)
    loop = "__pt_loop"
    done = "__pt_done"
    asm.label(loop)
    asm.mov_reg_byte_ptr(EAX, ESI)
    asm.test_reg_reg(EAX, EAX, wide)
    asm.jcc_label("z", done)
    asm.out_imm8_al(0xE9)
    asm.inc_reg(ESI, wide)
    asm.jmp_label(loop)
    asm.label(done)
    asm.mov_reg_imm(EAX, 10)
    asm.out_imm8_al(0xE9)
    asm.pop_reg(ESI, wide)
    asm.ret()


def _emit_print_bool(asm: NativeAssembler, wide: bool = False) -> None:
    asm.label("__rt_print_bool")
    false = "__pb_false"
    asm.test_reg_reg(EAX, EAX, wide)
    asm.jcc_label("z", false)
    asm.mov_reg_abs(EAX, "__str_true")
    asm.call_label("__rt_print_text")
    asm.ret()
    asm.label(false)
    asm.mov_reg_abs(EAX, "__str_false")
    asm.call_label("__rt_print_text")
    asm.ret()


def _emit_allocator(asm: NativeAssembler) -> None:
    asm.label("__rt_alloc")
    asm.push_reg(EBX)
    asm.push_reg(ESI)
    asm.push_reg(EDI)
    asm.add_reg_imm(EAX, 7)
    asm.and_reg_imm(EAX, -8)
    asm.add_reg_imm(EAX, 8)
    asm.mov_reg_reg(ECX, EAX)
    asm.load_global(ESI, "__free_head")
    asm.xor_reg_reg(EDI, EDI)
    loop = "__ra_loop"
    found = "__ra_found"
    bump = "__ra_bump"
    unlink = "__ra_unlink"
    exhausted = "__ra_exhausted"
    done = "__ra_return"
    asm.label(loop)
    asm.test_reg_reg(ESI, ESI)
    asm.jcc_label("z", bump)
    asm.cmp_ptr_reg(ESI, 0, ECX)
    asm.jcc_label("ae", found)
    asm.mov_reg_reg(EDI, ESI)
    asm.mov_reg_ptr_disp(ESI, ESI, 4)
    asm.jmp_label(loop)
    asm.label(found)
    asm.mov_reg_ptr_disp(EDX, ESI, 4)
    asm.test_reg_reg(EDI, EDI)
    asm.jcc_label("nz", unlink)
    asm.store_global(EDX, "__free_head")
    asm.jmp_label(done)
    asm.label(unlink)
    asm.mov_ptr_disp_reg(EDI, 4, EDX)
    asm.label(done)
    asm.mov_reg_reg(EAX, ESI)
    asm.add_reg_imm(EAX, 8)
    asm.pop_reg(EDI)
    asm.pop_reg(ESI)
    asm.pop_reg(EBX)
    asm.ret()
    asm.label(bump)
    asm.mov_reg_reg(ECX, EAX)
    asm.load_global(EAX, "__heap_ptr")
    asm.mov_reg_reg(EDX, EAX)
    asm.add_reg_reg(EDX, ECX)
    # The heap stops at __heap_end (the stack bottom): refuse the allocation
    # instead of growing into the stack or the long-mode page tables.
    asm.load_global(EBX, "__heap_limit")
    asm.cmp_reg_reg(EDX, EBX)
    asm.jcc_label("a", exhausted)
    asm.store_global(EDX, "__heap_ptr")
    asm.mov_ptr_reg(EAX, ECX)
    asm.mov_ptr_disp_imm(EAX, 4, 0)
    asm.add_reg_imm(EAX, 8)
    asm.pop_reg(EDI)
    asm.pop_reg(ESI)
    asm.pop_reg(EBX)
    asm.ret()
    asm.label(exhausted)
    # Out of heap: return a null Pointer and leave __heap_ptr untouched.
    asm.xor_reg_reg(EAX, EAX)
    asm.pop_reg(EDI)
    asm.pop_reg(ESI)
    asm.pop_reg(EBX)
    asm.ret()

    asm.label("__rt_free")
    free_done = "__rf_done"
    asm.test_reg_reg(EAX, EAX)
    asm.jcc_label("z", free_done)
    asm.sub_reg_imm(EAX, 8)
    asm.load_global(ECX, "__free_head")
    asm.mov_ptr_disp_reg(EAX, 4, ECX)
    asm.store_global(EAX, "__free_head")
    asm.label(free_done)
    asm.ret()


def _emit_strings(asm: NativeAssembler, number_buffer: int = 12) -> None:
    asm.data_label("__str_true")
    asm.data_bytes(b"true\x00")
    asm.data_label("__str_false")
    asm.data_bytes(b"false\x00")
    asm.data_label("__num_buffer")
    asm.data_bytes(b"\x00" * number_buffer)


def _emit_heap_data(asm: NativeAssembler) -> None:
    asm.data_label("__free_head")
    asm.data_dword(0)
    asm.data_label("__heap_ptr")
    asm.data_dword_label("__heap_start")
    asm.data_label("__heap_limit")
    asm.data_dword_label("__heap_end")


def _emit_data(asm: NativeAssembler) -> None:
    _emit_strings(asm)
    _emit_heap_data(asm)
