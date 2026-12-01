"""Differential test: the MutyX lexer port against the Python lexer.

``bootstrap/lexer.mtyx`` is a port of ``compiler/lexer.py``.  This test proves
the port rather than trusting it: both lexers scan the same bytes and their
token streams are compared as text, row for row.

What is compared
----------------
* token kind, line, column and byte offset — everything the parser consumes;
* the raw lexeme of every token, as code points (exact for NUL and Unicode);
* the decoded value of every TEXT token, as code points;
* the numeric value of every NUMBER token whose literal fits in signed 64-bit;
* the diagnostic code, line and column of every lexical error.

What is not compared, and why
-----------------------------
* Decimal token values.  Both sides parse IEEE-754 doubles, but the host
  formatter decides whether 1e300 prints as ``1e+300`` or ``1e+300`` with a
  different number of digits; that is a display concern, not a lexical one.
  The literal and its kind are compared, and the conversion itself runs.
* Diagnostic message wording.  The port carries the same messages, but Python
  renders characters with ``repr`` (``'\\u2713'``) where MutyX has no repr, so
  the harness compares the stable part: code, line, column.

Known, documented differences are listed in ``bootstrap/lexer.mtyx``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

from compiler.diagnostics import DiagnosticBag
from compiler.lexer import Lexer
from compiler.tokens import TokenType
from tests.support import ROOT

DRIVER = os.path.join(ROOT, "bootstrap", "lexdump.mtyx")
SKIP_PREFIXES = ("bootstrap/_probe",)

#: Sources that exercise the awkward corners of the scanner.
ADVERSARIAL: dict[str, str] = {
    "empty": "",
    "whitespace": "   \n\n\t\n\r\f\v",
    "operators": "+ - * / % = == != < <= > >= += -= *= /= %= & | ^ ~ << >> ->\n",
    "punctuation": "(){}[],:;.\n",
    "bang": "!x\n",
    "bang_equal": "a != b\n",
    "keywords": "entity display task when elsewhen else loop return include "
    "structure break continue each as unsafe and or not true false\n",
    "keyword_prefix": "entityx loopy return_value trueish\n",
    "number_malformed": "1abc 2_000 0x1F\n",
    "decimals": "3.14 1e9 2.5e-2 1E+3 1e 1e+ 1.5.6 42 007\n",
    "string_escapes": '"a\\nb\\tc\\rd\\0e\\\\f\\"g"\n',
    "string_bad_escape": '"a\\qb"\n',
    "string_unterminated": '"no closing quote\n',
    "string_at_eof": '"abc',
    "string_backslash_eof": '"abc\\',
    "string_newline": '"line one\nline two"\n',
    "comment_hash": "# comment\ndisplay 1\n",
    "comment_slash": "// comment\ndisplay 2\n",
    "comment_block": "/* block */ display 3\n",
    "comment_block_unterminated": "/* never closed\n",
    "comment_in_word": "a#b\n",
    "unicode_text": '"héllo ✓ 世界"\n',
    "unicode_identifier": "héllo = 1\n",
    "unicode_symbol": "✓ = 1\n",
    "unicode_digit": "٣ = 2\n",
    "combining_mark": "e\u0301 = 1\n",
    "nul_byte": "a\x00b\n",
    "crlf": "display 1\r\ndisplay 2\r\n",
    "lone_cr": "x\ry\n",
    "shifts": "a <<= b\na >>= b\n1 << 2\n",
    "dots": "...\n",
    "logic": "a && b || not c\n",
    "underscores": "_ = 3\nx_1 = 2\n__init = 4\n",
    "tabs": "when true {\n\tdisplay 1\n}\n",
    "long_number": "123456789012345678901234567890\n",
    "max_number": "9223372036854775807\n",
}


def render_python(path: str) -> str:
    """The same text ``bootstrap/lexdump.mtyx`` prints, from the Python lexer.

    The file is read exactly as ``compiler/pipeline.py`` reads it: text mode
    with ``utf-8-sig``, so a BOM is stripped and ``\r``/``\r\n`` are
    normalised to ``\n``. The MutyX lexer driver uses
    ``bootstrap/source.mtyx`` for the same compiler-source boundary;
    ``filesystem.read_text`` itself remains a plain UTF-8 read. Raw carriage
    returns are covered by ``RawTextTests``.
    """

    with open(path, "r", encoding="utf-8-sig") as handle:
        source = handle.read()
    return render_source(path, source)


def render_source(label: str, source: str) -> str:
    """Render a token stream in the harness format for *source*."""

    path = label
    diagnostics = DiagnosticBag(file=path, source=source)
    tokens = Lexer(source, file=path, diagnostics=diagnostics).tokenize()

    lines = [f"=== {path}"]
    for index, token in enumerate(tokens):
        lexeme = ",".join(str(ord(ch)) for ch in token.lexeme)
        row = (
            f"{index}|{token.type.name}|{token.line}|{token.column}|"
            f"{token.offset}|{lexeme}"
        )
        if token.type is TokenType.TEXT:
            row += "|" + ",".join(str(ord(ch)) for ch in str(token.value))
        elif token.type is TokenType.NUMBER and (
            len(token.lexeme) <= 18
            or (len(token.lexeme) == 19 and token.lexeme <= "9223372036854775807")
        ):
            row += "|" + str(token.value)
        lines.append(row)
    for diagnostic in diagnostics.errors:
        lines.append(f"ERR|{diagnostic.code}|{diagnostic.line}|{diagnostic.column}")
    return "\n".join(lines)


def run_port(paths: list[str] | None = None, text: str | None = None) -> str:
    environment = dict(os.environ)
    environment.pop("MUTYX_LEX_TEXT", None)
    if text is not None:
        environment["MUTYX_LEX_TEXT"] = text
    environment["MUTYX_LEX_FILES"] = "\n".join(paths or [])
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", "bootstrap/lexdump.mtyx"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX lexer failed to run:\n" + (result.stdout + result.stderr)[-3000:]
        )
    return result.stdout.rstrip("\n")


def compare(self: unittest.TestCase, paths: list[str]) -> None:
    expected = "\n".join(render_python(path) for path in paths)
    actual = run_port(paths)
    if actual == expected:
        return

    expected_lines = expected.split("\n")
    actual_lines = actual.split("\n")
    problems: list[str] = []
    for index in range(max(len(expected_lines), len(actual_lines))):
        want = expected_lines[index] if index < len(expected_lines) else "<missing>"
        got = actual_lines[index] if index < len(actual_lines) else "<missing>"
        if want != got:
            problems.append(f"line {index + 1}:\n  python: {want}\n  mutyx : {got}")
        if len(problems) == 10:
            break
    self.fail(
        f"the MutyX lexer and the Python lexer disagree on {len(problems)}+ rows\n"
        + "\n".join(problems)
    )


def repository_sources() -> list[str]:
    found: list[str] = []
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = sorted(
            directory
            for directory in dirs
            if directory not in {"__pycache__", ".git", "build"}
        )
        for name in sorted(files):
            path = os.path.join(base, name)
            relative = os.path.relpath(path, ROOT).replace(os.sep, "/")
            if not name.endswith(".mtyx"):
                continue
            if relative.startswith(SKIP_PREFIXES):
                continue
            found.append(relative)
    return found


class RepositorySourceTests(unittest.TestCase):
    def test_every_mutyx_source_tokenizes_identically(self):
        paths = repository_sources()
        self.assertGreater(len(paths), 30, "expected the whole .mtyx corpus")
        compare(self, paths)


def exercised() -> tuple[set[str], set[str]]:
    """Token kinds and diagnostic codes the differential corpus covers.

    The comparison is only a proof if the corpus actually reaches every
    branch: the repository sources contain no ``<<`` at all, so a port that
    swapped ``SHIFT_LEFT`` and ``SHIFT_RIGHT`` would pass a repo-only diff.
    """

    kinds: set[str] = set()
    codes: set[str] = set()

    def scan(label: str, source: str) -> None:
        diagnostics = DiagnosticBag(file=label, source=source)
        for token in Lexer(source, file=label, diagnostics=diagnostics).tokenize():
            kinds.add(token.type.name)
        for diagnostic in diagnostics.errors:
            codes.add(diagnostic.code)

    for path in repository_sources():
        with open(os.path.join(ROOT, path), "r", encoding="utf-8-sig") as handle:
            scan(path, handle.read())
    for name, source in ADVERSARIAL.items():
        scan(name, source)
    for name, source in RawTextTests.CASES.items():
        scan(name, source)
    return kinds, codes


class CoverageTests(unittest.TestCase):
    def test_the_corpus_exercises_every_token_kind(self):
        kinds, _ = exercised()
        missing = sorted({token_type.name for token_type in TokenType} - kinds)
        self.assertEqual(missing, [], "token kinds never compared by the port test")

    def test_the_corpus_exercises_every_lexical_diagnostic(self):
        _, codes = exercised()
        missing = sorted(
            {"MTX1001", "MTX1002", "MTX1003", "MTX1004", "MTX1005"} - codes
        )
        self.assertEqual(missing, [], "lexical diagnostics never compared")


class AsciiIdentifierTests(unittest.TestCase):
    """The production lexer is ASCII, as the language reference says.

    ``str.isalpha``/``isdigit`` are Unicode-aware, so before the port the
    Python lexer accepted an Arabic-Indic digit as the start of a number and a
    combining mark as an identifier character.  The bootstrap lexer cannot
    have CPython's Unicode tables, so both sides now follow the documented
    grammar and these tests pin the Python side.
    """

    @staticmethod
    def lex(source: str):
        diagnostics = DiagnosticBag(file="<ascii>", source=source)
        tokens = Lexer(source, file="<ascii>", diagnostics=diagnostics).tokenize()
        return tokens, diagnostics

    def test_an_accented_letter_is_not_an_identifier_character(self):
        tokens, diagnostics = self.lex("h\u00e9llo = 1\n")
        self.assertEqual(tokens[0].type.name, "IDENTIFIER")
        self.assertEqual(tokens[0].lexeme, "h")
        self.assertEqual([error.code for error in diagnostics.errors], ["MTX1001"])
        self.assertEqual(diagnostics.errors[0].column, 2)

    def test_a_non_ascii_digit_does_not_start_a_number(self):
        tokens, diagnostics = self.lex("\u0663 = 2\n")
        self.assertEqual(
            [token.type.name for token in tokens],
            ["EQUAL", "NUMBER", "EOF"],
        )
        self.assertEqual([error.code for error in diagnostics.errors], ["MTX1001"])

    def test_ascii_identifiers_still_lex(self):
        tokens, diagnostics = self.lex("x_1 __init a1b = 3\n")
        self.assertEqual(
            [token.lexeme for token in tokens[:3]], ["x_1", "__init", "a1b"]
        )
        self.assertFalse(diagnostics.has_errors())


class RawTextTests(unittest.TestCase):
    """The scanner itself, on text that file reading would normalise."""

    CASES = {
        "crlf": "display 1\r\ndisplay 2\r\n",
        "lone_cr": "x\ry\n",
        "form_feed": "a\f b\v c\n",
        "tabs_and_spaces": "a\tb  c\n",
        "no_trailing_newline": "display 1",
        "trailing_cr": "x\r",
    }

    def test_raw_text_tokenizes_identically(self):
        for name, source in self.CASES.items():
            with self.subTest(case=name):
                expected = render_source("<inline>", source)
                self.assertEqual(run_port(text=source), expected)


class AdversarialSourceTests(unittest.TestCase):
    def test_awkward_sources_tokenize_identically(self):
        with tempfile.TemporaryDirectory() as directory:
            paths: list[str] = []
            for name, source in ADVERSARIAL.items():
                path = os.path.join(directory, name + ".mtyx")
                with open(path, "w", encoding="utf-8", newline="") as handle:
                    handle.write(source)
                paths.append(path)
            compare(self, paths)


if __name__ == "__main__":
    unittest.main()
