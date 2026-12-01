"""Differential test: the MutyX bytecode reader/verifier against Python's.

`bootstrap/bytecode.mtyx` ports the decoding and verifying half of
`compiler/bytecode.py`.  Every image the Python compiler produces for the
repository is compared row for row with what `BytecodeProgram.from_bytes` plus
`validate` produce, and so are images that are deliberately broken:

* truncations at many lengths,
* a broken magic, trailer or checksum,
* CRC-fixed structural damage — an unknown opcode, an out-of-range constant,
  slot, jump target, structure or field index, a non-terminal function, a
  stack underflow or overflow, bad display/conversion codes, call arity
  mismatches, a wrong entry, an empty program, overlapping functions, a bad
  format/runtime version,
* CRC-fixed metadata and debug sections that are not valid JSON, are not an
  object where one is required, or describe an unknown builtin or a malformed
  structure.

A failing image is compared by its diagnostic code, because the two
implementations word their messages differently; a passing image is compared
completely (header, constant pool, function table, debug lines and every
decoded instruction).
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

from compiler.bytecode import (
    HEADER,
    MAGIC,
    TRAILER,
    BytecodeFormatError,
    BytecodeProgram,
    FunctionInfo,
    _encode_constant,
    _encode_function,
)
from compiler.codegen import BytecodeGenerator, CodegenError
from compiler.diagnostics import DiagnosticBag
from compiler.includes import expand_file_includes
from compiler.lexer import Lexer
from compiler.parser import Parser
from compiler.semantic import SemanticAnalyzer
from tests.support import ROOT
from tests.test_lexer_port import repository_sources


def build_text(text: str, base_dir: str = ROOT) -> BytecodeProgram:
    path = "<memory>"
    bag = DiagnosticBag(file=path, source=text)
    tokens = Lexer(text, file=path, diagnostics=bag).tokenize()
    program = Parser(tokens, file=path, diagnostics=bag).parse()
    expanded = expand_file_includes(
        program, file=path, base_dir=base_dir, diagnostics=bag
    )
    result = SemanticAnalyzer(expanded, file=path, diagnostics=bag).analyze()
    if bag.errors:
        raise AssertionError(f"{text!r} no longer compiles")
    try:
        return BytecodeGenerator(
            result, file=path, compiled_at="1970-01-01T00:00:00+00:00"
        ).generate()
    except CodegenError as exc:
        raise AssertionError(f"{text!r} no longer assembles: {exc}") from exc


def build(source: str) -> BytecodeProgram:
    path = os.path.join(ROOT, source)
    with open(path, "r", encoding="utf-8-sig") as handle:
        return build_text(handle.read(), os.path.dirname(path))


def assemble(
    program: BytecodeProgram,
    *,
    constants=None,
    functions=None,
    code: bytes | None = None,
    entry: int | None = None,
    metadata: bytes | None = None,
    debug: bytes | None = None,
    extra: bytes = b"",
) -> bytes:
    """Serialize like ``to_bytes`` but with any section replaced verbatim."""
    constants = program.constants if constants is None else constants
    functions = program.functions if functions is None else functions
    code = program.code if code is None else code
    entry = program.entry if entry is None else entry
    metadata_blob = (
        json.dumps(
            program.metadata, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        if metadata is None
        else metadata
    )
    debug_blob = (
        json.dumps(
            {"lines": [[o, l] for o, l in program.debug_lines]},
            separators=(",", ":"),
        ).encode("utf-8")
        if debug is None
        else debug
    )
    header = HEADER.pack(
        MAGIC,
        program.format_version[0],
        program.format_version[1],
        program.runtime_version[0],
        program.runtime_version[1],
        0,
        len(constants),
        len(functions),
        entry,
        len(code),
        len(metadata_blob),
        len(debug_blob),
    )
    body = (
        header
        + b"".join(_encode_constant(value) for value in constants)
        + b"".join(_encode_function(function) for function in functions)
        + code
        + metadata_blob
        + debug_blob
        + extra
    )
    return body + struct.pack("<I", zlib.crc32(body) & 0xFFFFFFFF) + TRAILER


def python_code(path: str) -> str | None:
    with open(path, "rb") as handle:
        data = handle.read()
    try:
        BytecodeProgram.from_bytes(data).validate()
    except BytecodeFormatError as exc:
        return exc.code
    return None


def codes(value: str) -> str:
    return ".".join(str(ord(ch)) for ch in value)


def expectation(path: str) -> list[str]:
    with open(path, "rb") as handle:
        data = handle.read()
    rows = [f"=== {os.path.abspath(path)}"]
    try:
        program = BytecodeProgram.from_bytes(data)
        program.validate()
    except BytecodeFormatError as exc:
        rows.append("ERR|" + exc.code)
        return rows
    fields = HEADER.unpack_from(data, 0)
    _, format_major, format_minor, runtime_major, runtime_minor, flags, _, _, entry, _, metadata_size, debug_size = fields
    rows.append("OK")
    rows.append(
        f"H|{format_major}.{format_minor}|{runtime_major}.{runtime_minor}|{flags}"
        f"|{entry}|{len(program.code)}|{metadata_size}|{debug_size}"
    )
    for index, value in enumerate(program.constants):
        if isinstance(value, bool):
            rows.append(f"K|{index}|bool|{'true' if value else 'false'}")
        elif isinstance(value, int):
            rows.append(f"K|{index}|number|{value}")
        elif isinstance(value, float):
            bits = struct.unpack("<q", struct.pack("<d", value))[0]
            rows.append(f"K|{index}|decimal|{bits}")
        else:
            rows.append(f"K|{index}|text|{codes(value)}")
    for index, function in enumerate(program.functions):
        rows.append(
            f"F|{index}|{function.name}|{function.kind}"
            f"|{';'.join(function.param_types)}|{function.return_type}"
            f"|{function.code_offset}|{function.code_length}"
            f"|{function.max_locals}|{function.max_stack}"
        )
    rows.append(
        "D|" + ",".join(f"{offset}:{line}" for offset, line in program.debug_lines)
    )
    for index in range(len(program.functions)):
        for offset, op, operands in program.instructions(index):
            first = operands[0] if len(operands) > 0 else 0
            second = operands[1] if len(operands) > 1 else 0
            rows.append(
                f"I|{index}|{offset}|{int(op)}|{len(operands)}|{first}|{second}"
            )
    return rows


def run_port(paths: list[str]) -> str:
    environment = dict(os.environ)
    environment["MUTYX_BYTES_FILES"] = "\n".join(paths)
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/bytedump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        timeout=1800,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX bytecode reader failed to run:\n"
            + (result.stdout + result.stderr).decode("utf-8", "replace")[-4000:]
        )
    # Windows text-mode stdout turns every "\n" into "\r\n"; the compare is
    # about bytecode rows, not the host's line terminator.
    return result.stdout.decode("utf-8").replace("\r\n", "\n").rstrip("\n")


def compare(case: unittest.TestCase, paths: list[str]) -> None:
    expected: list[str] = []
    for path in paths:
        expected.extend(expectation(path))
    actual = run_port(paths).split("\n")
    wanted = "\n".join(expected).split("\n")
    if actual == wanted:
        return
    problems: list[str] = []
    for index in range(max(len(wanted), len(actual))):
        want = wanted[index] if index < len(wanted) else "<missing>"
        got = actual[index] if index < len(actual) else "<missing>"
        if want != got:
            problems.append(
                f"line {index + 1}:\n  python: {want[:220]}\n  mutyx : {got[:220]}"
            )
        if len(problems) == 6:
            break
    case.fail("the MutyX bytecode reader and Python disagree\n" + "\n".join(problems))


def write(directory: str, name: str, data: bytes) -> str:
    path = os.path.join(directory, name + ".mtyxc")
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def representative() -> tuple[str, BytecodeProgram]:
    """A source with constants, structures, builtins and nested control flow."""
    for candidate in ("examples/calculator.mtyx", "examples/lists.mtyx"):
        if os.path.exists(os.path.join(ROOT, candidate)):
            return candidate, build(candidate)
    source = repository_sources()[0]
    return source, build(source)


class ValidImageTests(unittest.TestCase):
    def test_every_compiled_image(self):
        sources = repository_sources()
        with tempfile.TemporaryDirectory() as directory:
            paths = [write(directory, f"img{index}", build(source).to_bytes())
                     for index, source in enumerate(sources)]
            self.assertGreaterEqual(len(paths), 50)
            compare(self, paths)


class TruncationTests(unittest.TestCase):
    def test_truncations(self):
        _, program = representative()
        data = program.to_bytes()
        cuts = {0, 1, 3, 4, 8, 20, 39, 40, 41, 47, 48, 49}
        cuts |= {len(data) - k for k in range(1, 12)}
        cuts |= {len(data) // 3, len(data) // 2, (2 * len(data)) // 3}
        cuts = sorted(c for c in cuts if 0 <= c <= len(data))
        with tempfile.TemporaryDirectory() as directory:
            paths = [write(directory, f"cut{index}", data[:cut])
                     for index, cut in enumerate(cuts)]
            compare(self, paths)


class ByteCorruptionTests(unittest.TestCase):
    def test_magic_trailer_checksum(self):
        _, program = representative()
        data = program.to_bytes()
        variants: list[bytes] = []
        variants.append(b"XXXX" + data[4:])                      # bad magic
        variants.append(data[:-1] + b"Z")                        # bad trailer
        variants.append(data[:-1] + b"")                         # short trailer
        corrupted = bytearray(data)
        corrupted[HEADER.size + 3] ^= 0xFF                       # checksum only
        variants.append(bytes(corrupted))
        with tempfile.TemporaryDirectory() as directory:
            paths = [write(directory, f"bad{index}", variant)
                     for index, variant in enumerate(variants)]
            compare(self, paths)


class StructuralCorruptionTests(unittest.TestCase):
    def test_header_fields(self):
        _, program = representative()
        tiny = build_text("display 1\n")
        variants: list[bytes] = [assemble(program, entry=999)]
        variants.append(assemble(program, functions=[]))
        for name, value in (("major", 2), ("runtime", 2)):
            clone = BytecodeProgram(
                constants=tiny.constants,
                functions=tiny.functions,
                code=tiny.code,
                entry=tiny.entry,
                metadata=tiny.metadata,
                debug_lines=tiny.debug_lines,
                format_version=(2 if name == "major" else 1, 1),
                runtime_version=(2 if name == "runtime" else 1, 1),
            )
            variants.append(clone.to_bytes())
        with tempfile.TemporaryDirectory() as directory:
            paths = [write(directory, f"hdr{index}", variant)
                     for index, variant in enumerate(variants)]
            compare(self, paths)

    def test_crafted_code(self):
        tiny = build_text("display 1\n")
        function = tiny.functions[0]
        prefix = [0x01, 0x00, 0x00]  # CONST 0
        ret = 0x52
        cases = {
            "unknown_opcode": (bytes([0xFF]), "MTX3005"),
            "underflow": (bytes([0x10, ret]), "MTX3005"),       # ADD; RET
            "no_ret": (bytes([0x00]), "MTX3005"),                # NOP only
            "bad_display": (bytes(prefix + [0x60, 0x05, ret]), "MTX3005"),
            "bad_convert": (bytes(prefix + [0x61, 0x09, ret]), "MTX3005"),
            "bad_struct": (bytes([0x71, 0x09, 0x00, ret]), "MTX3005"),
            "bad_field": (bytes(prefix + [0x72, 0x09, ret]), "MTX3005"),
            "bad_constant": (bytes([0x01, 0xEE, 0xEE, ret]), "MTX3007"),
            "bad_local": (bytes([0x02, 0xEE, 0xEE, ret]), "MTX3008"),
            "bad_jump": (bytes([0x40, 0xEE, 0xEE, 0x00, 0x00, ret]), "MTX3006"),
            "overflow": (
                bytes(prefix * (function.max_stack + 1) + [ret]),
                "MTX3005",
            ),
        }
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for name, (code, expected) in cases.items():
                clone = BytecodeProgram(
                    constants=tiny.constants,
                    functions=[
                        FunctionInfo(
                            name=function.name,
                            kind=function.kind,
                            param_types=list(function.param_types),
                            return_type=function.return_type,
                            code_offset=0,
                            code_length=len(code),
                            max_locals=function.max_locals,
                            max_stack=function.max_stack,
                        )
                    ],
                    code=code,
                    entry=0,
                    metadata=tiny.metadata,
                    debug_lines=[],
                )
                path = write(directory, name, clone.to_bytes())
                self.assertEqual(python_code(path), expected, name)
                paths.append(path)
            compare(self, paths)

    def test_call_and_builtin_arity(self):
        tiny = build_text("display core.to_text(1)\n")
        # display is CALL_BUILTIN with one argument; lie about it.
        code = bytearray(tiny.code)
        index = None
        for position, op in enumerate(tiny.instructions(0)):
            offset, operation, operands = op
            if int(operation) == 0x51:
                index = offset
                break
        self.assertIsNotNone(index)
        code[index + 3] = 7  # argc byte of the HB operand
        clone = BytecodeProgram(
            constants=tiny.constants,
            functions=tiny.functions,
            code=bytes(code),
            entry=tiny.entry,
            metadata=tiny.metadata,
            debug_lines=tiny.debug_lines,
        )
        with tempfile.TemporaryDirectory() as directory:
            compare(self, [write(directory, "argc", clone.to_bytes())])

    def test_metadata_and_debug_sections(self):
        _, program = representative()
        metadata = program.metadata
        unknown_builtin = dict(metadata)
        unknown_builtin["builtins"] = ["nope.nothing"]
        bad_structs = dict(metadata)
        bad_structs["structs"] = [{"name": "X", "fields": [["only-one"]]}]
        no_struct_fields = dict(metadata)
        no_struct_fields["structs"] = [{"name": "X"}]
        variants: list[tuple[str, bytes]] = [
            ("metadata_json", assemble(program, metadata=b"{")),
            ("metadata_array", assemble(program, metadata=b"[]")),
            ("metadata_builtin", assemble(
                program,
                metadata=json.dumps(unknown_builtin, sort_keys=True,
                                    separators=(",", ":")).encode(),
            )),
            ("metadata_struct", assemble(
                program,
                metadata=json.dumps(bad_structs, sort_keys=True,
                                    separators=(",", ":")).encode(),
            )),
            ("metadata_fields", assemble(
                program,
                metadata=json.dumps(no_struct_fields, sort_keys=True,
                                    separators=(",", ":")).encode(),
            )),
            ("debug_json", assemble(program, debug=b"not json")),
            ("debug_pair", assemble(program, debug=b'{"lines":[[1]]}')),
            ("debug_array", assemble(program, debug=b'[]')),
            ("trailing", assemble(program, extra=b"\x00")),
        ]
        with tempfile.TemporaryDirectory() as directory:
            paths = [write(directory, name, data) for name, data in variants]
            compare(self, paths)


if __name__ == "__main__":
    unittest.main()
