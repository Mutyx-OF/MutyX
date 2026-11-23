"""Token definitions for the MutyX lexical grammar."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto


class TokenType(Enum):
    # literals ---------------------------------------------------------
    NUMBER = auto()
    DECIMAL = auto()
    TEXT = auto()
    IDENTIFIER = auto()

    # keywords ---------------------------------------------------------
    KW_ENTITY = auto()
    KW_DISPLAY = auto()
    KW_TASK = auto()
    KW_WHEN = auto()
    KW_ELSEWHEN = auto()
    KW_ELSE = auto()
    KW_LOOP = auto()
    KW_RETURN = auto()
    KW_INCLUDE = auto()
    KW_STRUCTURE = auto()
    KW_BREAK = auto()
    KW_CONTINUE = auto()
    KW_EACH = auto()
    KW_AS = auto()
    KW_UNSAFE = auto()
    KW_AND = auto()
    KW_OR = auto()
    KW_NOT = auto()
    KW_TRUE = auto()
    KW_FALSE = auto()

    # operators --------------------------------------------------------
    PLUS = auto()
    MINUS = auto()
    STAR = auto()
    SLASH = auto()
    PERCENT = auto()
    EQUAL = auto()
    EQUAL_EQUAL = auto()
    BANG_EQUAL = auto()
    LESS = auto()
    LESS_EQUAL = auto()
    GREATER = auto()
    GREATER_EQUAL = auto()
    PLUS_EQUAL = auto()
    MINUS_EQUAL = auto()
    STAR_EQUAL = auto()
    SLASH_EQUAL = auto()
    PERCENT_EQUAL = auto()
    AMP = auto()
    PIPE = auto()
    CARET = auto()
    TILDE = auto()
    SHIFT_LEFT = auto()
    SHIFT_RIGHT = auto()
    ARROW = auto()

    # punctuation ------------------------------------------------------
    LPAREN = auto()
    RPAREN = auto()
    LBRACE = auto()
    RBRACE = auto()
    COMMA = auto()
    COLON = auto()
    SEMICOLON = auto()
    DOT = auto()
    LBRACKET = auto()
    RBRACKET = auto()

    EOF = auto()


KEYWORDS: dict[str, TokenType] = {
    "entity": TokenType.KW_ENTITY,
    "display": TokenType.KW_DISPLAY,
    "task": TokenType.KW_TASK,
    "when": TokenType.KW_WHEN,
    "elsewhen": TokenType.KW_ELSEWHEN,
    "else": TokenType.KW_ELSE,
    "loop": TokenType.KW_LOOP,
    "return": TokenType.KW_RETURN,
    "include": TokenType.KW_INCLUDE,
    "structure": TokenType.KW_STRUCTURE,
    "break": TokenType.KW_BREAK,
    "continue": TokenType.KW_CONTINUE,
    "each": TokenType.KW_EACH,
    "as": TokenType.KW_AS,
    "unsafe": TokenType.KW_UNSAFE,
    "and": TokenType.KW_AND,
    "or": TokenType.KW_OR,
    "not": TokenType.KW_NOT,
    "true": TokenType.KW_TRUE,
    "false": TokenType.KW_FALSE,
}

KEYWORD_LEXEMES: dict[TokenType, str] = {v: k for k, v in KEYWORDS.items()}

COMPOUND_ASSIGN = {
    TokenType.PLUS_EQUAL,
    TokenType.MINUS_EQUAL,
    TokenType.STAR_EQUAL,
    TokenType.SLASH_EQUAL,
    TokenType.PERCENT_EQUAL,
}


@dataclass(kw_only=True)
class Token:
    type: TokenType
    lexeme: str
    value: object
    line: int
    column: int
    offset: int = 0

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"Token({self.type.name}, {self.lexeme!r}, "
            f"line={self.line}, column={self.column})"
        )


_DISPLAY_NAMES: dict[TokenType, str] = {
    TokenType.NUMBER: "a Number literal",
    TokenType.DECIMAL: "a Decimal literal",
    TokenType.TEXT: "a Text literal",
    TokenType.IDENTIFIER: "an identifier",
    TokenType.EOF: "end of file",
    TokenType.LPAREN: "'('",
    TokenType.RPAREN: "')'",
    TokenType.LBRACE: "'{'",
    TokenType.RBRACE: "'}'",
    TokenType.COMMA: "','",
    TokenType.COLON: "':'",
    TokenType.SEMICOLON: "';'",
    TokenType.DOT: "'.'",
    TokenType.LBRACKET: "'['",
    TokenType.RBRACKET: "']'",
    TokenType.EQUAL: "'='",
    TokenType.EQUAL_EQUAL: "'=='",
    TokenType.BANG_EQUAL: "'!='",
    TokenType.LESS: "'<'",
    TokenType.LESS_EQUAL: "'<='",
    TokenType.GREATER: "'>'",
    TokenType.GREATER_EQUAL: "'>='",
    TokenType.PLUS: "'+'",
    TokenType.MINUS: "'-'",
    TokenType.STAR: "'*'",
    TokenType.SLASH: "'/'",
    TokenType.PERCENT: "'%'",
    TokenType.AMP: "'&'",
    TokenType.PIPE: "'|'",
    TokenType.CARET: "'^'",
    TokenType.TILDE: "'~'",
    TokenType.SHIFT_LEFT: "'<<'",
    TokenType.SHIFT_RIGHT: "'>>'",
    TokenType.ARROW: "'->'",
}


def describe(token: Token) -> str:
    """Human readable description of a token for parser diagnostics."""
    if token.type in KEYWORD_LEXEMES:
        return f"'{KEYWORD_LEXEMES[token.type]}'"
    if token.type in _DISPLAY_NAMES:
        return _DISPLAY_NAMES[token.type]
    return f"'{token.lexeme}'" if token.lexeme else token.type.name.lower()
