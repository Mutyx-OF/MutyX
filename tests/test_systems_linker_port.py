"""Byte-exact parity checks for the MutyX Systems static linker."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from systems.backend.assembler import Relocation
from systems.backend.elf import build_multiboot_image
from systems.backend.linker import LinkError, NativeObject, link_objects
from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class SystemsLinkerPortTests(unittest.TestCase):
    def test_layout_symbols_and_all_relocation_sections_match_python(self):
        module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_linker.mtyx"
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-linker-") as directory:
            payload_path = Path(directory) / "payload.bin"
            image_path = Path(directory) / "image.elf"
            summary = ' + "|" + '.join([
                "core.to_text(linked.ok)",
                "linked.message",
                "core.to_text(linked.entry)",
                "core.to_text(linked.code_size)",
                *[
                    f'core.to_text(linked.symbols[{index}].{field})'
                    for index in range(6)
                    for field in ("name", "offset")
                ],
            ])
            source = (
                f"include {quote(str(module))}\n"
                "include filesystem\ninclude core\n"
                "entity library = SystemsLinkObject(\"library\", [144, 195, 0], [170, 187, 204], [SystemsAsmSymbol(\"helper\", 1, \"code\")], [SystemsAsmSymbol(\"blob\", 1, \"data\")], [])\n"
                "entity application = SystemsLinkObject(\"application\", [232, 0, 0, 0, 0, 184, 0, 0, 0, 0, 195], [0, 0, 0, 0], [SystemsAsmSymbol(\"_start\", 0, \"code\"), SystemsAsmSymbol(\"after\", 10, \"code\")], [], [SystemsAsmRelocation(\"code\", 1, \"helper\", 0, \"rel32\"), SystemsAsmRelocation(\"code\", 6, \"blob\", 0, \"abs32\"), SystemsAsmRelocation(\"data\", 0, \"helper\", 2, \"abs32\")])\n"
                "entity linked = systems_link_objects([library, application], \"_start\")\n"
                f"filesystem.write_bytes({quote(str(payload_path))}, linked.payload)\n"
                f"filesystem.write_bytes({quote(str(image_path))}, systems_elf_build_multiboot_image(linked.payload))\n"
                f"display {summary}\n"
            )

            stdout, result, _ = run_source(source, file="<systems-linker-port>")
            self.assertTrue(result.ok, result.error)

            library = NativeObject(
                "library", b"\x90\xC3\x00", b"\xAA\xBB\xCC",
                code_symbols={"helper": 1}, data_symbols={"blob": 1},
            )
            application = NativeObject(
                "application",
                bytes((232, 0, 0, 0, 0, 184, 0, 0, 0, 0, 195)),
                bytes(4),
                code_symbols={"_start": 0, "after": 10},
                relocations=[
                    Relocation("code", 1, "helper", 0, "rel32"),
                    Relocation("code", 6, "blob", 0, "abs32"),
                    Relocation("data", 0, "helper", 2, "abs32"),
                ],
            )
            linked = link_objects([library, application])
            self.assertEqual(payload_path.read_bytes(), linked.payload)
            self.assertEqual(image_path.read_bytes(), linked.image())
            symbol_text = "|".join(
                part
                for name in ("_start", "after", "helper", "blob", "__heap_start", "__heap_end")
                for part in (name, str(linked.symbols[name]))
            )
            self.assertEqual(stdout, f"true||{linked.entry}|{linked.code_size}|{symbol_text}\n")

    def test_link_failures_match_python_messages(self):
        module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_linker.mtyx"
        cases = [
            ("systems_link_objects([], \"_start\")", []),
            (
                "systems_link_objects([entry, empty], \"_start\")",
                [NativeObject("entry", b"\\xC3", code_symbols={"_start": 0}), NativeObject("empty", b"")],
            ),
            (
                "systems_link_objects([missing], \"_start\")",
                [NativeObject("missing", b"\\xC3", code_symbols={"other": 0})],
            ),
            (
                "systems_link_objects([wrong], \"_start\")",
                [NativeObject("wrong", b"\\x00\\xC3", code_symbols={"_start": 1})],
            ),
            (
                "systems_link_objects([first, second], \"_start\")",
                [
                    NativeObject("first", b"\\xC3", code_symbols={"_start": 0}),
                    NativeObject("second", b"\\xC3", code_symbols={"_start": 0}),
                ],
            ),
            (
                "systems_link_objects([unresolved], \"_start\")",
                [NativeObject("entry", b"\\xE8\\0\\0\\0\\0", code_symbols={"_start": 0}, relocations=[Relocation("code", 1, "ghost", 0, "rel32")])],
            ),
        ]
        expected = []
        for expression, _ in cases:
            program_objects = expression[expression.index("[") + 1 : expression.index("]")]
            if not program_objects:
                expected.append("no objects to link")
            elif program_objects == "entry, empty":
                expected.append("object 'empty' has no code")
            elif program_objects == "missing":
                expected.append("no object defines entry symbol '_start'")
            elif program_objects == "wrong":
                expected.append("entry symbol '_start' must be at code offset 0")
            elif program_objects == "first, second":
                expected.append("duplicate symbol '_start'")
            elif program_objects == "unresolved":
                expected.append("unresolved symbol 'ghost' referenced by 'entry'")

        source_lines = [
            f"include {quote(str(module))}",
            "include core",
            'entity entry = SystemsLinkObject("entry", [195], [], [SystemsAsmSymbol("_start", 0, "code")], [], [])',
            'entity empty = SystemsLinkObject("empty", [], [], [], [], [])',
            'entity missing = SystemsLinkObject("missing", [195], [], [SystemsAsmSymbol("other", 0, "code")], [], [])',
            'entity wrong = SystemsLinkObject("wrong", [0, 195], [], [SystemsAsmSymbol("_start", 1, "code")], [], [])',
            'entity first = SystemsLinkObject("first", [195], [], [SystemsAsmSymbol("_start", 0, "code")], [], [])',
            'entity second = SystemsLinkObject("second", [195], [], [SystemsAsmSymbol("_start", 0, "code")], [], [])',
            'entity unresolved = SystemsLinkObject("entry", [232, 0, 0, 0, 0], [], [SystemsAsmSymbol("_start", 0, "code")], [], [SystemsAsmRelocation("code", 1, "ghost", 0, "rel32")])',
        ]
        source_lines.extend(f"display {expression}.message" for expression, _ in cases)
        source = "\n".join(source_lines) + "\n"
        stdout, result, _ = run_source(source, file="<systems-linker-errors>")
        self.assertTrue(result.ok, result.error)

        python_errors = []
        for _, objects in cases:
            try:
                link_objects(objects)
            except LinkError as error:
                python_errors.append(str(error))
            else:  # the empty-list case also raises; every fixture must fail
                self.fail("Python linker unexpectedly accepted an error fixture")
        self.assertEqual(python_errors, expected)
        self.assertEqual(stdout.splitlines(), python_errors)


if __name__ == "__main__":
    unittest.main()
