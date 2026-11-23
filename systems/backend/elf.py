"""ELF32 multiboot v1 image writer and structural validator.

The linker produces the payload; this module wraps it in a deterministic ELF32
multiboot image (the earlier hand-written bootstrap uses the same writer). The
layout is deterministic and small enough to verify byte by byte:

```
0x0000  ELF32 header (52 bytes)
0x0034  one program header (32 bytes, PT_LOAD)
0x1000  multiboot v1 header (12 bytes) + 4 pad bytes
0x1010  machine code (entry point)
```

The loadable segment maps file offset ``0x1000`` to virtual/physical address
``0x100000`` (1 MiB), read+execute.  The multiboot header is at file offset
``0x1000`` (inside the first 8192 bytes, as multiboot v1 requires) and its
magic/flags/checksum sum to zero.

This module validates what it writes; it does not execute it.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from compiler.diagnostics import MTX_NATIVE_IMAGE

from ..target.x86_64 import (
    CODE_OFFSET,
    ELF_CLASS_32,
    ELF_DATA_LITTLE_ENDIAN,
    ELF_HEADER_SIZE,
    ELF_MACHINE_386,
    ELF_TYPE_EXEC,
    ELF_VERSION_CURRENT,
    FILE_OFFSET,
    LOAD_ADDRESS,
    MULTIBOOT_CHECKSUM,
    MULTIBOOT_FLAGS,
    MULTIBOOT_HEADER_SIZE,
    MULTIBOOT_MAGIC,
    MULTIBOOT_SEARCH_LIMIT,
    PAGE_SIZE,
    PROGRAM_HEADER_SIZE,
    PT_LOAD,
    SEGMENT_FLAGS,
)

ELF_MAGIC = b"\x7fELF"
_ELF_IDENT = (
    ELF_MAGIC
    + bytes(
        (
            ELF_CLASS_32,
            ELF_DATA_LITTLE_ENDIAN,
            ELF_VERSION_CURRENT,
            0,  # System V ABI
        )
    )
    + b"\x00" * 8
)
_ELF_HEADER_FORMAT = "<16sHHIIIIIHHHHHH"
_PROGRAM_HEADER_FORMAT = "<IIIIIIII"


class NativeImageError(Exception):
    """A generated native image is structurally invalid."""

    def __init__(self, message: str, code: str = MTX_NATIVE_IMAGE) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class ImageInfo:
    entry: int
    load_address: int
    file_offset: int
    image_size: int
    code_offset: int
    code_size: int
    multiboot_offset: int


def _elf_header(entry: int) -> bytes:
    return struct.pack(
        _ELF_HEADER_FORMAT,
        _ELF_IDENT,
        ELF_TYPE_EXEC,
        ELF_MACHINE_386,
        ELF_VERSION_CURRENT,
        entry,
        ELF_HEADER_SIZE,
        0,  # no section headers
        0,  # flags
        ELF_HEADER_SIZE,
        PROGRAM_HEADER_SIZE,
        1,  # one program header
        0,
        0,
        0,
    )


def _program_header(payload_size: int) -> bytes:
    return struct.pack(
        _PROGRAM_HEADER_FORMAT,
        PT_LOAD,
        FILE_OFFSET,
        LOAD_ADDRESS,
        LOAD_ADDRESS,
        payload_size,
        payload_size,
        SEGMENT_FLAGS,
        PAGE_SIZE,
    )


def build_multiboot_image(code: bytes) -> bytes:
    """Wrap machine code in a bootable ELF32 multiboot v1 image."""
    if not isinstance(code, (bytes, bytearray)):
        raise NativeImageError("Kernel code must be bytes.")
    if not code:
        raise NativeImageError("Kernel code is empty.")
    code = bytes(code)

    payload = (
        struct.pack("<III", MULTIBOOT_MAGIC, MULTIBOOT_FLAGS, MULTIBOOT_CHECKSUM)
        + b"\x00" * (CODE_OFFSET - MULTIBOOT_HEADER_SIZE)
        + code
    )
    entry = LOAD_ADDRESS + CODE_OFFSET

    image = bytearray(_elf_header(entry))
    image += _program_header(len(payload))
    if len(image) > FILE_OFFSET:  # pragma: no cover - fixed size layout
        raise NativeImageError("ELF headers do not fit before the segment offset.")
    image += b"\x00" * (FILE_OFFSET - len(image))
    image += payload
    return bytes(image)


def parse_multiboot_image(image: bytes) -> ImageInfo:
    """Validate an image written by :func:`build_multiboot_image`."""
    if not isinstance(image, (bytes, bytearray)):
        raise NativeImageError("Image must be bytes.")
    data = bytes(image)
    minimum = FILE_OFFSET + CODE_OFFSET
    if len(data) < minimum:
        raise NativeImageError(
            f"Image is truncated: {len(data)} bytes, need at least {minimum}."
        )
    if data[:4] != ELF_MAGIC:
        raise NativeImageError("Missing ELF magic.")
    if data[4] != ELF_CLASS_32:
        raise NativeImageError("Image is not ELF32.")
    if data[5] != ELF_DATA_LITTLE_ENDIAN:
        raise NativeImageError("Image is not little-endian.")

    (
        _ident,
        e_type,
        e_machine,
        e_version,
        entry,
        e_phoff,
        _e_shoff,
        _e_flags,
        e_ehsize,
        e_phentsize,
        e_phnum,
        _e_shentsize,
        _e_shnum,
        _e_shstrndx,
    ) = struct.unpack_from(_ELF_HEADER_FORMAT, data, 0)

    if e_type != ELF_TYPE_EXEC:
        raise NativeImageError(f"ELF type {e_type} is not ET_EXEC.")
    if e_machine != ELF_MACHINE_386:
        raise NativeImageError(f"ELF machine {e_machine} is not i386.")
    if e_version != ELF_VERSION_CURRENT:
        raise NativeImageError(f"ELF version {e_version} is unsupported.")
    if e_ehsize != ELF_HEADER_SIZE or e_phentsize != PROGRAM_HEADER_SIZE:
        raise NativeImageError("ELF header sizes are inconsistent.")
    if e_phnum < 1:
        raise NativeImageError("Image has no program headers.")
    if e_phoff + e_phnum * e_phentsize > len(data):
        raise NativeImageError("Program header table lies outside the image.")

    (
        p_type,
        p_offset,
        p_vaddr,
        p_paddr,
        p_filesz,
        p_memsz,
        p_flags,
        p_align,
    ) = struct.unpack_from(_PROGRAM_HEADER_FORMAT, data, e_phoff)

    if p_type != PT_LOAD:
        raise NativeImageError("First program header is not PT_LOAD.")
    if p_filesz == 0 or p_offset + p_filesz > len(data):
        raise NativeImageError("Loadable segment lies outside the image.")
    if p_memsz != p_filesz:
        raise NativeImageError("Bootstrap segments must not contain .bss yet.")
    if p_vaddr != LOAD_ADDRESS or p_paddr != LOAD_ADDRESS:
        raise NativeImageError(
            f"Segment is linked at 0x{p_vaddr:08X}, expected 0x{LOAD_ADDRESS:08X}."
        )
    if p_flags != SEGMENT_FLAGS:
        raise NativeImageError("Segment must be read+execute.")
    if p_align != PAGE_SIZE or p_offset % PAGE_SIZE != p_vaddr % PAGE_SIZE:
        raise NativeImageError("Segment alignment is invalid.")
    if entry != p_vaddr + CODE_OFFSET:
        raise NativeImageError("Entry point does not match the code offset.")
    if not (p_vaddr <= entry < p_vaddr + p_filesz):
        raise NativeImageError("Entry point lies outside the loadable segment.")

    if p_offset >= MULTIBOOT_SEARCH_LIMIT:
        raise NativeImageError("Multiboot header is beyond the first 8192 bytes.")
    if p_offset + MULTIBOOT_HEADER_SIZE > len(data):
        raise NativeImageError("Multiboot header is truncated.")
    magic, flags, checksum = struct.unpack_from("<III", data, p_offset)
    if magic != MULTIBOOT_MAGIC:
        raise NativeImageError(
            f"Multiboot magic is 0x{magic:08X}, expected 0x{MULTIBOOT_MAGIC:08X}."
        )
    if flags != MULTIBOOT_FLAGS:
        raise NativeImageError(f"Unexpected multiboot flags 0x{flags:08X}.")
    if (magic + flags + checksum) & 0xFFFFFFFF:
        raise NativeImageError("Multiboot header checksum does not sum to zero.")

    code_offset = p_offset + CODE_OFFSET
    code_size = p_filesz - CODE_OFFSET
    if code_size <= 0:
        raise NativeImageError("Image contains no machine code.")

    return ImageInfo(
        entry=entry,
        load_address=p_vaddr,
        file_offset=p_offset,
        image_size=len(data),
        code_offset=code_offset,
        code_size=code_size,
        multiboot_offset=p_offset,
    )
