"""QEMU discovery and a bounded boot harness.

The harness starts ``qemu-system-x86_64`` with the multiboot kernel, reads the
debug console until the expected banner appears (or the timeout expires), then
terminates the emulator.  A halted kernel never exits QEMU by itself, so the
expectation string is what makes the test finite.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

QEMU_NAMES = ("qemu-system-x86_64", "qemu-system-x86_64.exe")

#: Common Windows install locations, checked after PATH.
COMMON_WINDOWS_PATHS = (
    Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    / "qemu"
    / "qemu-system-x86_64.exe",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    / "qemu"
    / "qemu-system-x86_64.exe",
    Path(r"C:\Program Files\qemu\qemu-system-x86_64.exe"),
)


def find_qemu() -> str | None:
    """Return the QEMU system emulator path, or ``None``.

    ``MUTYX_QEMU`` overrides discovery and must point at an existing file.
    """
    override = os.environ.get("MUTYX_QEMU")
    if override:
        return override if Path(override).is_file() else None
    for name in QEMU_NAMES:
        found = shutil.which(name)
        if found:
            return found
    for candidate in COMMON_WINDOWS_PATHS:
        if candidate.is_file():
            return str(candidate)
    return None


def boot_image(
    qemu: str,
    image_path: str,
    timeout: float = 15.0,
    expect: str | None = "MUTYX NATIVE",
) -> tuple[int, str]:
    """Boot *image_path*, returning ``(exit_code, output)``.

    The emulator is terminated as soon as *expect* appears in the output, or
    killed when the timeout expires.
    """
    arguments = [
        qemu,
        "-machine",
        "pc",
        "-kernel",
        str(image_path),
        "-display",
        "none",
        "-debugcon",
        "stdio",
        "-no-reboot",
        "-no-shutdown",
    ]
    process = subprocess.Popen(
        arguments,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    chunks: list[bytes] = []
    done = threading.Event()
    expected = expect.encode("utf-8") if expect else b""

    def read_output() -> None:
        assert process.stdout is not None
        fd = process.stdout.fileno()
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:  # pragma: no cover - pipe closed by the kernel
                break
            if not chunk:
                break
            chunks.append(chunk)
            if expected and expected in b"".join(chunks):
                done.set()
                break
        done.set()

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout
    while (
        not done.is_set()
        and process.poll() is None
        and time.monotonic() < deadline
    ):
        done.wait(0.05)
    if process.poll() is None:
        process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:  # pragma: no cover - defensive
        pass
    reader.join(timeout=2)
    if process.stdout is not None:
        process.stdout.close()
    output = b"".join(chunks).decode("utf-8", errors="replace")
    return (
        process.returncode if process.returncode is not None else -1,
        output,
    )
