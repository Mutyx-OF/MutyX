"""Target descriptions for MutyX Systems."""

from __future__ import annotations

from .x86_64 import (  # noqa: F401
    CODE_OFFSET,
    DEBUG_PORT,
    FILE_OFFSET,
    LOAD_ADDRESS,
    MULTIBOOT_CHECKSUM,
    MULTIBOOT_FLAGS,
    MULTIBOOT_HEADER_SIZE,
    MULTIBOOT_MAGIC,
    MULTIBOOT_SEARCH_LIMIT,
    PAGE_SIZE,
    SEGMENT_FLAGS,
)

__all__ = [
    "CODE_OFFSET",
    "DEBUG_PORT",
    "FILE_OFFSET",
    "LOAD_ADDRESS",
    "MULTIBOOT_CHECKSUM",
    "MULTIBOOT_FLAGS",
    "MULTIBOOT_HEADER_SIZE",
    "MULTIBOOT_MAGIC",
    "MULTIBOOT_SEARCH_LIMIT",
    "PAGE_SIZE",
    "SEGMENT_FLAGS",
]
