"""MutyX intermediate representation.

The typed AST is lowered into a linear IR with symbolic labels.  This separates
*language semantics* (AST -> IR) from *instruction encoding* (IR -> bytes) and
gives the project a place to add optimisations in MutyX 0.5.

Every IR instruction carries its own stack effect so the builder can compute the
frame's ``max_stack`` exactly, and each instruction keeps a source line for
debug information.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from runtime.instructions import OPERAND_FORMATS, STACK_EFFECTS, Op, operand_size

from .typesystem import Type


class IRBuildError(Exception):
    """Raised when the IR cannot be assembled (unresolved label, stack bug)."""


@dataclass(frozen=True)
class Label:
    id: int

    def __str__(self) -> str:  # pragma: no cover - debugging aid
        return f"L{self.id}"


@dataclass
class Instruction:
    op: Op
    operands: tuple = ()
    pops: int = 0
    pushes: int = 0
    line: int = 1


@dataclass
class IRFunction:
    name: str
    kind: str  # "script" | "task"
    param_types: list[Type] = field(default_factory=list)
    return_type: Type | None = None
    max_locals: int = 0
    instructions: list[Instruction] = field(default_factory=list)
    labels: dict[Label, int] = field(default_factory=dict)
    next_label: int = 0

    # -- construction --------------------------------------------------
    def new_label(self) -> Label:
        label = Label(self.next_label)
        self.next_label += 1
        return label

    def mark(self, label: Label) -> None:
        if label in self.labels:
            raise IRBuildError(f"label {label} marked twice")
        self.labels[label] = len(self.instructions)

    def emit(
        self,
        op: Op,
        *operands,
        pops: int | None = None,
        pushes: int | None = None,
        line: int = 1,
    ) -> int:
        default_pops, default_pushes = STACK_EFFECTS.get(op, (0, 0))
        self.instructions.append(
            Instruction(
                op=op,
                operands=tuple(operands),
                pops=default_pops if pops is None else pops,
                pushes=default_pushes if pushes is None else pushes,
                line=line,
            )
        )
        return len(self.instructions) - 1

    def _label_index(self, label: Label) -> int:
        try:
            return self.labels[label]
        except KeyError:
            raise IRBuildError(f"unresolved label {label}") from None

    # -- analysis ------------------------------------------------------
    def _successors(self, index: int, instruction: Instruction) -> list[int]:
        op = instruction.op
        if op is Op.JUMP:
            return [self._label_index(instruction.operands[0])]
        if op in (Op.JUMP_IF_FALSE, Op.JUMP_IF_TRUE):
            return [
                self._label_index(instruction.operands[0]),
                index + 1,
            ]
        if op in (Op.RET, Op.HALT):
            return []
        return [index + 1]

    def compute_max_stack(self) -> int:
        """Exact operand-stack high-water mark, via depth propagation."""
        if not self.instructions:
            return 0
        depths: dict[int, int] = {0: 0}
        worklist = [0]
        high_water = 0
        while worklist:
            index = worklist.pop()
            depth = depths[index]
            instruction = self.instructions[index]
            if depth < instruction.pops:
                raise IRBuildError(
                    f"stack underflow at instruction {index} ({instruction.op.name})"
                )
            new_depth = depth - instruction.pops + instruction.pushes
            high_water = max(high_water, new_depth)
            for successor in self._successors(index, instruction):
                if successor >= len(self.instructions):
                    if successor > len(self.instructions):
                        raise IRBuildError(
                            f"jump beyond the end of function '{self.name}'"
                        )
                    continue  # falls through the final terminator
                if successor in depths:
                    if depths[successor] != new_depth:
                        raise IRBuildError(
                            f"inconsistent stack depth at instruction {successor} "
                            f"in '{self.name}'"
                        )
                else:
                    depths[successor] = new_depth
                    worklist.append(successor)
        return high_water

    # -- assembly ------------------------------------------------------
    def assemble(self, code_base: int) -> tuple[bytes, list[tuple[int, int]]]:
        """Encode this function at *code_base*; return (bytes, debug lines)."""
        if code_base < 0 or code_base > 0xFFFFFFFF:
            raise IRBuildError("code base out of range")

        offsets: list[int] = []
        position = code_base
        for instruction in self.instructions:
            offsets.append(position)
            position += 1 + sum(
                operand_size(fmt)
                for fmt in OPERAND_FORMATS.get(instruction.op, "")
            )
        if position > 0xFFFFFFFF:
            raise IRBuildError("function code exceeds the 4 GiB address space")

        label_offsets = {
            label: offsets[index] for label, index in self.labels.items()
        }

        blob = bytearray()
        debug: list[tuple[int, int]] = []
        for instruction, offset in zip(self.instructions, offsets):
            blob.append(int(instruction.op))
            formats = OPERAND_FORMATS.get(instruction.op, "")
            if len(formats) != len(instruction.operands):
                raise IRBuildError(
                    f"operand mismatch for {instruction.op.name}: "
                    f"expected {len(formats)}, got {len(instruction.operands)}"
                )
            for fmt, operand in zip(formats, instruction.operands):
                if isinstance(operand, Label):
                    if operand not in label_offsets:
                        raise IRBuildError(f"unresolved label {operand}")
                    operand = label_offsets[operand]
                blob += struct.pack("<" + fmt, operand)
            debug.append((offset, instruction.line))
        return bytes(blob), debug
