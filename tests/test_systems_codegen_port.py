"""Byte-exact parity for Systems native code generation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from compiler.diagnostics import DiagnosticBag
from compiler.lexer import Lexer
from compiler.parser import Parser
from systems.compiler.checker import check_native
from systems.compiler.codegen import NativeCodegen
from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def expected_object(source: str, slot_size: int):
    diagnostics = DiagnosticBag(file="<native-codegen>", source=source)
    tokens = Lexer(source, file="<native-codegen>", diagnostics=diagnostics).tokenize()
    program = Parser(tokens, file="<native-codegen>", diagnostics=diagnostics).parse()
    analysis = check_native(program, diagnostics, word_size=slot_size)
    if diagnostics.has_errors():
        raise AssertionError(diagnostics.render())
    return NativeCodegen(analysis, slot_size=slot_size).generate()


def systems_codegen_source(source: str, slot_size: int, code_path: Path, data_path: Path) -> str:
    bootstrap = Path(__file__).resolve().parents[1] / "bootstrap"
    return (
        f"include {quote(str(bootstrap / 'systems_codegen.mtyx'))}\n"
        f"include {quote(str(bootstrap / 'parser.mtyx'))}\n"
        "include filesystem\ninclude core\n"
        f"entity source = {quote(source)}\n"
        "entity lexed = lexer_tokenize(source)\n"
        "entity parser = parser_new(lexed.tokens)\n"
        "entity root = p_program(parser)\n"
        'entity bag = bag_new("<native-codegen>", source)\n'
        f"entity checker = systems_check_new(parser.arena, bag, {slot_size})\n"
        "entity analysis = systems_check_check(checker, root)\n"
        f"entity object = systems_codegen_generate(checker, analysis, {slot_size})\n"
        f"filesystem.write_bytes({quote(str(code_path))}, object.code)\n"
        f"filesystem.write_bytes({quote(str(data_path))}, object.data)\n"
        "loop each object.code_symbols as symbol {\n"
        '    display "C|" + symbol.name + "|" + core.to_text(symbol.offset)\n'
        "}\n"
        "loop each object.data_symbols as symbol {\n"
        '    display "D|" + symbol.name + "|" + core.to_text(symbol.offset)\n'
        "}\n"
        "loop each object.relocations as relocation {\n"
        '    display "R|" + relocation.section + "|" + core.to_text(relocation.offset) + "|" + relocation.symbol + "|" + core.to_text(relocation.addend) + "|" + relocation.kind\n'
        "}\n"
    )


def native_rows(obj) -> list[str]:
    rows = [f"C|{name}|{offset}" for name, offset in obj.code_symbols.items()]
    rows.extend(f"D|{name}|{offset}" for name, offset in obj.data_symbols.items())
    rows.extend(
        f"R|{reloc.section}|{reloc.offset}|{reloc.symbol}|{reloc.addend}|{reloc.kind}"
        for reloc in obj.relocations
    )
    return rows


class SystemsCodegenPortTests(unittest.TestCase):
    def _assert_parity(self, source: str, slot_size: int):
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-codegen-") as directory:
            code_path = Path(directory) / "program-code.bin"
            data_path = Path(directory) / "program-data.bin"
            output, result, _ = run_source(
                systems_codegen_source(source, slot_size, code_path, data_path),
                file="<systems-codegen-port>",
            )
            self.assertTrue(result.ok, result.error)
            expected = expected_object(source, slot_size)
            self.assertEqual(code_path.read_bytes(), expected.code)
            self.assertEqual(data_path.read_bytes(), expected.data)
            self.assertEqual(output.splitlines(), native_rows(expected))

    def test_i386_control_flow_calls_text_and_memory_builtins(self):
        self._assert_parity(
            "task sum(a: Number, b: Number) -> Number {\n"
            "    entity result = a + b\n"
            "    when result > 0 { return result } else { return -result }\n"
            "}\n"
            "entity value = sum(3, 4)\n"
            "display \"native\"\n"
            "display \"native\"\n"
            "display value\n"
            "loop 2 { value += 1; when value == 8 { continue } }\n"
            "unsafe { entity pointer: Pointer = memory.alloc(16); memory.store(pointer, value); memory.store_byte(pointer, 65); entity byte = memory.load_byte(pointer); io.outb(233, byte); entity port = io.inb(233); entity loaded = memory.volatile_load(pointer); memory.volatile_store(pointer, loaded); memory.free(pointer) }\n",
            4,
        )

    def test_x86_64_wide_arithmetic_and_short_circuiting(self):
        self._assert_parity(
            "task adjust(value: Number) -> Number {\n"
            "    when value > 0 and not false { return value * 3 } else { return value / 2 }\n"
            "}\n"
            "entity result = adjust(4294967296)\n"
            "display result\n"
            "loop { when result >= 128 { break } result -= 1; continue }\n",
            8,
        )


if __name__ == "__main__":
    unittest.main()
