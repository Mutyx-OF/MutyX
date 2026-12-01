"""MutyX abstract syntax tree.

All nodes are keyword-only dataclasses.  The parser constructs them, the
semantic analyser annotates them in place (``node.ty``, ``node.slot``,
``node.function_index`` ...), and the code generator reads those annotations.
Nodes deliberately keep no back-references to parents.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(kw_only=True)
class Node:
    line: int = 1
    column: int = 1


# --------------------------------------------------------------------------
# Expressions
# --------------------------------------------------------------------------


@dataclass(kw_only=True)
class Expression(Node):
    """Marker base class for expressions (annotated with ``ty``)."""


@dataclass(kw_only=True)
class NumberLiteral(Expression):
    value: int = 0
    is_decimal: bool = False
    #: The literal exactly as written.  A Decimal's value is a host float,
    #: which a MutyX implementation cannot reproduce; the spelling keeps the
    #: constant pool deterministic for the bootstrap port.
    raw: str = ""


@dataclass(kw_only=True)
class TextLiteral(Expression):
    value: str = ""


@dataclass(kw_only=True)
class BooleanLiteral(Expression):
    value: bool = False


@dataclass(kw_only=True)
class Identifier(Expression):
    name: str = ""
    # annotations
    slot: int = -1


@dataclass(kw_only=True)
class Unary(Expression):
    op: str = ""
    operand: Expression | None = None


@dataclass(kw_only=True)
class Binary(Expression):
    op: str = ""
    left: Expression | None = None
    right: Expression | None = None


@dataclass(kw_only=True)
class ListLiteral(Expression):
    items: list[Expression] = field(default_factory=list)


@dataclass(kw_only=True)
class IndexAccess(Expression):
    target: Expression | None = None
    index: Expression | None = None


@dataclass(kw_only=True)
class Call(Expression):
    namespace: str | None = None
    name: str = ""
    args: list[Expression] = field(default_factory=list)
    # annotations filled by the semantic analyser
    callee_kind: str = ""  # "user" | "builtin"
    function_index: int = -1
    builtin_index: int = -1


@dataclass(kw_only=True)
class MemberAccess(Expression):
    target: Expression | None = None
    field: str = ""
    # annotations
    field_index: int = -1


# --------------------------------------------------------------------------
# Statements
# --------------------------------------------------------------------------


@dataclass(kw_only=True)
class Statement(Node):
    """Marker base class for statements."""


@dataclass(kw_only=True)
class Program(Node):
    statements: list[Statement] = field(default_factory=list)


@dataclass(kw_only=True)
class Block(Statement):
    statements: list[Statement] = field(default_factory=list)


@dataclass(kw_only=True)
class EntityDecl(Statement):
    name: str = ""
    type_name: str | None = None
    value: Expression | None = None
    slot: int = -1


@dataclass(kw_only=True)
class Assignment(Statement):
    name: str = ""
    op: str = "="
    value: Expression | None = None
    slot: int = -1


@dataclass(kw_only=True)
class FieldAssignment(Statement):
    target: Expression | None = None
    field: str = ""
    op: str = "="
    value: Expression | None = None
    field_index: int = -1


@dataclass(kw_only=True)
class IndexAssignment(Statement):
    name: str = ""
    index: Expression | None = None
    op: str = "="
    value: Expression | None = None
    slot: int = -1


@dataclass(kw_only=True)
class UnsafeStmt(Statement):
    body: Block | None = None


@dataclass(kw_only=True)
class DisplayStmt(Statement):
    value: Expression | None = None


@dataclass(kw_only=True)
class WhenBranch(Node):
    condition: Expression | None = None
    body: Block | None = None


@dataclass(kw_only=True)
class WhenStmt(Statement):
    branches: list[WhenBranch] = field(default_factory=list)


@dataclass(kw_only=True)
class LoopStmt(Statement):
    count: Expression | None = None
    body: Block | None = None


@dataclass(kw_only=True)
class EachLoopStmt(Statement):
    iterable: Expression | None = None
    target_name: str = ""
    body: Block | None = None
    list_slot: int = -1
    index_slot: int = -1
    item_slot: int = -1


@dataclass(kw_only=True)
class BreakStmt(Statement):
    pass


@dataclass(kw_only=True)
class ContinueStmt(Statement):
    pass


@dataclass(kw_only=True)
class Parameter(Node):
    name: str = ""
    type_name: str = ""
    slot: int = -1


@dataclass(kw_only=True)
class TaskDecl(Statement):
    name: str = ""
    params: list[Parameter] = field(default_factory=list)
    return_type_name: str | None = None
    body: Block | None = None
    function_index: int = -1


@dataclass(kw_only=True)
class ReturnStmt(Statement):
    value: Expression | None = None


@dataclass(kw_only=True)
class IncludeStmt(Statement):
    module: str = ""


@dataclass(kw_only=True)
class FieldDecl(Node):
    name: str = ""
    type_name: str = ""


@dataclass(kw_only=True)
class StructureDecl(Statement):
    name: str = ""
    fields: list[FieldDecl] = field(default_factory=list)


@dataclass(kw_only=True)
class ExpressionStmt(Statement):
    expression: Expression | None = None


# --------------------------------------------------------------------------
# Utility
# --------------------------------------------------------------------------


def walk(node, visit):
    """Depth-first walk over AST children (dataclass fields)."""
    if node is None:
        return
    visit(node)
    if isinstance(node, Node):
        for value in vars(node).values():
            if isinstance(value, Node):
                walk(value, visit)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, Node):
                        walk(item, visit)
