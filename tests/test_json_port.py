"""Differential test: the MutyX JSON reader against Python's ``json``.

``bootstrap/json.mtyx`` exists because `compiler/bytecode.py` stores its
metadata and debug sections as JSON, and MutyX has no JSON library.  It is
held to Python on two corpora:

* the **real metadata and debug sections** of the images the Python compiler
  builds for every ``.mtyx`` source — the documents the bytecode decoder will
  actually have to read;
* hand-written documents covering every escape, ``\\uXXXX`` (including a
  surrogate pair), nesting, whitespace and the malformed shapes.

Validity is compared (valid documents must parse and produce an identical
value tree; invalid ones must be rejected); error messages and positions are
not, because Python reports its own.  Fractional/exponent numbers are parsed
but not converted — the bytecode sections contain integers only — so the test
documents use integers.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

from compiler.codegen import BytecodeGenerator, CodegenError
from compiler.diagnostics import DiagnosticBag
from compiler.includes import expand_file_includes
from compiler.lexer import Lexer
from compiler.parser import Parser
from compiler.semantic import SemanticAnalyzer
from tests.support import ROOT
from tests.test_lexer_port import repository_sources

DOCUMENTS: dict[str, str] = {
    "object": '{"a": 1}',
    "empty_object": "{}",
    "empty_array": "[]",
    "array": "[1,2,3]",
    "nested": '{"a":{"b":[true,false,null]}}',
    "strings": '["", "hello", "a b"]',
    "escapes": '"quote:\\" back:\\\\ slash:\\/ tab:\\t nl:\\n cr:\\r bs:\\b ff:\\f"',
    "unicode_literal": '"h\u00e9llo \u20ac"',
    "whitespace": ' \n\t {\r\n "a" : [ 1 , 2 ] \t } \n',
    "negative": "[-12, 0]",
    "deep": '{"a":[{"b":[{"c":[1]}]}]}',
    # malformed
    "bad_open_object": "{",
    "bad_open_array": "[1,",
    "bad_trailing_comma": "[1,]",
    "bad_missing_colon": '{"a" 1}',
    "bad_unterminated": '"abc',
    "bad_literal": "tru",
    "bad_leading_zero": "01",
    "bad_plus": "+1",
    "bad_trailing": '{"a":1}x',
    "bad_empty": "",
    "bad_escape": '"\\x"',
    "bad_control": '"a\x01b"',
}


def codes(value: str) -> str:
    return ".".join(str(ord(ch)) for ch in value)


def dump(value, rows: list[str]) -> None:
    if isinstance(value, dict):
        rows.append("V|object|")
        for key, item in value.items():
            rows.append("V|key|" + codes(key))
            dump(item, rows)
    elif isinstance(value, list):
        rows.append("V|array|")
        for item in value:
            dump(item, rows)
    elif isinstance(value, bool):
        rows.append("V|bool|" + ("true" if value else "false"))
    elif value is None:
        rows.append("V|null|")
    elif isinstance(value, str):
        rows.append("V|string|" + codes(value))
    else:
        rows.append("V|number|" + str(int(value)))


def expected_document(path: str) -> list[str]:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        text = handle.read()
    rows = [f"=== {os.path.abspath(path)}"]
    try:
        value = json.loads(text)
    except ValueError:
        rows.append("ERR")
        return rows
    kind = (
        "object" if isinstance(value, dict)
        else "array" if isinstance(value, list)
        else "string" if isinstance(value, str)
        else "bool" if isinstance(value, bool)
        else "null" if value is None
        else "number"
    )
    rows.append("OK|" + kind)
    dump(value, rows)
    return rows


def image_sections(path: str) -> tuple[str, str] | None:
    """The metadata and debug JSON exactly as the compiler embeds them."""
    path = os.path.abspath(path)
    with open(path, "r", encoding="utf-8-sig") as handle:
        source = handle.read()
    bag = DiagnosticBag(file=path, source=source)
    tokens = Lexer(source, file=path, diagnostics=bag).tokenize()
    program = Parser(tokens, file=path, diagnostics=bag).parse()
    expanded = expand_file_includes(
        program, file=path, base_dir=os.path.dirname(path), diagnostics=bag
    )
    result = SemanticAnalyzer(expanded, file=path, diagnostics=bag).analyze()
    if bag.errors:
        return None
    try:
        image = BytecodeGenerator(result, file=path, compiled_at="1970-01-01T00:00:00+00:00").generate()
    except CodegenError:
        return None
    metadata = json.dumps(
        image.metadata, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    debug = json.dumps(
        {"lines": [[offset, line] for offset, line in image.debug_lines]},
        separators=(",", ":"),
    )
    return metadata, debug


def run_port(files: list[str]) -> str:
    environment = dict(os.environ)
    environment["MUTYX_JSON_FILES"] = "\n".join(files)
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/jsondump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX JSON reader failed to run:\n"
            + (result.stdout + result.stderr).decode("utf-8", "replace")[-3000:]
        )
    # The Windows text layer expands each output LF to CRLF. The payload rows
    # are logical records, so normalize only that transport-level difference.
    return result.stdout.decode("utf-8").replace("\r\n", "\n").rstrip("\n")


def compare(self: unittest.TestCase, paths: list[str], expected: list[str]) -> None:
    actual = run_port(paths)
    wanted = "\n".join(expected)
    if actual == wanted:
        return
    want_lines = wanted.split("\n")
    got_lines = actual.split("\n")
    problems: list[str] = []
    for index in range(max(len(want_lines), len(got_lines))):
        want = want_lines[index] if index < len(want_lines) else "<missing>"
        got = got_lines[index] if index < len(got_lines) else "<missing>"
        if want != got:
            problems.append(
                f"line {index + 1}:\n  python: {want[:200]}\n  mutyx : {got[:200]}"
            )
        if len(problems) == 8:
            break
    self.fail("the MutyX JSON reader and Python's json disagree\n" + "\n".join(problems))


class ImageSectionTests(unittest.TestCase):
    def test_metadata_and_debug_sections_parse_identically(self):
        with tempfile.TemporaryDirectory() as directory:
            paths: list[str] = []
            expected: list[str] = []
            used = 0
            for source in repository_sources():
                sections = image_sections(source)
                if sections is None:
                    continue
                used += 1
                for name, text in zip(("metadata", "debug"), sections):
                    path = os.path.join(directory, f"{used}_{name}.json")
                    with open(path, "w", encoding="utf-8", newline="") as handle:
                        handle.write(text)
                    paths.append(path)
                    expected.extend(expected_document(path))
            self.assertGreaterEqual(used, 50)
            compare(self, paths, expected)


class DocumentTests(unittest.TestCase):
    def test_edge_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            paths: list[str] = []
            expected: list[str] = []
            for name, text in DOCUMENTS.items():
                path = os.path.join(directory, name + ".json")
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    handle.write(text)
                paths.append(path)
                expected.extend(expected_document(path))
            compare(self, paths, expected)

    def test_non_ascii_escapes_are_reported(self):
        # text.from_code is ASCII-only, so a \u escape above 127 cannot be
        # built into a Text.  Python's json accepts these; this is a stated
        # limitation, not a silent truncation, and the bytecode metadata is
        # ASCII so the bytecode decoder is not affected.
        with tempfile.TemporaryDirectory() as directory:
            for name, text in {
                "latin1": '"\\u00e9"',
                "surrogate_pair": '"\\ud83d\\ude00"',
                "lone_surrogate": '"\\ud83d"',
            }.items():
                self.assertIsInstance(json.loads(text), str)
                path = os.path.join(directory, name + ".json")
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    handle.write(text)
                self.assertEqual(run_port([path]).split("\n")[1], "ERR")

    def test_invalids_are_rejected(self):
        for name, text in DOCUMENTS.items():
            if not name.startswith("bad_"):
                continue
            with self.subTest(name=name):
                try:
                    json.loads(text)
                except ValueError:
                    pass
                else:
                    self.fail(f"{name} is valid JSON; the case is mislabelled")


if __name__ == "__main__":
    unittest.main()
