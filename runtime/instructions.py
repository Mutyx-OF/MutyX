"""The MutyX instruction set.

The VM is **stack based**: every instruction pops its operands from the current
frame's operand stack and pushes its result back.  This choice keeps the
bytecode compact and the verifier simple (see docs/vm.md for the rationale and
for the register-machine comparison).

Instruction encoding: one opcode byte followed by fixed-width little-endian
operands.  ``OPERAND_FORMATS`` is the single source of truth used by the code
generator, the assembler, the decoder and the verifier.
"""

from __future__ import annotations

from enum import IntEnum


class Op(IntEnum):
    NOP = 0x00
    CONST = 0x01
    LOAD = 0x02
    STORE = 0x03
    POP = 0x04
    DUP = 0x05

    ADD = 0x10
    SUB = 0x11
    MUL = 0x12
    DIV = 0x13
    MOD = 0x14
    NEG = 0x15

    BAND = 0x16
    BOR = 0x17
    BXOR = 0x18
    SHL = 0x19
    SHR = 0x1A
    BNOT = 0x1B

    NOT = 0x20

    EQ = 0x30
    NE = 0x31
    LT = 0x32
    LE = 0x33
    GT = 0x34
    GE = 0x35

    JUMP = 0x40
    JUMP_IF_FALSE = 0x41
    JUMP_IF_TRUE = 0x42

    CALL = 0x50
    CALL_BUILTIN = 0x51
    RET = 0x52
    HALT = 0x53

    DISPLAY = 0x60
    CONVERT = 0x61

    NEW_LIST = 0x70
    NEW_STRUCT = 0x71
    GETFIELD = 0x72
    SETFIELD = 0x73
    INDEX_GET = 0x74
    INDEX_SET = 0x75
    LEN = 0x76

    def __str__(self) -> str:  # pragma: no cover - debugging aid
        return self.name


#: Operand formats per opcode (``struct`` format characters).
OPERAND_FORMATS: dict[Op, str] = {
    Op.CONST: "H",
    Op.LOAD: "H",
    Op.STORE: "H",
    Op.JUMP: "I",
    Op.JUMP_IF_FALSE: "I",
    Op.JUMP_IF_TRUE: "I",
    Op.CALL: "HB",
    Op.CALL_BUILTIN: "HB",
    Op.DISPLAY: "B",
    Op.CONVERT: "B",
    Op.NEW_LIST: "H",
    Op.NEW_STRUCT: "H",
    Op.GETFIELD: "B",
    Op.SETFIELD: "B",
}

#: Size in bytes of each operand format character.
OPERAND_SIZES: dict[str, int] = {"B": 1, "H": 2, "I": 4, "q": 8, "d": 8}


def operand_size(fmt: str) -> int:
    return OPERAND_SIZES[fmt]


#: (pops, pushes) for instructions whose effect is static.  ``CALL``,
#: ``CALL_BUILTIN``, ``RET``, ``NEW_LIST`` and ``NEW_STRUCT`` are resolved by
#: the generator/verifier because they depend on signatures or operands.
STACK_EFFECTS: dict[Op, tuple[int, int]] = {
    Op.NOP: (0, 0),
    Op.CONST: (0, 1),
    Op.LOAD: (0, 1),
    Op.STORE: (1, 0),
    Op.POP: (1, 0),
    Op.DUP: (1, 2),
    Op.ADD: (2, 1),
    Op.SUB: (2, 1),
    Op.MUL: (2, 1),
    Op.DIV: (2, 1),
    Op.MOD: (2, 1),
    Op.NEG: (1, 1),
    Op.BAND: (2, 1),
    Op.BOR: (2, 1),
    Op.BXOR: (2, 1),
    Op.SHL: (2, 1),
    Op.SHR: (2, 1),
    Op.BNOT: (1, 1),
    Op.NOT: (1, 1),
    Op.EQ: (2, 1),
    Op.NE: (2, 1),
    Op.LT: (2, 1),
    Op.LE: (2, 1),
    Op.GT: (2, 1),
    Op.GE: (2, 1),
    Op.JUMP: (0, 0),
    Op.JUMP_IF_FALSE: (1, 0),
    Op.JUMP_IF_TRUE: (1, 0),
    Op.RET: (0, 0),
    Op.HALT: (0, 0),
    Op.DISPLAY: (1, 0),
    Op.CONVERT: (1, 1),
    Op.NEW_LIST: (0, 1),
    Op.NEW_STRUCT: (0, 1),
    Op.GETFIELD: (1, 1),
    Op.SETFIELD: (2, 0),
    Op.INDEX_GET: (2, 1),
    Op.INDEX_SET: (3, 0),
    Op.LEN: (1, 1),
}
