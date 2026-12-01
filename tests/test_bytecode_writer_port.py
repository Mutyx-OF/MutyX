"""Differential test: the MutyX bytecode writer against Python's ``to_bytes``.

``bootstrap/bytecode.mtyx`` ports the writing half of ``compiler/bytecode.py``:
``BytecodeProgram.to_bytes`` with its constant encoding (``_encode_constant``),
function encoding (``_encode_function``), canonical metadata/debug JSON, header,
CRC-32 and trailer.

The proof has the same shape as ``tests/test_bytecode_port.py``: every image the
Python compiler produces for the repository is loaded by the MutyX port from the
image file and written back, and the bytes are compared with Python writing the
image it loaded from that same file.  The test first asserts that Python's own
load/write round trip is an identity for these images, so the comparison is also
against the compiler's original bytes, not only against Python's re-encoding.

The adversarial images widen the coverage past what the corpus happens to
contain:

* every constant tag with edge values - ``INT64_MIN``/``INT64_MAX``, negative
  zero, a subnormal, the largest finite double, both infinities, the empty
  Text, ``U+0000``, all of ASCII 0..127, and multi-byte UTF-8 (2, 3 and 4
  bytes) - so the Text path is proven to encode UTF-8, not just copy bytes;
* every function type code: the six primitives, ``T[]`` as List, a declared
  structure as Struct, and a 300-character name;
* a non-default header: entry function 1 of 2, flags 0x10, and format 1.3 /
  runtime 1.7, all of which the loader accepts and the writer must preserve;
* metadata that must be re-sorted, with duplicate keys collapsing to the last
  value (what ``json.loads`` does), the five short escapes, ``\\u00xx`` control
  escapes, raw DEL, nesting, empty containers, booleans, nulls and negative
  integers;
* images whose metadata and debug sections are empty, which Python writes back
  as ``{}`` and ``{"lines":[]}``.

One case is refused rather than approximated: a fractional number in the
metadata.  ``json.dumps`` re-renders a float with Python's ``repr`` and MutyX
has no equivalent formatter, so the port reports MTX3013 instead of producing
different bytes.  ``compiler/codegen.py`` only ever emits strings, arrays,
objects and integers, so no image in the tree is affected.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

from compiler.bytecode import HEADER, BytecodeProgram, FunctionInfo
from tests.support import ROOT
from tests.test_bytecode_port import assemble, build, build_text
from tests.test_lexer_port import repository_sources

#: Bytes per ``B|`` row; the driver prints the same 64-byte rows.
CHUNK = 64
DRIVER = os.path.join(ROOT, "bootstrap", "bytewrite.mtyx")


def write(directory: str, name: str, data: bytes) -> str:
    path = os.path.join(directory, name + ".mtyxc")
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def expected_rows(path: str) -> list[str]:
    """The rows ``bootstrap/bytewrite.mtyx`` must print for *path*."""
    with open(path, "rb") as handle:
        data = handle.read()
    written = BytecodeProgram.from_bytes(data).to_bytes()
    rows = [f"=== {path}"]
    for offset in range(0, len(written), CHUNK):
        rows.append(f"B|{offset}|{written[offset:offset + CHUNK].hex()}")
    return rows


def run_port(paths: list[str]) -> list[str]:
    environment = dict(os.environ)
    environment["MUTYX_BYTES_WRITE_FILES"] = "\n".join(paths)
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/bytewrite.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        timeout=1800,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX bytecode writer failed to run:\n"
            + (result.stdout + result.stderr).decode("utf-8", "replace")[-4000:]
        )
    # Windows text-mode stdout turns every "\n" into "\r\n"; the compare is
    # about the image bytes, not the host's line terminator.
    return result.stdout.decode("utf-8").replace("\r\n", "\n").rstrip("\n").split(
        "\n"
    )


def compare(case: unittest.TestCase, paths: list[str]) -> None:
    wanted: list[str] = []
    for path in paths:
        wanted.extend(expected_rows(path))
    actual = run_port(paths)
    if actual == wanted:
        return

    problems: list[str] = []
    for index in range(max(len(wanted), len(actual))):
        want = wanted[index] if index < len(wanted) else "<missing>"
        got = actual[index] if index < len(actual) else "<missing>"
        if want != got:
            if want.startswith("B|") and got.startswith("B|"):
                want, got = want[:160], got[:160]
            problems.append(
                f"line {index + 1}:\n  python: {want[:300]}\n  mutyx : {got[:300]}"
            )
        if len(problems) == 6:
            break
    case.fail("the MutyX bytecode writer and Python disagree\n" + "\n".join(problems))


class RepositoryImageTests(unittest.TestCase):
    def test_every_compiled_image_is_written_identically(self):
        tags: set[str] = set()
        multibyte = 0
        with tempfile.TemporaryDirectory() as directory:
            paths: list[str] = []
            for index, source in enumerate(repository_sources()):
                program = build(source)
                data = program.to_bytes()
                # Python's model and its writer are a fixed point, so equality
                # with from_bytes(data).to_bytes() is equality with the
                # compiler's image as well.
                self.assertEqual(
                    BytecodeProgram.from_bytes(data).to_bytes(),
                    data,
                    f"{source}: Python's load/write round trip is not an identity",
                )
                for value in program.constants:
                    if isinstance(value, bool):
                        tags.add("bool")
                    elif isinstance(value, int):
                        tags.add("number")
                    elif isinstance(value, float):
                        tags.add("decimal")
                    else:
                        tags.add("text")
                        if any(ord(ch) > 127 for ch in value):
                            multibyte += 1
                paths.append(write(directory, f"img{index}", data))

            self.assertGreaterEqual(len(paths), 50)
            self.assertEqual(tags, {"number", "decimal", "text", "bool"})
            self.assertGreater(
                multibyte, 0, "the UTF-8 Text encoding would not be exercised"
            )
            compare(self, paths)


class ConstantEncodingTests(unittest.TestCase):
    def test_every_constant_shape(self):
        tiny = build_text("display 1\n")
        constants = [
            1,
            -(2**63),
            2**63 - 1,
            0,
            -1,
            0.0,
            -0.0,
            1.5,
            -1.5,
            5e-324,
            1.7976931348623157e308,
            float("inf"),
            float("-inf"),
            "",
            "\x00",
            "".join(chr(code) for code in range(128)),
            "\u03c0x\u00b2\u221a",
            "\U0001f600",
            True,
            False,
        ]
        image = BytecodeProgram(
            constants=constants,
            functions=list(tiny.functions),
            code=tiny.code,
            entry=tiny.entry,
            metadata=tiny.metadata,
            debug_lines=list(tiny.debug_lines),
        )
        with tempfile.TemporaryDirectory() as directory:
            compare(self, [write(directory, "constants", image.to_bytes())])


class FunctionEncodingTests(unittest.TestCase):
    def test_every_type_code_and_a_long_name(self):
        tiny = build_text("display 1\n")
        name = "typed_" + "x" * 300
        params = [
            "Number",
            "Decimal",
            "Text",
            "Boolean",
            "Any",
            "Void",
            "Number[]",
            "S",
        ]
        metadata = dict(tiny.metadata)
        metadata["structs"] = [{"name": "S", "fields": [["x", "Number"]]}]
        metadata["functions"] = [{"name": name, "params": params, "returns": "S"}]
        function = FunctionInfo(
            name=name,
            kind=1,
            param_types=list(params),
            return_type="S",
            code_offset=0,
            code_length=len(tiny.code),
            max_locals=tiny.functions[0].max_locals,
            max_stack=tiny.functions[0].max_stack,
        )
        image = BytecodeProgram(
            constants=list(tiny.constants),
            functions=[function],
            code=tiny.code,
            entry=0,
            metadata=metadata,
            debug_lines=[],
        )
        data = image.to_bytes()
        # The compound names are restored from the metadata function table, so
        # the writer must see "Number[]" (code 7) and "S" (code 8), not the
        # bare "List"/"Struct" names the table can only code.
        self.assertEqual(
            BytecodeProgram.from_bytes(data).functions[0].param_types, params
        )
        with tempfile.TemporaryDirectory() as directory:
            compare(self, [write(directory, "functions", data)])


class HeaderEncodingTests(unittest.TestCase):
    def test_non_default_entry_flags_and_minor_versions(self):
        tiny = build_text("display 1\n")
        script = tiny.functions[0]
        length = len(tiny.code)
        functions = [
            FunctionInfo(
                name="__script__",
                kind=0,
                param_types=[],
                return_type="Void",
                code_offset=0,
                code_length=length,
                max_locals=script.max_locals,
                max_stack=script.max_stack,
            ),
            FunctionInfo(
                name="second",
                kind=1,
                param_types=[],
                return_type="Void",
                code_offset=length,
                code_length=length,
                max_locals=script.max_locals,
                max_stack=script.max_stack,
            ),
        ]
        image = BytecodeProgram(
            constants=list(tiny.constants),
            functions=functions,
            code=tiny.code + tiny.code,
            entry=1,
            metadata=tiny.metadata,
            debug_lines=list(tiny.debug_lines),
            format_version=(1, 3),
            runtime_version=(1, 7),
            flags=0x10,
        )
        data = image.to_bytes()
        header = HEADER.unpack_from(data, 0)
        self.assertEqual(header[1:6], (1, 3, 1, 7, 0x10))
        self.assertEqual((header[6], header[7], header[8]), (1, 2, 1))
        self.assertEqual(header[9], len(tiny.code) * 2)

        loaded = BytecodeProgram.from_bytes(data)
        self.assertEqual(loaded.format_version, (1, 3))
        self.assertEqual(loaded.runtime_version, (1, 7))
        self.assertEqual(loaded.flags, 0x10)
        self.assertEqual(loaded.entry, 1)
        self.assertEqual(loaded.to_bytes(), data)
        with tempfile.TemporaryDirectory() as directory:
            compare(self, [write(directory, "header", data)])


class MetadataEncodingTests(unittest.TestCase):
    def test_canonical_json(self):
        tiny = build_text("display 1\n")
        value = {
            "z": [1, None, True, False, {"b": "x", "a": ""}],
            "A": "q\"b\\n\n\t\b\f\r\x01\x1f\x7f",
            "_k": -5,
            "0": 0,
            "empty_object": {},
            "empty_array": [],
            "nested": [[], {}, [{"deep": "v"}]],
        }
        # ensure_ascii=True forces \uXXXX escapes and indent=1 adds whitespace,
        # so the port has to decode and re-render the document, not copy it.
        raw = json.dumps(value, ensure_ascii=True, indent=1).encode("utf-8")
        canonical = json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        data = assemble(tiny, metadata=raw, debug=b"")
        self.assertEqual(
            BytecodeProgram.from_bytes(data).to_bytes(),
            assemble(tiny, metadata=canonical, debug=b'{"lines":[]}'),
        )
        with tempfile.TemporaryDirectory() as directory:
            compare(self, [write(directory, "metadata", data)])

    def test_duplicate_keys_take_the_last_value(self):
        tiny = build_text("display 1\n")
        data = assemble(tiny, metadata=b'{"a":1,"a":2,"b":{"x":1,"x":2}}')
        expected = BytecodeProgram.from_bytes(data).to_bytes()
        self.assertEqual(
            BytecodeProgram.from_bytes(expected).metadata, {"a": 2, "b": {"x": 2}}
        )
        with tempfile.TemporaryDirectory() as directory:
            compare(self, [write(directory, "duplicates", data)])

    def test_empty_sections_are_written_back_canonically(self):
        tiny = build_text("display 1\n")
        data = assemble(tiny, metadata=b"", debug=b"")
        program = BytecodeProgram.from_bytes(data)
        self.assertEqual(program.metadata, {})
        self.assertEqual(program.debug_lines, [])
        self.assertEqual(
            program.to_bytes(), assemble(tiny, metadata=b"{}", debug=b'{"lines":[]}')
        )
        with tempfile.TemporaryDirectory() as directory:
            compare(self, [write(directory, "empty", data)])

    def test_fractional_metadata_is_refused(self):
        tiny = build_text("display 1\n")
        data = assemble(tiny, metadata=b'{"x":1.5}')
        # Python round-trips it; the port cannot reproduce repr(float) and says
        # so instead of emitting a different image.
        self.assertEqual(BytecodeProgram.from_bytes(data).to_bytes(), data)
        with tempfile.TemporaryDirectory() as directory:
            path = write(directory, "fractional", data)
            self.assertEqual(run_port([path]), [f"=== {path}", "ERR|MTX3013"])


if __name__ == "__main__":
    unittest.main()
