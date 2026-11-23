"""Local file includes: ``include "path/to/file.mtyx"``.

An included file contributes its **declarations** - structures, tasks and the
standard-library includes it depends on - and nothing else runs, so one file can
be both a library and a conformance program; `doom/textures.mtyx` is.

Paths resolve relative to the including file. A file is expanded once however
many paths reach it, and a cycle is an error rather than a silent skip, because
a cycle always means the split is wrong.
"""

from __future__ import annotations

import os

from . import ast_nodes as ast
from .diagnostics import (
    MTX_DUPLICATE_DECLARATION,
    MTX_INCLUDE_CYCLE,
    MTX_INCLUDE_DEPTH,
    MTX_IO_ERROR,
    DiagnosticBag,
)
from .lexer import Lexer
from .parser import Parser

MAX_INCLUDE_DEPTH = 16

#: What an included file contributes.
DECLARATIONS = (ast.StructureDecl, ast.TaskDecl)


def is_file_include(module: str) -> bool:
    """`include math` is a module; `include "wad.mtyx"` names a file."""
    return module.endswith(".mtyx") or "/" in module or "\\" in module


def expand_file_includes(
    program: ast.Program,
    *,
    file: str,
    base_dir: str,
    diagnostics: DiagnosticBag,
) -> ast.Program:
    """Return `program` with every file include spliced in place.

    Module includes are left untouched for the semantic pass to resolve.
    """
    expander = _Expander(diagnostics)
    if file.endswith(".mtyx"):
        # The file being compiled counts as seen (a diamond include expands it
        # once) and as active (a cycle back to it is an error, not a silent
        # skip).
        root = os.path.abspath(os.path.join(base_dir, os.path.basename(file)))
        expander.seen.add(root)
        expander.active.add(root)
    statements = expander.splice(
        program.statements, directory=base_dir, depth=0, label=file
    )
    expander.check_duplicates(statements)
    return ast.Program(
        statements=statements, line=program.line, column=program.column
    )


class _Expander:
    def __init__(self, diagnostics: DiagnosticBag) -> None:
        self.diagnostics = diagnostics
        #: Parsed already: include-once.
        self.seen: set[str] = set()
        #: On the path being expanded right now: cycles.
        self.active: set[str] = set()
        #: id(declaration) -> (file, line, column), for the duplicate report.
        self.origin: dict[int, tuple[str, int, int]] = {}

    # -- splicing -----------------------------------------------------
    def splice(self, statements, *, directory: str, depth: int, label: str) -> list:
        result: list = []
        for stmt in statements:
            if isinstance(stmt, ast.IncludeStmt) and is_file_include(stmt.module):
                result.extend(self._include(stmt, directory=directory, depth=depth))
                continue
            if isinstance(stmt, DECLARATIONS):
                self.origin.setdefault(id(stmt), (label, stmt.line, stmt.column))
            result.append(stmt)
        return result

    def _include(self, stmt: ast.IncludeStmt, *, directory: str, depth: int) -> list:
        path = os.path.abspath(os.path.join(directory, stmt.module))
        if path in self.active:
            self._error(
                MTX_INCLUDE_CYCLE,
                stmt,
                f"Include cycle: '{stmt.module}' is already being included.",
                "Break the cycle: move the shared declarations into a third file.",
            )
            return []
        if path in self.seen:
            return []  # include-once, like a header guard
        if depth >= MAX_INCLUDE_DEPTH:
            self._error(
                MTX_INCLUDE_DEPTH,
                stmt,
                f"Includes nested deeper than {MAX_INCLUDE_DEPTH} levels: "
                f"'{stmt.module}'.",
                "Split the shared code into fewer layers.",
            )
            return []
        self.seen.add(path)
        source = self._load(stmt, path)
        if source is None:
            return []
        statements = self._parse(path, source)
        self.active.add(path)
        try:
            expanded = self.splice(
                statements,
                directory=os.path.dirname(path),
                depth=depth + 1,
                label=os.path.basename(path),
            )
        finally:
            self.active.discard(path)
        # Declarations only: an included file's own script is its business, and
        # its stdlib includes are hoisted because the spliced tasks need them.
        return [
            node
            for node in expanded
            if isinstance(node, ast.IncludeStmt) or isinstance(node, DECLARATIONS)
        ]

    # -- declarations --------------------------------------------------
    def check_duplicates(self, statements) -> None:
        """The final program is flat, so one pass finds every collision."""
        owner: dict[str, tuple[int, str]] = {}
        for node in statements:
            if not isinstance(node, DECLARATIONS):
                continue
            label, line, column = self.origin.get(
                id(node), ("this file", node.line, node.column)
            )
            # The node identity, not the file name: two directories can hold a
            # `lib.mtyx` each, and their declarations are checked the same way.
            first_id, first_label = owner.setdefault(node.name, (id(node), label))
            if first_id != id(node):
                self.diagnostics.error(
                    MTX_DUPLICATE_DECLARATION,
                    f"'{node.name}' is declared in both {first_label} and {label}.",
                    line=line,
                    column=column,
                    suggestion="Rename one of them, or include only the file that "
                    "exports it.",
                )

    # -- file access ---------------------------------------------------
    def _load(self, stmt: ast.IncludeStmt, path: str) -> str | None:
        # Imported here: `pipeline` imports this module, so a top-level import
        # would be a cycle.
        from .pipeline import read_source

        try:
            return read_source(path)
        except OSError as exc:
            self._error(
                MTX_IO_ERROR,
                stmt,
                f"Cannot include '{stmt.module}': "
                f"{getattr(exc, 'strerror', None) or exc}.",
                "The path is resolved relative to the including file.",
            )
            return None

    def _parse(self, path: str, source: str) -> list:
        name = os.path.basename(path)
        bag = DiagnosticBag(file=name, source=source)
        tokens = Lexer(source, file=name, diagnostics=bag).tokenize()
        program = Parser(tokens, file=name, diagnostics=bag).parse()
        self.diagnostics.extend(bag.diagnostics)
        return [] if bag.has_errors() else program.statements

    def _error(
        self, code: str, stmt: ast.IncludeStmt, message: str, suggestion: str
    ) -> None:
        self.diagnostics.error(
            code,
            message,
            line=stmt.line,
            column=stmt.column,
            suggestion=suggestion,
        )
