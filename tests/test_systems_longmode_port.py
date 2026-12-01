"""Byte-exact parity for the shared long-mode transition object."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from systems.runtime.longmode import build_longmode_image, build_longmode_object
from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class SystemsLongModePortTests(unittest.TestCase):
    def test_transition_demo_code_data_and_relocations_match_python(self):
        module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_longmode.mtyx"
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-longmode-") as directory:
            code_path = Path(directory) / "longmode-code.bin"
            data_path = Path(directory) / "longmode-data.bin"
            image_path = Path(directory) / "longmode.elf"
            source = (
                f"include {quote(str(module))}\n"
                "include filesystem\ninclude core\n"
                "entity result = systems_longmode_build_demo_object()\n"
                f"filesystem.write_bytes({quote(str(code_path))}, result.code)\n"
                f"filesystem.write_bytes({quote(str(data_path))}, result.data)\n"
                f"filesystem.write_bytes({quote(str(image_path))}, systems_longmode_build_demo_image())\n"
                "loop each result.relocations as relocation {\n"
                '    display relocation.section + "|" + core.to_text(relocation.offset) + "|" + relocation.symbol + "|" + core.to_text(relocation.addend) + "|" + relocation.kind\n'
                "}\n"
            )
            stdout, result, _ = run_source(source, file="<systems-longmode-port>")
            self.assertTrue(result.ok, result.error)

            expected = build_longmode_object()
            self.assertEqual(code_path.read_bytes(), expected.code)
            self.assertEqual(data_path.read_bytes(), expected.data)
            self.assertEqual(image_path.read_bytes(), build_longmode_image())
            self.assertEqual(
                stdout.splitlines(),
                [
                    f"{relocation.section}|{relocation.offset}|{relocation.symbol}|{relocation.addend}|{relocation.kind}"
                    for relocation in expected.relocations
                ],
            )


if __name__ == "__main__":
    unittest.main()
