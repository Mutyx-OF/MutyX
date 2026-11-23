"""Run build/play.exe in a directory holding a WAD and turn the frame into a PNG.

    python build/capture.py [directory] [frames]
"""

import os
import struct
import subprocess
import sys
import zlib

directory = sys.argv[1] if len(sys.argv) > 1 else "build"
frames = sys.argv[2] if len(sys.argv) > 2 else "1"

environment = dict(os.environ, MUTYX_DOOM_FRAMES=frames)
if len(sys.argv) > 3:
    environment["MUTYX_DOOM_WIDTH"] = sys.argv[3]
if len(sys.argv) > 4:
    environment["MUTYX_DOOM_HEIGHT"] = sys.argv[4]
completed = subprocess.run(
    [os.path.abspath(os.path.join(directory, "play.exe"))], cwd=directory,
    capture_output=True, stdin=subprocess.DEVNULL,
    env=environment, timeout=300,
)
text = completed.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
print("exit", completed.returncode, "frames", text.count("\x1b[H"))
print(text.split("\x1b[H")[0].strip())

frame = text.split("\x1b[H")[1]
grid = []
for line in frame.split("\n"):
    cells, index = [], 0
    while index < len(line):
        if line.startswith("\x1b[48;2;", index):
            end = line.index("m", index)
            red, green, blue = (int(v) for v in line[index + 7:end].split(";"))
            cells.append((red, green, blue))
            index = end + 1
            while index < len(line) and line[index] == " ":
                cells.append((red, green, blue))
                index += 1
            continue
        if line[index] == " ":
            cells.append(None)
        index += 1
    if cells:
        grid.append(cells)
while grid and not any(grid[-1]):
    grid.pop()

scale = 6
height = len(grid) * scale
width = max(len(row) for row in grid) * scale
print("grid", len(grid), "x", max(len(row) for row in grid), "->", width, "x", height)
print("colours", len({c for row in grid for c in row if c}))

pixels = bytearray()
for row in grid:
    line = bytearray()
    for cell in row:
        line += bytes(cell or (0, 0, 0)) * scale
    line += bytes(width * 3 - len(line))
    for _ in range(scale):
        pixels += b"\x00" + bytes(line)


def chunk(tag: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload)) + tag + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


png = (
    b"\x89PNG\r\n\x1a\n"
    + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    + chunk(b"IDAT", zlib.compress(bytes(pixels), 9))
    + chunk(b"IEND", b"")
)
out = os.path.join(directory, "frame.png")
with open(out, "wb") as handle:
    handle.write(png)
print("wrote", out)
