"""MutyX port parity for the Systems bootstrap instruction encoder."""

from __future__ import annotations

import os
import struct
import tempfile
import unittest
from pathlib import Path

from systems.backend.elf import build_multiboot_image, parse_multiboot_image
from systems.runtime.bootstrap import build_code
from systems.backend.elf import NativeImageError
from runtime.vm import VirtualMachine
from tests.support import compile_program, run_source


def quote(value: str) -> str:
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


class SystemsEncoderPortTests(unittest.TestCase):
    def test_bootstrap_code_matches_python_encoder_byte_for_byte(self):
        module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_encoder.mtyx"
        elf_module = module.with_name("systems_elf.mtyx")
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-encoder-") as directory:
            output = Path(directory) / "bootstrap-code.bin"
            image_output = Path(directory) / "bootstrap-image.elf"
            source = (
                f"include {quote(str(module))}\n"
                f"include {quote(str(elf_module))}\n"
                "include filesystem\n"
                f"filesystem.write_bytes({quote(str(output))}, systems_bootstrap_code())\n"
                f"filesystem.write_bytes({quote(str(image_output))}, systems_elf_build_bootstrap_image())\n"
                f"entity parsed = systems_elf_parse_multiboot_image(filesystem.read_bytes({quote(str(image_output))}))\n"
                'display core.to_text(parsed.ok) + "|" + core.to_text(parsed.info.entry) + "|" + core.to_text(parsed.info.load_address) + "|" + core.to_text(parsed.info.file_offset) + "|" + core.to_text(parsed.info.image_size) + "|" + core.to_text(parsed.info.code_offset) + "|" + core.to_text(parsed.info.code_size) + "|" + core.to_text(parsed.info.multiboot_offset)\n'
                'entity short = systems_elf_parse_multiboot_image([])\n'
                'display short.message\n'
                f'entity damaged = filesystem.read_bytes({quote(str(image_output))})\n'
                'damaged[0] = 0\n'
                'entity bad_magic = systems_elf_parse_multiboot_image(damaged)\n'
                'display bad_magic.message\n'
            )
            stdout, result, _ = run_source(source, file="<systems-encoder-port>")
            self.assertTrue(result.ok, result.error)
            code = build_code()
            image = build_multiboot_image(code)
            self.assertEqual(output.read_bytes(), code)
            self.assertEqual(image_output.read_bytes(), image)
            info = parse_multiboot_image(image)
            self.assertEqual(
                stdout,
                f"true|{info.entry}|{info.load_address}|{info.file_offset}|{info.image_size}|{info.code_offset}|{info.code_size}|{info.multiboot_offset}\n"
                "Image is truncated: 0 bytes, need at least 4112.\n"
                "Missing ELF magic.\n",
            )

    def test_elf_reader_error_messages_match_python(self):
        module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_elf.mtyx"
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-elf-reader-") as directory:
            image_path = Path(directory) / "case.elf"
            source = (
                f"include {quote(str(module))}\n"
                "include filesystem\n"
                "include core\n"
                f'entity parsed = systems_elf_parse_multiboot_image(filesystem.read_bytes({quote(str(image_path))}))\n'
                'display core.to_text(parsed.ok) + "|" + parsed.message\n'
            )
            program = compile_program(source, file="<systems-elf-reader>")
            original = build_multiboot_image(build_code())

            def edited(edit):
                data = bytearray(original)
                edit(data)
                return bytes(data)

            def beyond_multiboot_search(data):
                segment_size = struct.unpack_from("<I", data, 68)[0]
                data.extend(bytes(max(0, 8192 + segment_size - len(data))))
                struct.pack_into("<I", data, 56, 8192)

            cases = [
                ("short", original[:100]),
                ("magic", edited(lambda data: data.__setitem__(0, 0))),
                ("class", edited(lambda data: data.__setitem__(4, 2))),
                ("endian", edited(lambda data: data.__setitem__(5, 2))),
                ("type", edited(lambda data: struct.pack_into("<H", data, 16, 3))),
                ("machine", edited(lambda data: struct.pack_into("<H", data, 18, 62))),
                ("version", edited(lambda data: struct.pack_into("<I", data, 20, 2))),
                ("header-size", edited(lambda data: struct.pack_into("<H", data, 40, 51))),
                ("no-program", edited(lambda data: struct.pack_into("<H", data, 44, 0))),
                ("program-table", edited(lambda data: struct.pack_into("<I", data, 28, 0xFFFFFFFF))),
                ("segment-type", edited(lambda data: struct.pack_into("<I", data, 52, 2))),
                ("segment-empty", edited(lambda data: struct.pack_into("<I", data, 68, 0))),
                ("segment-range", edited(lambda data: struct.pack_into("<I", data, 68, 0xFFFFFFFF))),
                ("memory-size", edited(lambda data: struct.pack_into("<I", data, 72, 1))),
                ("address", edited(lambda data: struct.pack_into("<I", data, 60, 0x100001))),
                ("flags", edited(lambda data: struct.pack_into("<I", data, 76, 4))),
                ("alignment", edited(lambda data: struct.pack_into("<I", data, 80, 2048))),
                ("entry", edited(lambda data: struct.pack_into("<I", data, 24, 0x100011))),
                ("entry-range", edited(lambda data: (struct.pack_into("<I", data, 68, 16), struct.pack_into("<I", data, 72, 16)))),
                ("multiboot-search", edited(beyond_multiboot_search)),
                ("multiboot-magic", edited(lambda data: data.__setitem__(4096, 0))),
                ("multiboot-flags", edited(lambda data: struct.pack_into("<I", data, 4100, 1))),
                ("multiboot-checksum", edited(lambda data: struct.pack_into("<I", data, 4104, 0))),
            ]
            for name, damaged in cases:
                with self.subTest(case=name):
                    with self.assertRaises(NativeImageError) as expected:
                        parse_multiboot_image(damaged)
                    image_path.write_bytes(damaged)
                    output = []
                    result = VirtualMachine(program, output=output.append).run()
                    self.assertTrue(result.ok, result.error)
                    self.assertEqual("".join(output), f"false|{expected.exception.message}\n")


if __name__ == "__main__":
    unittest.main()
