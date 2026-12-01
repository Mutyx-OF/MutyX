"""The MutyX lexer: source text -> token stream.

Lexical rules (see docs/language.md):

* Comments: ``#`` to end of line, ``//`` to end of line, ``/* ... */`` block.
* Number literal: ``42`` -> Number, ``3.14`` / ``1e9`` -> Decimal.
* Text literal: double quoted, escapes ``\\n \\t \\r \\\\ \\" \\0``.
* Keywords are lowercase; identifiers are ``[A-Za-z_][A-Za-z0-9_]*``.
* The language has no significant indentation; blocks use braces.
"""

from __future__ import annotations

from .diagnostics import (
    MTX_INVALID_CHARACTER,
    MTX_INVALID_ESCAPE,
    MTX_MALFORMED_NUMBER,
    MTX_UNTERMINATED_COMMENT,
    MTX_UNTERMINATED_STRING,
    DiagnosticBag,
)
from .tokens import KEYWORDS, Token, TokenType

_SINGLE_CHAR = {
    "(": TokenType.LPAREN,
    ")": TokenType.RPAREN,
    "{": TokenType.LBRACE,
    "}": TokenType.RBRACE,
    ",": TokenType.COMMA,
    ":": TokenType.COLON,
    ";": TokenType.SEMICOLON,
    ".": TokenType.DOT,
    "[": TokenType.LBRACKET,
    "]": TokenType.RBRACKET,
}

#: Character classes are ASCII only, because that is what the language
#: reference specifies (``[A-Za-z_][A-Za-z0-9_]*``).  ``str.isalpha`` and
#: ``str.isdigit`` are Unicode-aware, so relying on them made the lexer depend
#: on CPython's Unicode tables: an Arabic-Indic digit would start a number and
#: a bare ``✓`` would be an identifier character.  The bootstrap lexer in
#: ``bootstrap/lexer.mtyx`` cannot have those tables, and the two must agree
#: token for token.
_DIGITS = frozenset("0123456789")
_LETTERS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
)


def _is_digit(ch: str) -> bool:
    return ch in _DIGITS


def _is_alpha(ch: str) -> bool:
    return ch in _LETTERS


def _is_alnum(ch: str) -> bool:
    return ch in _DIGITS or ch in _LETTERS


_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    "\\": "\\",
    '"': '"',
}


class Lexer:
    """Turns MutyX source into a list of :class:`Token`."""

    def __init__(
        self,
        source: str,
        file: str = "<source>",
        diagnostics: DiagnosticBag | None = None,
    ) -> None:
        self.source = source
        self.file = file
        self.diagnostics = (
            diagnostics
            if diagnostics is not None
            else DiagnosticBag(file=file, source=source)
        )
        self.index = 0
        self.line = 1
        self.column = 1
        self.tokens: list[Token] = []
        self._start_line = 1
        self._start_column = 1
        self._start_index = 0

    # -- public API ----------------------------------------------------
    def tokenize(self) -> list[Token]:
        while self.index < len(self.source):
            self._scan_token()
        self.tokens.append(
            Token(
                type=TokenType.EOF,
                lexeme="",
                value=None,
                line=self.line,
                column=self.column,
                offset=self.index,
            )
        )
        return self.tokens

    # -- helpers -------------------------------------------------------
    def _advance(self) -> str:
        ch = self.source[self.index]
        self.index += 1
        if ch == "\n":
            self.line += 1
            self.column = 1
        else:
            self.column += 1
        return ch

    def _peek(self, distance: int = 0) -> str:
        pos = self.index + distance
        if pos < len(self.source):
            return self.source[pos]
        return "\0"

    def _match(self, expected: str) -> bool:
        if self.index < len(self.source) and self.source[self.index] == expected:
            self._advance()
            return True
        return False

    def _at_end(self) -> bool:
        return self.index >= len(self.source)

    def _add(self, token_type: TokenType, value: object = None) -> None:
        lexeme = self.source[self._start_index : self.index]
        self.tokens.append(
            Token(
                type=token_type,
                lexeme=lexeme,
                value=lexeme if value is None else value,
                line=self._start_line,
                column=self._start_column,
                offset=self._start_index,
            )
        )

    def _error(self, code: str, message: str, suggestion: str | None = None) -> None:
        self.diagnostics.error(
            code,
            message,
            line=self._start_line,
            column=self._start_column,
            suggestion=suggestion,
        )

    # -- scanning ------------------------------------------------------
    def _scan_token(self) -> None:
        self._start_line = self.line
        self._start_column = self.column
        self._start_index = self.index
        ch = self._advance()

        if ch in " \t\r\f\v\n":
            return

        if ch == "#":
            self._skip_line_comment()
            return
        if ch == "/":
            if self._match("/"):
                self._skip_line_comment()
                return
            if self._match("*"):
                self._skip_block_comment()
                return
            if self._match("="):
                self._add(TokenType.SLASH_EQUAL)
            else:
                self._add(TokenType.SLASH)
            return
        if ch == '"':
            self._string()
            return
        if _is_digit(ch):
            self._number()
            return
        if _is_alpha(ch) or ch == "_":
            self._identifier()
            return

        if ch == "+":
            self._add(
                TokenType.PLUS_EQUAL if self._match("=") else TokenType.PLUS
            )
            return
        if ch == "-":
            if self._match(">"):
                self._add(TokenType.ARROW)
            elif self._match("="):
                self._add(TokenType.MINUS_EQUAL)
            else:
                self._add(TokenType.MINUS)
            return
        if ch == "*":
            self._add(TokenType.STAR_EQUAL if self._match("=") else TokenType.STAR)
            return
        if ch == "%":
            self._add(
                TokenType.PERCENT_EQUAL if self._match("=") else TokenType.PERCENT
            )
            return
        if ch == "=":
            self._add(
                TokenType.EQUAL_EQUAL if self._match("=") else TokenType.EQUAL
            )
            return
        if ch == "!":
            if self._match("="):
                self._add(TokenType.BANG_EQUAL)
            else:
                self._error(
                    MTX_INVALID_CHARACTER,
                    "Unexpected character '!'. MutyX negates with the 'not' keyword.",
                    suggestion="Use 'not' for logical negation, or '!=' for inequality.",
                )
            return
        if ch == "<":
            if self._match("<"):
                self._add(TokenType.SHIFT_LEFT)
            elif self._match("="):
                self._add(TokenType.LESS_EQUAL)
            else:
                self._add(TokenType.LESS)
            return
        if ch == ">":
            if self._match(">"):
                self._add(TokenType.SHIFT_RIGHT)
            elif self._match("="):
                self._add(TokenType.GREATER_EQUAL)
            else:
                self._add(TokenType.GREATER)
            return
        if ch == "&":
            self._add(TokenType.AMP)
            return
        if ch == "|":
            self._add(TokenType.PIPE)
            return
        if ch == "^":
            self._add(TokenType.CARET)
            return
        if ch == "~":
            self._add(TokenType.TILDE)
            return
        if ch in _SINGLE_CHAR:
            self._add(_SINGLE_CHAR[ch])
            return

        self._error(
            MTX_INVALID_CHARACTER,
            f"Unexpected character {ch!r}.",
            suggestion="Remove the character or replace it with a valid MutyX token.",
        )

    def _skip_line_comment(self) -> None:
        while not self._at_end() and self._peek() != "\n":
            self._advance()

    def _skip_block_comment(self) -> None:
        while not self._at_end():
            if self._peek() == "*" and self._peek(1) == "/":
                self._advance()
                self._advance()
                return
            self._advance()
        self._error(
            MTX_UNTERMINATED_COMMENT,
            "Unterminated block comment.",
            suggestion="Close the comment with '*/'.",
        )

    def _identifier(self) -> None:
        while _is_alnum(self._peek()) or self._peek() == "_":
            self._advance()
        lexeme = self.source[self._start_index : self.index]
        token_type = KEYWORDS.get(lexeme, TokenType.IDENTIFIER)
        self._add(token_type, lexeme)

    def _number(self) -> None:
        while _is_digit(self._peek()):
            self._advance()

        is_decimal = False
        if self._peek() == "." and _is_digit(self._peek(1)):
            is_decimal = True
            self._advance()
            while _is_digit(self._peek()):
                self._advance()

        if self._peek() in ("e", "E"):
            nxt = self._peek(1)
            nxt2 = self._peek(2)
            if _is_digit(nxt) or (nxt in "+-" and _is_digit(nxt2)):
                is_decimal = True
                self._advance()
                if self._peek() in "+-":
                    self._advance()
                while _is_digit(self._peek()):
                    self._advance()

        if _is_alpha(self._peek()) or self._peek() == "_":
            self._error(
                MTX_MALFORMED_NUMBER,
                "Malformed number literal: a letter follows the digits.",
                suggestion="Separate the number and the identifier with a space.",
            )

        text = self.source[self._start_index : self.index]
        if is_decimal:
            try:
                value = float(text)
            except ValueError:
                self._error(MTX_MALFORMED_NUMBER, f"Malformed Decimal literal '{text}'.")
                return
            self._add(TokenType.DECIMAL, value)
        else:
            try:
                value = int(text)
            except ValueError:
                self._error(MTX_MALFORMED_NUMBER, f"Malformed Number literal '{text}'.")
                return
            self._add(TokenType.NUMBER, value)

    def _string(self) -> None:
        chars: list[str] = []
        while not self._at_end():
            ch = self._advance()
            if ch == '"':
                self._add(TokenType.TEXT, "".join(chars))
                return
            if ch == "\n":
                break
            if ch == "\\":
                if self._at_end():
                    break
                esc = self._advance()
                if esc in _ESCAPES:
                    chars.append(_ESCAPES[esc])
                else:
                    self._error(
                        MTX_INVALID_ESCAPE,
                        f"Unknown escape sequence '\\{esc}' in text literal.",
                        suggestion="Supported escapes: \\n \\t \\r \\0 \\\\ \\\".",
                    )
                    chars.append(esc)
                continue
            chars.append(ch)

        self._error(
            MTX_UNTERMINATED_STRING,
            "Unterminated text literal: a text literal must be closed with '\"'.",
            suggestion="Close the literal with '\"' before the end of the line.",
        )
        self._add(TokenType.TEXT, "".join(chars))


def tokenize(
    source: str, file: str = "<source>", diagnostics: DiagnosticBag | None = None
) -> list[Token]:
    """Convenience wrapper around :class:`Lexer`."""
    return Lexer(source, file=file, diagnostics=diagnostics).tokenize()
