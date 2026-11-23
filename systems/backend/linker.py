"""Static linker for MutyX native objects.

A :class:`NativeObject` holds a code section, a data section, its local
symbols and the relocations produced by :class:`NativeAssembler`.  The linker
lays the objects out in one payload, resolves every symbol, patches absolute
and PC-relative references, defines ``__heap_start`` after all data and
``__heap_end`` from the target memory map, and returns an image-ready payload.
An image whose data does not fit below ``__heap_end`` is rejected rather than
linked into the stack.

Symbols must be unique across linked objects; external references are errors
unless a linked object defines them.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from .assembler import Relocation
from ..target import x86_64 as target
from .elf import NativeImageError, build_multiboot_image

CODE_BASE = target.LOAD_ADDRESS + target.CODE_OFFSET
ALIGN_CODE = 16
ALIGN_DATA = 8


class LinkError(Exception):
    """Raised when objects cannot be linked."""


@dataclass
class NativeObject:
    name: str
    code: bytes
    data: bytes = b""
    code_symbols: dict[str, int] = field(default_factory=dict)
    data_symbols: dict[str, int] = field(default_factory=dict)
    relocations: list[Relocation] = field(default_factory=list)


@dataclass
class LinkedImage:
    payload: bytes
    entry: int
    symbols: dict[str, int]
    #: Bytes of ``payload`` that hold code (data follows, then the heap).
    code_size: int = 0

    def image(self) -> bytes:
        image = build_multiboot_image(self.payload)
        return image

    def info(self):
        from .elf import parse_multiboot_image

        return parse_multiboot_image(self.image())


def _align(value: int, alignment: int) -> int:
    return (value + alignment - 1) & ~(alignment - 1)


def link_objects(
    objects: list[NativeObject], entry_symbol: str = "_start"
) -> LinkedImage:
    if not objects:
        raise LinkError("no objects to link")
    for obj in objects:
        if not obj.code:
            raise LinkError(f"object '{obj.name}' has no code")

    # The entry object must come first and expose the entry at its very start,
    # because the multiboot ELF entry point is the start of the code section.
    entry_owner = None
    for obj in objects:
        if entry_symbol in obj.code_symbols:
            entry_owner = obj
            break
    if entry_owner is None:
        raise LinkError(f"no object defines entry symbol '{entry_symbol}'")
    if entry_owner.code_symbols[entry_symbol] != 0:
        raise LinkError(
            f"entry symbol '{entry_symbol}' must be at code offset 0"
        )
    ordered = [entry_owner] + [obj for obj in objects if obj is not entry_owner]

    code_offsets: dict[str, int] = {}
    data_offsets: dict[str, int] = {}
    code_cursor = 0
    data_cursor = 0
    for obj in ordered:
        code_offsets[obj.name] = code_cursor
        code_cursor = _align(code_cursor + len(obj.code), ALIGN_CODE)
        data_offsets[obj.name] = data_cursor
        data_cursor = _align(data_cursor + len(obj.data), ALIGN_DATA)

    total_code = _align(
        code_cursor, ALIGN_DATA
    )  # keep the data section 8-byte aligned
    total_data = data_cursor

    symbols: dict[str, int] = {}
    for obj in ordered:
        for name, offset in obj.code_symbols.items():
            if name in symbols:
                raise LinkError(f"duplicate symbol '{name}'")
            symbols[name] = CODE_BASE + code_offsets[obj.name] + offset
        for name, offset in obj.data_symbols.items():
            if name in symbols:
                raise LinkError(f"duplicate symbol '{name}'")
            symbols[name] = CODE_BASE + total_code + data_offsets[obj.name] + offset
    heap_start = CODE_BASE + total_code + total_data
    if heap_start > target.HEAP_END:
        raise LinkError(
            f"linked image data ends at 0x{heap_start:08X}, above the heap "
            f"limit 0x{target.HEAP_END:08X}"
        )
    symbols["__heap_start"] = heap_start
    symbols["__heap_end"] = target.HEAP_END

    payload = bytearray(total_code + total_data)
    for obj in ordered:
        code_at = code_offsets[obj.name]
        data_at = total_code + data_offsets[obj.name]
        payload[code_at : code_at + len(obj.code)] = obj.code
        payload[data_at : data_at + len(obj.data)] = obj.data

    for obj in ordered:
        code_at = code_offsets[obj.name]
        data_at = total_code + data_offsets[obj.name]
        for relocation in obj.relocations:
            if relocation.symbol not in symbols:
                raise LinkError(
                    f"unresolved symbol '{relocation.symbol}' "
                    f"referenced by '{obj.name}'"
                )
            target_address = symbols[relocation.symbol] + relocation.addend
            if relocation.section == "code":
                patch_at = code_at + relocation.offset
                section_base = CODE_BASE + code_at
            elif relocation.section == "data":
                patch_at = data_at + relocation.offset
                section_base = CODE_BASE + data_at
            else:
                raise LinkError(f"unknown section '{relocation.section}'")
            if relocation.kind == "abs32":
                struct.pack_into("<I", payload, patch_at, target_address)
            elif relocation.kind == "rel32":
                value = target_address - (section_base + relocation.offset + 4)
                struct.pack_into("<i", payload, patch_at, value)
            else:  # pragma: no cover - assembler only emits the two kinds
                raise LinkError(f"unknown relocation kind '{relocation.kind}'")

    entry = symbols[entry_symbol]
    if entry != CODE_BASE:
        raise LinkError("entry point is not at the start of the code section")
    return LinkedImage(
        payload=bytes(payload),
        entry=entry,
        symbols=symbols,
        code_size=total_code,
    )


def check_linked_image(image: LinkedImage) -> None:
    try:
        info = image.info()
    except NativeImageError as exc:
        raise LinkError(f"{exc.code}: {exc.message}") from exc
    if info.entry != image.entry:
        raise LinkError("linked entry does not match the ELF entry point")
