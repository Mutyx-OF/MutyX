"""MutyX static type system.

Primitive types (MutyX 0.1):

===========  ====================================================
Type         Runtime representation
===========  ====================================================
Number       signed 64-bit integer (``int``)
Decimal      IEEE-754 double precision float (``float``)
Text         immutable UTF-8 string (heap allocated at runtime)
Boolean      ``true`` / ``false``
Void         absence of a value (only valid as a task return type)
Any          internal: "any non-Void type" (used by ``core.to_text``)
<error>      internal: poison type produced after a diagnostic
===========  ====================================================

MutyX 0.3 adds two compound types:

* ``Number[]`` / ``Text[]`` / ``Point[]`` — a list with a fixed element type
  (``list_type``). Lists are mutable and passed by reference.
* structure names — nominal record types declared with ``structure``.

Numeric widening is the only implicit conversion: ``Number -> Decimal`` is
allowed in assignments, arguments, returns and list elements. Narrowing
(``Decimal -> Number``) is explicit via ``core.to_number`` / ``math.floor``.
List types are invariant; ``Decimal[]`` does not accept ``Number[]`` (the
element type widens only where a value is constructed, e.g. a list literal).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Type:
    name: str
    kind: str
    element: "Type | None" = None

    def __str__(self) -> str:
        return self.name

    @property
    def is_error(self) -> bool:
        return self.kind == "error"


NUMBER = Type("Number", "number")
DECIMAL = Type("Decimal", "decimal")
TEXT = Type("Text", "text")
BOOLEAN = Type("Boolean", "boolean")
VOID = Type("Void", "void")
ANY = Type("Any", "any")
ERROR = Type("<error>", "error")

BUILTIN_TYPES: dict[str, Type] = {
    "Number": NUMBER,
    "Decimal": DECIMAL,
    "Text": TEXT,
    "Boolean": BOOLEAN,
    "Void": VOID,
    "Any": ANY,
}

NUMERIC_KINDS = frozenset({"number", "decimal"})


def structure_type(name: str) -> Type:
    """Create the (nominal) type of a user-declared structure."""
    return Type(name, "struct")


def list_type(element: Type) -> Type:
    """Create a list type with the given element type."""
    return Type(f"{element.name}[]", "list", element)


def is_numeric(t: Type) -> bool:
    return t.kind in NUMERIC_KINDS


def is_boolean(t: Type) -> bool:
    return t is BOOLEAN


def is_text(t: Type) -> bool:
    return t is TEXT


def is_list(t: Type) -> bool:
    return t.kind == "list"


def is_struct(t: Type) -> bool:
    return t.kind == "struct"


def assignable(target: Type, source: Type) -> bool:
    """Can a value of *source* be stored where *target* is expected?"""
    if target.is_error or source.is_error:
        return True  # poisoned: already reported
    if target is source or target == source:
        return True
    if target is ANY:
        return source is not VOID
    if target is DECIMAL and source is NUMBER:
        return True
    if target.kind == "list" and source.kind == "list":
        if target.element is ANY:
            return True
        return target.element == source.element
    return False


def numeric_result(left: Type, right: Type) -> Type:
    """Result of an arithmetic operation between two numeric types."""
    if left.kind == "decimal" or right.kind == "decimal":
        return DECIMAL
    return NUMBER


def mismatch_message(target: Type, source: Type) -> str:
    return f"Cannot assign {source} to {target}."


def mismatch_suggestion(target: Type, source: Type) -> str:
    if target is NUMBER and source is DECIMAL:
        return "Use core.to_number(value) or math.floor(value) to obtain a Number."
    if target is DECIMAL and source is NUMBER:
        return "Number widens to Decimal automatically; check the annotation."
    if target is TEXT:
        return "Convert with core.to_text(value), or use a Text expression."
    if target is BOOLEAN:
        return "Produce a Boolean with a comparison such as 'count > 0'."
    if target is NUMBER:
        return "Use a Number expression; arithmetic on Numbers produces Number."
    if target is DECIMAL:
        return "Use a Decimal expression, or divide two Numbers with '/'."
    if target.kind == "list" and source.kind == "list":
        return (
            f"Use a {target} value; list element types must match exactly "
            f"(got {source})."
        )
    if target.kind == "list":
        return f"Use a list with {target.element} elements, e.g. '[value]'."
    return f"Use an expression of type {target}."
