"""A deliberately tiny x86 instruction encoder.

Scope: only the instructions the Systems bootstrap needs, in **32-bit**
encoding.  Each method documents the exact machine-code bytes it emits so the
encoder can be tested without a disassembler.  This is not an assembler and not
a general code generator; it is the first verifiable piece of a native backend.

Encoded instructions
--------------------

========================  ==================  ==============================
Method                    Bytes               Meaning
========================  ==================  ==============================
``mov_al_imm8(v)``        ``B0 ib``           ``mov al, imm8``
``out_imm8_al(port)``     ``E6 ib``           ``out imm8, al``
``cli()``                 ``FA``              disable interrupts
``hlt()``                 ``F4``              halt until an interrupt
``jmp_self()``            ``EB FE``           ``jmp $`` (two-byte self jump)
``halt_forever()``        ``FA F4 EB FE``     ``cli; hlt; jmp $``
========================  ==================  ==============================

``write_debug_text(text)`` emits ``mov al, byte; out 0xE9, al`` for every ASCII
character, which QEMU prints to stdout with ``-debugcon stdio``.
"""

from __future__ import annotations

from ..target.x86_64 import DEBUG_PORT


class EncoderError(ValueError):
    """Raised when a value cannot be encoded for the bootstrap target."""


class CodeBuffer:
    """Accumulates machine code bytes."""

    __slots__ = ("_code",)

    def __init__(self) -> None:
        self._code = bytearray()

    @property
    def code(self) -> bytes:
        return bytes(self._code)

    def __len__(self) -> int:
        return len(self._code)

    @staticmethod
    def _u8(value: int, what: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise EncoderError(f"{what} must be an integer, got {type(value).__name__}.")
        if not 0 <= value <= 0xFF:
            raise EncoderError(f"{what} must fit in one byte (0..255), got {value}.")
        return value

    # -- instructions --------------------------------------------------
    def mov_al_imm8(self, value: int) -> None:
        """``mov al, imm8`` — ``B0 ib``."""
        self._code += bytes((0xB0, self._u8(value, "mov al immediate")))

    def out_imm8_al(self, port: int) -> None:
        """``out imm8, al`` — ``E6 ib``."""
        self._code += bytes((0xE6, self._u8(port, "out port")))

    def cli(self) -> None:
        """``cli`` — ``FA``."""
        self._code.append(0xFA)

    def hlt(self) -> None:
        """``hlt`` — ``F4``."""
        self._code.append(0xF4)

    def jmp_self(self) -> None:
        """``jmp $`` — ``EB FE``."""
        self._code += b"\xEB\xFE"

    def halt_forever(self) -> None:
        """``cli; hlt; jmp $`` — ``FA F4 EB FE``."""
        self.cli()
        self.hlt()
        self.jmp_self()

    # -- helpers -------------------------------------------------------
    def write_debug_text(self, text: str) -> None:
        """Write ASCII text to the QEMU debug port, one character at a time."""
        try:
            data = text.encode("ascii")
        except UnicodeEncodeError as exc:
            raise EncoderError(
                "The bootstrap debug writer only supports ASCII text."
            ) from exc
        for byte in data:
            self.mov_al_imm8(byte)
            self.out_imm8_al(DEBUG_PORT)
