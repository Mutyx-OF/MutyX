"""Disassembler for the instruction subset the Systems encoder emits.

`systems.backend.assembler` writes x86 machine code by hand, one ModR/M byte
at a time.  Without a decoder, a wrong byte can only be diagnosed from a QEMU
triple fault, which says nothing about which instruction was wrong.  This
module reads that machine code back so it can be inspected directly.

The decoder covers exactly the encodings in the assembler's repertoire (plus
the ``db`` fallback for anything else), which is deliberate: it is a tool for
this toolchain, not a general-purpose x86 disassembler.  Anything it does not
recognise is printed as one ``db 0xNN`` byte and decoding continues, so a
listing always accounts for every byte of the input.

Operands use Intel syntax with an explicit "size from context" style: the
encoder never emits instruction forms whose operand width is ambiguous, so
``mov eax, 0x00100010`` and ``mov [esi], 0x30`` are unambiguous.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

#: 32-bit general-purpose register names by encoding number.
REG32 = ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi")
#: 64-bit general-purpose register names by encoding number.
REG64 = ("rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi")
#: 16-bit general-purpose register names by encoding number.
REG16 = ("ax", "cx", "dx", "bx", "sp", "bp", "si", "di")
#: 8-bit general-purpose register names by encoding number.
REG8 = ("al", "cl", "dl", "bl", "ah", "ch", "dh", "bh")
#: Segment register names by encoding number.
SEGMENTS = ("es", "cs", "ss", "ds", "fs", "gs")

#: Condition-code names, matching ``assembler.CC``.
CONDITION_NAMES = (
    "o",
    "no",
    "b",
    "ae",
    "e",
    "ne",
    "be",
    "a",
    "s",
    "ns",
    "p",
    "np",
    "l",
    "ge",
    "le",
    "g",
)

#: ``/digit`` names for the 0x81 immediate group.
IMMEDIATE_GROUP = {0: "add", 1: "or", 2: "adc", 3: "sbb", 4: "and", 5: "sub", 6: "xor", 7: "cmp"}

#: Opcodes that encode ``<name> r/m32, r32`` directly.
RM_REG_GROUP = {
    0x01: "add",
    0x09: "or",
    0x21: "and",
    0x29: "sub",
    0x31: "xor",
    0x39: "cmp",
    0x85: "test",
}

#: ``/digit`` names for the 0xF7 group.
F7_GROUP = {3: "neg", 6: "div", 7: "idiv"}
#: ``/digit`` names for the 0xFF group.
FF_GROUP = {0: "inc", 1: "dec"}


class DecodeError(Exception):
    """The bytes at an offset are not an encoding this decoder knows."""


@dataclass(frozen=True)
class Instruction:
    """One decoded instruction.

    ``offset`` is the byte offset inside the decoded buffer, ``raw`` its exact
    bytes, ``text`` the mnemonic and operands.  ``target`` is the absolute
    destination of a relative branch when ``base`` was supplied, and
    ``references`` holds absolute addresses appearing as operands (used to
    annotate data symbols in a listing).
    """

    offset: int
    raw: bytes
    text: str
    target: int | None = None
    references: tuple[int, ...] = ()
    known: bool = True

    @property
    def length(self) -> int:
        return len(self.raw)



@dataclass(frozen=True)
class _Rm:
    """A decoded ModR/M operand pair."""

    reg: int
    rm: int
    text: str
    length: int
    register_direct: bool
    absolute: int | None


def _memory_text(base: str, displacement: int) -> str:
    if displacement == 0:
        return f"[{base}]"
    if displacement > 0:
        return f"[{base}+0x{displacement:X}]"
    return f"[{base}-0x{-displacement:X}]"


def _decode_modrm(code: bytes, at: int, byte_sized: bool, wide: bool = False) -> _Rm:
    if at >= len(code):
        raise DecodeError("instruction is truncated")
    modrm = code[at]
    mod = modrm >> 6
    reg = (modrm >> 3) & 7
    rm = modrm & 7
    wide_names = REG64 if wide else REG32
    names = REG8 if byte_sized else wide_names
    if mod == 3:
        return _Rm(reg, rm, names[rm], 1, True, None)
    if rm == 4:
        # Only `[disp32]` (SIB with no base and no index) is emitted in 64-bit
        # code; mod=00 rm=101 would be RIP-relative there, so absolute data
        # access uses this SIB form instead.
        if not wide:
            raise DecodeError("SIB addressing is outside the encoder's subset")
        if at + 6 > len(code):
            raise DecodeError("instruction is truncated")
        sib = code[at + 1]
        if mod != 0 or (sib & 0x07) != 5 or ((sib >> 3) & 0x07) != 4:
            raise DecodeError("only absolute SIB addressing is emitted")
        absolute = int.from_bytes(code[at + 2 : at + 6], "little")
        return _Rm(reg, rm, f"[0x{absolute:08X}]", 6, False, absolute)
    base = wide_names[rm]
    if mod == 0 and rm == 5:
        if wide:
            raise DecodeError("RIP-relative addressing is not emitted")
        if at + 5 > len(code):
            raise DecodeError("instruction is truncated")
        absolute = int.from_bytes(code[at + 1 : at + 5], "little")
        return _Rm(reg, rm, f"[0x{absolute:08X}]", 5, False, absolute)
    if mod == 0:
        return _Rm(reg, rm, f"[{base}]", 1, False, None)
    if mod == 1:
        if at + 2 > len(code):
            raise DecodeError("instruction is truncated")
        displacement = struct.unpack_from("<b", code, at + 1)[0]
        return _Rm(reg, rm, _memory_text(base, displacement), 2, False, None)
    if at + 5 > len(code):
        raise DecodeError("instruction is truncated")
    displacement = struct.unpack_from("<i", code, at + 1)[0]
    return _Rm(reg, rm, _memory_text(base, displacement), 5, False, None)


def _slice(code: bytes, start: int, length: int) -> bytes:
    if start + length > len(code):
        raise DecodeError("instruction is truncated")
    return code[start : start + length]


def _signed(value: int, size: int) -> int:
    sign_bit = 1 << (size * 8 - 1)
    return value - (1 << (size * 8)) if value & sign_bit else value


def _references(*candidates: int | None) -> tuple[int, ...]:
    return tuple(value for value in candidates if value is not None)


def decode_one(code: bytes, offset: int = 0, base: int = 0) -> Instruction:
    """Decode the instruction at ``offset``.

    ``base`` is the address the first byte maps to, used to turn relative
    branch displacements into absolute targets.  ``0x48`` selects the REX.W
    (64-bit operand) forms; the prefix stays part of ``raw``.
    """
    if not 0 <= offset < len(code):
        raise DecodeError("offset is outside the buffer")
    start = offset
    if 0x40 <= code[offset] <= 0x4F:
        if code[offset] != 0x48:
            raise DecodeError("only the REX.W prefix (0x48) is emitted")
        offset += 1
        if offset >= len(code):
            raise DecodeError("instruction is truncated")
        body = _decode_body(code, offset, base, True)
        return Instruction(
            start,
            code[start : offset + body.length],
            body.text,
            body.target,
            body.references,
            body.known,
        )
    return _decode_body(code, offset, base, False)


def _decode_body(code: bytes, offset: int, base: int, wide: bool) -> Instruction:
    start = offset
    address = base + offset
    opcode = code[offset]
    registers = REG64 if wide else REG32

    # 66 B8+rd: mov r16, imm16 (the only 16-bit form the encoder emits).
    if opcode == 0x66:
        if wide:
            raise DecodeError("operand-size prefix on a REX.W instruction")
        if offset + 1 < len(code) and 0xB8 <= code[offset + 1] <= 0xBF:
            instruction = _slice(code, offset, 4)
            value = int.from_bytes(instruction[2:4], "little")
            return Instruction(
                start, instruction, f"mov {REG16[instruction[1] - 0xB8]}, 0x{value:04X}"
            )
        raise DecodeError("operand-size prefix on an unsupported instruction")

    if 0x50 <= opcode <= 0x57:
        return Instruction(start, _slice(code, offset, 1), f"push {registers[opcode - 0x50]}")
    if 0x58 <= opcode <= 0x5F:
        return Instruction(start, _slice(code, offset, 1), f"pop {registers[opcode - 0x58]}")

    if 0xB8 <= opcode <= 0xBF:
        if wide:
            instruction = _slice(code, offset, 9)
            value = int.from_bytes(instruction[1:9], "little")
            return Instruction(
                start,
                instruction,
                f"mov {REG64[opcode - 0xB8]}, 0x{value:016X}",
                references=(value,),
            )
        instruction = _slice(code, offset, 5)
        value = int.from_bytes(instruction[1:5], "little")
        return Instruction(
            start,
            instruction,
            f"mov {REG32[opcode - 0xB8]}, 0x{value:08X}",
            references=(value,),
        )

    if opcode == 0xC3:
        return Instruction(start, _slice(code, offset, 1), "ret")
    if opcode == 0x99:
        return Instruction(
            start, _slice(code, offset, 1), "cqo" if wide else "cdq"
        )
    if opcode == 0xFA:
        return Instruction(start, _slice(code, offset, 1), "cli")
    if opcode == 0xF4:
        return Instruction(start, _slice(code, offset, 1), "hlt")
    if opcode == 0xEE:
        return Instruction(start, _slice(code, offset, 1), "out dx, al")
    if opcode == 0xEC:
        return Instruction(start, _slice(code, offset, 1), "in al, dx")
    if opcode == 0xE6:
        instruction = _slice(code, offset, 2)
        return Instruction(start, instruction, f"out 0x{instruction[1]:02X}, al")

    if opcode in (0xE8, 0xE9):
        instruction = _slice(code, offset, 5)
        displacement = _signed(int.from_bytes(instruction[1:5], "little"), 4)
        target = address + 5 + displacement
        mnemonic = "call" if opcode == 0xE8 else "jmp"
        return Instruction(start, instruction, f"{mnemonic} 0x{target:08X}", target=target)

    if opcode == 0xEA:
        instruction = _slice(code, offset, 7)
        target = int.from_bytes(instruction[1:5], "little")
        selector = int.from_bytes(instruction[5:7], "little")
        return Instruction(
            start,
            instruction,
            f"jmp far 0x{selector:04X}:0x{target:08X}",
            target=target,
        )

    if opcode == 0x0F:
        return _decode_two_byte(code, offset, base, wide)

    if opcode in RM_REG_GROUP:
        operand = _decode_modrm(code, offset + 1, False, wide)
        instruction = _slice(code, offset, 1 + operand.length)
        return Instruction(
            start,
            instruction,
            f"{RM_REG_GROUP[opcode]} {operand.text}, {registers[operand.reg]}",
            references=_references(operand.absolute),
        )

    if opcode == 0x81:
        operand = _decode_modrm(code, offset + 1, False, wide)
        instruction = _slice(code, offset, 1 + operand.length + 4)
        value = int.from_bytes(instruction[1 + operand.length :], "little")
        if wide:
            shown = value - (1 << 32) if value & 0x80000000 else value
            operand_text = f"0x{shown & 0xFFFFFFFFFFFFFFFF:016X}"
        else:
            operand_text = f"0x{value:08X}"
        return Instruction(
            start,
            instruction,
            f"{IMMEDIATE_GROUP[operand.reg]} {operand.text}, {operand_text}",
            references=_references(operand.absolute),
        )

    if opcode == 0x89:
        operand = _decode_modrm(code, offset + 1, False, wide)
        instruction = _slice(code, offset, 1 + operand.length)
        return Instruction(
            start,
            instruction,
            f"mov {operand.text}, {registers[operand.reg]}",
            references=_references(operand.absolute),
        )

    if opcode == 0x8B:
        operand = _decode_modrm(code, offset + 1, False, wide)
        instruction = _slice(code, offset, 1 + operand.length)
        return Instruction(
            start,
            instruction,
            f"mov {registers[operand.reg]}, {operand.text}",
            references=_references(operand.absolute),
        )

    if opcode == 0xC7:
        operand = _decode_modrm(code, offset + 1, False, wide)
        if operand.reg != 0:
            raise DecodeError("0xC7 with a group other than /0 is not emitted")
        instruction = _slice(code, offset, 1 + operand.length + 4)
        value = int.from_bytes(instruction[1 + operand.length :], "little")
        if wide:
            shown = value - (1 << 32) if value & 0x80000000 else value
            operand_text = (
                operand.text
                if operand.register_direct
                else f"qword {operand.text}"
            )
            text = f"mov {operand_text}, 0x{shown & 0xFFFFFFFFFFFFFFFF:016X}"
        else:
            text = f"mov {operand.text}, 0x{value:08X}"
        return Instruction(
            start,
            instruction,
            text,
            references=_references(operand.absolute, value),
        )

    if opcode == 0xC6:
        operand = _decode_modrm(code, offset + 1, True, wide)
        if operand.reg != 0:
            raise DecodeError("0xC6 with a group other than /0 is not emitted")
        instruction = _slice(code, offset, 1 + operand.length + 1)
        value = instruction[-1]
        return Instruction(
            start,
            instruction,
            f"mov {operand.text}, 0x{value:02X}",
            references=_references(operand.absolute),
        )

    if opcode == 0x88:
        operand = _decode_modrm(code, offset + 1, True, wide)
        instruction = _slice(code, offset, 1 + operand.length)
        return Instruction(
            start,
            instruction,
            f"mov {operand.text}, {REG8[operand.reg]}",
            references=_references(operand.absolute),
        )

    if opcode == 0x8E:
        operand = _decode_modrm(code, offset + 1, False, wide)
        instruction = _slice(code, offset, 1 + operand.length)
        source = REG16[operand.rm] if operand.register_direct else operand.text
        return Instruction(
            start,
            instruction,
            f"mov {SEGMENTS[operand.reg]}, {source}",
            references=_references(operand.absolute),
        )

    if opcode == 0xF7:
        operand = _decode_modrm(code, offset + 1, False, wide)
        instruction = _slice(code, offset, 1 + operand.length)
        return Instruction(
            start,
            instruction,
            f"{F7_GROUP[operand.reg]} {operand.text}",
            references=_references(operand.absolute),
        )

    if opcode == 0xFF:
        operand = _decode_modrm(code, offset + 1, False, wide)
        instruction = _slice(code, offset, 1 + operand.length)
        return Instruction(
            start,
            instruction,
            f"{FF_GROUP[operand.reg]} {operand.text}",
            references=_references(operand.absolute),
        )

    raise DecodeError(f"opcode 0x{opcode:02X} is outside the encoder's subset")


def _decode_two_byte(
    code: bytes, offset: int, base: int, wide: bool = False
) -> Instruction:
    if offset + 1 >= len(code):
        raise DecodeError("instruction is truncated")
    second = code[offset + 1]
    address = base + offset
    registers = REG64 if wide else REG32

    if 0x80 <= second <= 0x8F:
        if wide:
            raise DecodeError("a REX.W prefix on a conditional jump is not emitted")
        instruction = _slice(code, offset, 6)
        displacement = _signed(int.from_bytes(instruction[2:6], "little"), 4)
        target = address + 6 + displacement
        name = CONDITION_NAMES[second & 0x0F]
        return Instruction(
            offset,
            instruction,
            f"j{name} 0x{target:08X}",
            target=target,
        )

    if 0x90 <= second <= 0x9F:
        operand = _decode_modrm(code, offset + 2, True, wide)
        instruction = _slice(code, offset, 2 + operand.length)
        name = CONDITION_NAMES[second & 0x0F]
        return Instruction(
            offset,
            instruction,
            f"set{name} {operand.text}",
            references=_references(operand.absolute),
        )

    if second == 0xB6:
        operand = _decode_modrm(code, offset + 2, True, wide)
        instruction = _slice(code, offset, 2 + operand.length)
        return Instruction(
            offset,
            instruction,
            f"movzx {registers[operand.reg]}, {operand.text}",
            references=_references(operand.absolute),
        )

    if second == 0xAF:
        operand = _decode_modrm(code, offset + 2, False, wide)
        instruction = _slice(code, offset, 2 + operand.length)
        return Instruction(
            offset,
            instruction,
            f"imul {registers[operand.reg]}, {operand.text}",
            references=_references(operand.absolute),
        )

    if second in (0x20, 0x22):
        operand = _decode_modrm(code, offset + 2, False, wide)
        instruction = _slice(code, offset, 2 + operand.length)
        general = registers[operand.rm]
        control = f"cr{operand.reg}"
        text = (
            f"mov {general}, {control}"
            if second == 0x20
            else f"mov {control}, {general}"
        )
        return Instruction(offset, instruction, text)

    if second == 0x30:
        return Instruction(offset, _slice(code, offset, 2), "wrmsr")
    if second == 0x32:
        return Instruction(offset, _slice(code, offset, 2), "rdmsr")

    if second == 0x01:
        operand = _decode_modrm(code, offset + 2, False, wide)
        if operand.reg != 2:
            raise DecodeError("0F 01 with a group other than /2 is not emitted")
        instruction = _slice(code, offset, 2 + operand.length)
        return Instruction(
            offset,
            instruction,
            f"lgdt {operand.text}",
            references=_references(operand.absolute),
        )

    raise DecodeError(f"two-byte opcode 0x0F 0x{second:02X} is not supported")


def decode(code: bytes, base: int = 0) -> list[Instruction]:
    """Decode every byte of ``code``, never raising on unknown input."""
    instructions: list[Instruction] = []
    offset = 0
    while offset < len(code):
        try:
            instruction = decode_one(code, offset, base)
        except DecodeError:
            instruction = Instruction(
                offset,
                code[offset : offset + 1],
                f"db 0x{code[offset]:02X}",
                known=False,
            )
        instructions.append(instruction)
        offset += instruction.length
    return instructions


def format_listing(
    instructions: list[Instruction],
    base: int,
    symbols: dict[str, int] | None = None,
    header_lines: tuple[str, ...] | list[str] = (),
) -> str:
    """Render decoded instructions as a listing with symbol labels.

    Code symbols that fall on an instruction boundary are printed as labels and
    appended to branch targets; other symbols are appended as ``; name``
    comments when they match an operand address exactly.
    """
    end = base
    if instructions:
        end = base + instructions[-1].offset + instructions[-1].length
    code_labels: dict[int, list[str]] = {}
    data_labels: dict[int, list[str]] = {}
    for name, address in (symbols or {}).items():
        if base <= address < end:
            code_labels.setdefault(address, []).append(name)
        else:
            data_labels.setdefault(address, []).append(name)

    lines = list(header_lines)
    if header_lines:
        lines.append("")
    for instruction in instructions:
        address = base + instruction.offset
        for name in sorted(code_labels.get(address, ())):
            lines.append(f"{name}:")
        text = instruction.text
        if instruction.target is not None and instruction.target in code_labels:
            names = ", ".join(sorted(code_labels[instruction.target]))
            text = f"{text} <{names}>"
        else:
            for reference in instruction.references:
                names = data_labels.get(reference)
                if names:
                    text = f"{text}  ; {sorted(names)[0]}"
                    break
        raw = " ".join(f"{byte:02X}" for byte in instruction.raw)
        lines.append(f"0x{address:08X}  {raw:<30} {text}")
    return "\n".join(lines)
