"""Byte-exact parity for the MutyX x86_64 Systems runtime object."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from systems.runtime.kernel64 import build_kernel64_object
from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class SystemsKernel64PortTests(unittest.TestCase):
    def test_kernel_code_data_and_relocations_match_python(self):
        module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_kernel64.mtyx"
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-kernel64-") as directory:
            code_path = Path(directory) / "kernel64-code.bin"
            data_path = Path(directory) / "kernel64-data.bin"
            source = (
                f"include {quote(str(module))}\n"
                "include filesystem\ninclude core\n"
                "entity result = systems_kernel64_build_object()\n"
                f"filesystem.write_bytes({quote(str(code_path))}, result.code)\n"
                f"filesystem.write_bytes({quote(str(data_path))}, result.data)\n"
                "loop each result.relocations as relocation {\n"
                '    display relocation.section + "|" + core.to_text(relocation.offset) + "|" + relocation.symbol + "|" + core.to_text(relocation.addend) + "|" + relocation.kind\n'
                "}\n"
            )
            stdout, result, _ = run_source(source, file="<systems-kernel64-port>")
            self.assertTrue(result.ok, result.error)

            expected = build_kernel64_object()
            self.assertEqual(code_path.read_bytes(), expected.code)
            self.assertEqual(data_path.read_bytes(), expected.data)
            self.assertEqual(
                stdout.splitlines(),
                [
                    f"{relocation.section}|{relocation.offset}|{relocation.symbol}|{relocation.addend}|{relocation.kind}"
                    for relocation in expected.relocations
                ],
            )


if __name__ == "__main__":
    unittest.main()
