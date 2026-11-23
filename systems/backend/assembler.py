"""Two-pass 32-bit x86 assembler used by the Systems compiler.

The bootstrap encoder (`encoder.py`) is intentionally tiny and fixed-purpose.
This module is the next step: labels, forward references, a separate data
section, absolute and PC-relative relocations, and enough instructions to
compile integer MutyX tasks.

Register conventions used by the compiler are documented in
``systems/compiler/abi.py``; the assembler itself only encodes bytes.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

EAX, ECX, EDX, EBX, ESP, EBP, ESI, EDI = range(8)

#: REX prefix with the W bit set: 64-bit operand size in long mode.
REX_W = 0x48

ALU_ADD = 0
ALU_OR = 1
ALU_AND = 4
ALU_SUB = 5
ALU_XOR = 6
ALU_CMP = 7

#: x86 condition codes for ``setcc`` / ``jcc``.
CC = {
    "o": 0x0,
    "no": 0x1,
    "b": 0x2,
    "ae": 0x3,
    "e": 0x4,
    "z": 0x4,
    "ne": 0x5,
    "nz": 0x5,
    "be": 0x6,
    "a": 0x7,
    "s": 0x8,
    "ns": 0x9,
    "l": 0xC,
    "ge": 0xD,
    "le": 0xE,
    "g": 0xF,
}


class AssemblerError(Exception):
    """Raised for invalid encodings or unresolved labels."""


@dataclass(frozen=True)
class Relocation:
    """A reference the linker must resolve."""

    section: str  # "code" | "data"
    offset: int
    symbol: str
    addend: int = 0
    kind: str = "abs32"  # "abs32" | "rel32"


@dataclass(frozen=True)
class _Fixup:
    offset: int
    label: str
    addend: int
    kind: str  # "rel32" | "abs32"


class NativeAssembler:
    """Accumulates machine code and a data section."""

    def __init__(self) -> None:
        self._code = bytearray()
        self._data = bytearray()
        self._labels: dict[str, int] = {}
        self._data_labels: dict[str, int] = {}
        self._fixups: list[_Fixup] = []
        self._data_fixups: list[_Fixup] = []

    # -- layout --------------------------------------------------------
    @property
    def code(self) -> bytes:
        return bytes(self._code)

    @property
    def data(self) -> bytes:
        return bytes(self._data)

    @property
    def symbols(self) -> dict[str, int]:
        return dict(self._labels)

    @property
    def data_symbols(self) -> dict[str, int]:
        return dict(self._data_labels)

    def label(self, name: str) -> None:
        if name in self._labels:
            raise AssemblerError(f"code label '{name}' is defined twice")
        self._labels[name] = len(self._code)

    def data_label(self, name: str) -> None:
        if name in self._data_labels:
            raise AssemblerError(f"data label '{name}' is defined twice")
        self._data_labels[name] = len(self._data)

    def align_data(self, alignment: int = 8) -> None:
        if alignment <= 0 or alignment & (alignment - 1):
            raise AssemblerError("alignment must be a power of two")
        while len(self._data) % alignment:
            self._data.append(0)

    # -- raw bytes -----------------------------------------------------
    def emit(self, *chunks: bytes) -> None:
        for chunk in chunks:
            self._code += chunk

    def data_bytes(self, data: bytes) -> None:
        self._data += data

    def data_dword(self, value: int) -> None:
        self._data += struct.pack("<I", value & 0xFFFFFFFF)

    def data_qword(self, value: int) -> None:
        self._data += struct.pack("<Q", self._u64(value))

    def data_dword_label(self, label: str, addend: int = 0) -> None:
        offset = len(self._data)
        self._data += b"\x00\x00\x00\x00"
        self._data_fixups.append(_Fixup(offset, label, addend, "abs32"))

    # -- fixups --------------------------------------------------------
    def _rel32(self, label: str, addend: int = 0) -> None:
        offset = len(self._code)
        self._code += b"\x00\x00\x00\x00"
        self._fixups.append(_Fixup(offset, label, addend, "rel32"))

    def _abs32(self, label: str, addend: int = 0) -> None:
        offset = len(self._code)
        self._code += b"\x00\x00\x00\x00"
        self._fixups.append(_Fixup(offset, label, addend, "abs32"))

    def assemble_object(self) -> tuple[bytes, bytes, list[Relocation]]:
        """Return relocatable ``(code, data, relocations)`` at base zero.

        PC-relative references to labels in this object are resolved; every
        absolute reference (and any external PC-relative call) becomes a
        :class:`Relocation` for the linker.
        """
        code = bytearray(self._code)
        data = bytearray(self._data)
        relocations: list[Relocation] = []
        for fixup in self._fixups:
            if fixup.kind == "rel32" and fixup.label in self._labels:
                target = self._labels[fixup.label] + fixup.addend
                struct.pack_into("<i", code, fixup.offset, target - (fixup.offset + 4))
            else:
                relocations.append(
                    Relocation(
                        "code", fixup.offset, fixup.label, fixup.addend, fixup.kind
                    )
                )
        for fixup in self._data_fixups:
            relocations.append(
                Relocation("data", fixup.offset, fixup.label, fixup.addend, "abs32")
            )
        return bytes(code), bytes(data), relocations

    def assemble(self, code_base: int) -> tuple[bytes, bytes]:
        """Resolve labels; return ``(code, data)``."""
        data_base = code_base + len(self._code)

        def resolve(label: str, addend: int) -> int:
            if label in self._labels:
                return code_base + self._labels[label] + addend
            if label in self._data_labels:
                return data_base + self._data_labels[label] + addend
            raise AssemblerError(f"unresolved label '{label}'")

        code = bytearray(self._code)
        for fixup in self._fixups:
            target = resolve(fixup.label, fixup.addend)
            if fixup.kind == "rel32":
                value = target - (code_base + fixup.offset + 4)
                struct.pack_into("<i", code, fixup.offset, value)
            else:
                struct.pack_into("<I", code, fixup.offset, target)

        data = bytearray(self._data)
        for fixup in self._data_fixups:
            target = resolve(fixup.label, fixup.addend)
            struct.pack_into("<I", data, fixup.offset, target)
        return bytes(code), bytes(data)

    # -- encoders ------------------------------------------------------
    @staticmethod
    def _u8(value: int) -> int:
        if not -128 <= value <= 255:
            raise AssemblerError(f"value {value} does not fit in a byte")
        return value & 0xFF

    @staticmethod
    def _u32(value: int) -> int:
        if not -(2**31) <= value <= 0xFFFFFFFF:
            raise AssemblerError(f"value {value} does not fit in 32 bits")
        return value & 0xFFFFFFFF

    @staticmethod
    def _u64(value: int) -> int:
        if not -(2**63) <= value <= 2**64 - 1:
            raise AssemblerError(f"value {value} does not fit in 64 bits")
        return value & 0xFFFFFFFFFFFFFFFF

    @staticmethod
    def _rex(wide: bool) -> bytes:
        return bytes((REX_W,)) if wide else b""

    def _modrm_mem(self, reg: int, base: int, disp: int) -> bytes:
        if base == ESP:
            raise AssemblerError("ESP-relative addressing is not supported")
        if disp == 0 and base != EBP:
            mod, extra = 0, b""
        elif -128 <= disp <= 127:
            mod, extra = 1, bytes((disp & 0xFF,))
        else:
            mod, extra = 2, struct.pack("<i", disp)
        return bytes(((mod << 6) | (reg << 3) | base,)) + extra

    @staticmethod
    def _modrm_reg(reg: int, rm: int) -> bytes:
        return bytes((0xC0 | (reg << 3) | rm,))

    def _alu_rm_reg(
        self, opcode: int, reg: int, base: int, disp: int, wide: bool = False
    ) -> None:
        self._code += self._rex(wide) + bytes((opcode,)) + self._modrm_mem(reg, base, disp)

    def _alu_reg_rm(
        self, opcode: int, reg: int, base: int, disp: int, wide: bool = False
    ) -> None:
        self._code += self._rex(wide) + bytes((opcode,)) + self._modrm_mem(reg, base, disp)

    def _alu_reg_imm(
        self, ext: int, reg: int, value: int, wide: bool = False
    ) -> None:
        self._code += self._rex(wide) + bytes((0x81, 0xC0 | (ext << 3) | reg))
        self._code += struct.pack("<I", self._u32(value))

    def _mov_mem_imm32(
        self, base: int, disp: int, value: int, wide: bool = False
    ) -> None:
        self._code += self._rex(wide) + bytes((0xC7,)) + self._modrm_mem(0, base, disp)
        self._code += struct.pack("<I", self._u32(value))

    def _mov_mem_imm8(self, base: int, disp: int, value: int) -> None:
        self._code += bytes((0xC6,)) + self._modrm_mem(0, base, disp)
        self._code += bytes((self._u8(value),))

    # -- instructions --------------------------------------------------
    def push_reg(self, reg: int, wide: bool = False) -> None:
        # In long mode push/pop already move 8 bytes; the explicit REX.W prefix
        # makes the emitted form unambiguous to the disassembler.
        self._code += self._rex(wide)
        self._code.append(0x50 + reg)

    def pop_reg(self, reg: int, wide: bool = False) -> None:
        self._code += self._rex(wide)
        self._code.append(0x58 + reg)

    def mov_reg_imm(self, reg: int, value: int, wide: bool = False) -> None:
        if not wide:
            self._code.append(0xB8 + reg)
            self._code += struct.pack("<I", self._u32(value))
            return
        value = self._u64(value)
        if -(2**31) <= value <= 2**31 - 1:
            # LEA-less sign-extended imm32: 48 C7 /0 imm32.
            self._code += bytes((REX_W, 0xC7, 0xC0 | reg))
            self._code += struct.pack("<I", value & 0xFFFFFFFF)
        elif value <= 0xFFFFFFFF:
            # 32-bit move zero-extends into the 64-bit register.
            self._code.append(0xB8 + reg)
            self._code += struct.pack("<I", value)
        else:
            self._code += bytes((REX_W, 0xB8 + reg))
            self._code += struct.pack("<Q", value)

    def mov_reg_reg(self, dst: int, src: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x89, 0xC0 | (src << 3) | dst))

    def mov_reg_abs(self, reg: int, label: str, addend: int = 0) -> None:
        self._code.append(0xB8 + reg)
        self._abs32(label, addend)

    def mov_reg_local(self, dst: int, disp: int, wide: bool = False) -> None:
        self._alu_reg_rm(0x8B, dst, EBP, disp, wide)

    def mov_local_reg(self, disp: int, src: int, wide: bool = False) -> None:
        self._alu_rm_reg(0x89, src, EBP, disp, wide)

    def mov_reg_ptr(self, dst: int, base: int, wide: bool = False) -> None:
        self._alu_reg_rm(0x8B, dst, base, 0, wide)

    def mov_reg_ptr_disp(
        self, dst: int, base: int, disp: int, wide: bool = False
    ) -> None:
        self._alu_reg_rm(0x8B, dst, base, disp, wide)

    def mov_ptr_reg(self, base: int, src: int, wide: bool = False) -> None:
        self._alu_rm_reg(0x89, src, base, 0, wide)

    def mov_ptr_disp_reg(
        self, base: int, disp: int, src: int, wide: bool = False
    ) -> None:
        self._alu_rm_reg(0x89, src, base, disp, wide)

    def mov_ptr_disp_imm(
        self, base: int, disp: int, value: int, wide: bool = False
    ) -> None:
        self._mov_mem_imm32(base, disp, value, wide)

    def mov_byte_ptr_imm(self, base: int, disp: int, value: int) -> None:
        self._mov_mem_imm8(base, disp, value)

    def mov_byte_ptr_reg(self, base: int, disp: int, reg8: int) -> None:
        self._code += bytes((0x88,)) + self._modrm_mem(reg8, base, disp)

    def mov_reg_byte_ptr(self, dst: int, base: int, disp: int = 0) -> None:
        self._code += bytes((0x0F, 0xB6)) + self._modrm_mem(dst, base, disp)

    def movzx_eax_al(self) -> None:
        self._code += b"\x0F\xB6\xC0"

    def load_global(
        self, reg: int, label: str, addend: int = 0, wide: bool = False
    ) -> None:
        if wide:
            # In long mode mod=00 rm=101 is RIP-relative, so absolute data is
            # addressed with the SIB form [disp32] instead.
            self._code += bytes((REX_W, 0x8B, (reg << 3) | 0x04, 0x25))
        else:
            self._code += bytes((0x8B, (reg << 3) | 0x05))
        self._abs32(label, addend)

    def store_global(
        self, reg: int, label: str, addend: int = 0, wide: bool = False
    ) -> None:
        if wide:
            self._code += bytes((REX_W, 0x89, (reg << 3) | 0x04, 0x25))
        else:
            self._code += bytes((0x89, (reg << 3) | 0x05))
        self._abs32(label, addend)

    def add_reg_reg(self, dst: int, src: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x01, 0xC0 | (src << 3) | dst))

    def sub_reg_reg(self, dst: int, src: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x29, 0xC0 | (src << 3) | dst))

    def imul_reg_reg(self, dst: int, src: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x0F, 0xAF, 0xC0 | (dst << 3) | src))

    def and_reg_reg(self, dst: int, src: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x21, 0xC0 | (src << 3) | dst))

    def or_reg_reg(self, dst: int, src: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x09, 0xC0 | (src << 3) | dst))

    def xor_reg_reg(self, dst: int, src: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x31, 0xC0 | (src << 3) | dst))

    def cmp_reg_reg(self, left: int, right: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x39, 0xC0 | (right << 3) | left))

    def test_reg_reg(self, left: int, right: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0x85, 0xC0 | (right << 3) | left))

    def add_reg_imm(self, reg: int, value: int, wide: bool = False) -> None:
        self._alu_reg_imm(ALU_ADD, reg, value, wide)

    def sub_reg_imm(self, reg: int, value: int, wide: bool = False) -> None:
        self._alu_reg_imm(ALU_SUB, reg, value, wide)

    def and_reg_imm(self, reg: int, value: int, wide: bool = False) -> None:
        self._alu_reg_imm(ALU_AND, reg, value, wide)

    def or_reg_imm(self, reg: int, value: int, wide: bool = False) -> None:
        self._alu_reg_imm(ALU_OR, reg, value, wide)

    def mov_ax_imm(self, value: int) -> None:
        self._code += bytes((0x66, 0xB8)) + struct.pack("<H", value & 0xFFFF)

    def mov_seg_ax(self, segment: int) -> None:
        self._code += bytes((0x8E, 0xC0 | (segment << 3)))

    def store_abs(self, reg: int, address: int) -> None:
        self._code += bytes((0x89, (reg << 3) | 0x05))
        self._code += struct.pack("<I", self._u32(address))

    def store_abs_imm(self, address: int, value: int) -> None:
        self._code += b"\xC7\x05"
        self._code += struct.pack("<I", self._u32(address))
        self._code += struct.pack("<I", self._u32(value))

    # -- control registers / long mode ---------------------------------
    def mov_from_cr(self, reg: int, control: int) -> None:
        self._code += bytes((0x0F, 0x20, 0xC0 | (control << 3) | reg))

    def mov_to_cr(self, control: int, reg: int) -> None:
        self._code += bytes((0x0F, 0x22, 0xC0 | (control << 3) | reg))

    def rdmsr(self) -> None:
        self._code += b"\x0F\x32"

    def wrmsr(self) -> None:
        self._code += b"\x0F\x30"

    def lgdt_label(self, label: str) -> None:
        self._code += b"\x0F\x01\x15"
        self._abs32(label)

    def far_jmp(self, selector: int, label: str) -> None:
        self._code.append(0xEA)
        self._abs32(label)
        self._code += struct.pack("<H", selector & 0xFFFF)

    def cmp_reg_imm(self, reg: int, value: int, wide: bool = False) -> None:
        self._alu_reg_imm(ALU_CMP, reg, value, wide)

    def cmp_ptr_reg(
        self, base: int, disp: int, reg: int, wide: bool = False
    ) -> None:
        self._alu_rm_reg(0x39, reg, base, disp, wide)

    def neg_reg(self, reg: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0xF7, 0xD8 | reg))

    def cdq(self) -> None:
        self._code.append(0x99)

    def cqo(self) -> None:
        """Sign-extend RAX into RDX:RAX before a 64-bit signed divide."""
        self._code += bytes((REX_W, 0x99))

    def idiv_reg(self, reg: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0xF7, 0xF8 | reg))

    def div_reg(self, reg: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0xF7, 0xF0 | reg))

    def inc_reg(self, reg: int, wide: bool = False) -> None:
        # FF /0, valid in both 32-bit and 64-bit mode (0x40+rd is a REX prefix
        # in long mode, so the one-byte form is deliberately not used).
        self._code += self._rex(wide) + bytes((0xFF, 0xC0 | reg))

    def dec_reg(self, reg: int, wide: bool = False) -> None:
        self._code += self._rex(wide) + bytes((0xFF, 0xC8 | reg))

    def setcc_al(self, condition: str) -> None:
        try:
            cc = CC[condition]
        except KeyError:
            raise AssemblerError(f"unknown condition '{condition}'") from None
        self._code += bytes((0x0F, 0x90 + cc, 0xC0))

    def jmp_label(self, label: str) -> None:
        self._code.append(0xE9)
        self._rel32(label)

    def jcc_label(self, condition: str, label: str) -> None:
        try:
            cc = CC[condition]
        except KeyError:
            raise AssemblerError(f"unknown condition '{condition}'") from None
        self._code += bytes((0x0F, 0x80 + cc))
        self._rel32(label)

    def call_label(self, label: str) -> None:
        self._code.append(0xE8)
        self._rel32(label)

    def ret(self) -> None:
        self._code.append(0xC3)

    def cli(self) -> None:
        self._code.append(0xFA)

    def hlt(self) -> None:
        self._code.append(0xF4)

    def out_dx_al(self) -> None:
        self._code.append(0xEE)

    def out_imm8_al(self, port: int) -> None:
        self._code += bytes((0xE6, self._u8(port)))

    def in_al_dx(self) -> None:
        self._code.append(0xEC)
