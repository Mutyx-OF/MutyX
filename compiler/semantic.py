"""MutyX semantic analyser and static type checker.

Responsibilities
----------------
* Resolve type names (``Number``, ``Decimal``, ``Text``, ``Boolean``,
  ``Void``, user structures).
* Collect task signatures first, so tasks may call each other in any order
  and may recurse.
* Declare entities in lexical scopes and assign frame slots.
* Type-check every expression and annotate the AST in place (``node.ty``,
  ``node.slot``, ``call.callee_kind``, ``call.function_index``,
  ``call.builtin_index``, ``task.max_locals``).
* Resolve ``include`` statements against the standard-library registry.
* Report diagnostics with MutyX error codes.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field

from stdlib import registry as stdlib_registry

from . import ast_nodes as ast
from .diagnostics import (
    MTX_ARGUMENT_COUNT,
    MTX_CONTROL_FLOW,
    MTX_DUPLICATE_DECLARATION,
    MTX_DUPLICATE_FIELD,
    MTX_INVALID_OPERATION,
    MTX_MISSING_RETURN,
    MTX_MODULE_PLANNED,
    MTX_NOT_IMPLEMENTED,
    MTX_RETURN_TYPE,
    MTX_TYPE_MISMATCH,
    MTX_UNKNOWN_IDENTIFIER,
    MTX_UNKNOWN_MODULE,
    MTX_UNKNOWN_FUNCTION,
    MTX_UNKNOWN_TYPE,
    MTX_VOID_EXPRESSION,
    MTX_WRONG_ARGUMENT_TYPE,
    DiagnosticBag,
)
from .typesystem import (
    ANY,
    BOOLEAN,
    BUILTIN_TYPES,
    DECIMAL,
    ERROR,
    NUMBER,
    TEXT,
    VOID,
    Type,
    assignable,
    is_list,
    is_numeric,
    list_type,
    mismatch_message,
    mismatch_suggestion,
    numeric_result,
    structure_type,
)


# --------------------------------------------------------------------------
# Symbols and scopes
# --------------------------------------------------------------------------


@dataclass
class Symbol:
    name: str
    type: Type
    slot: int


class Scope:
    def __init__(self, parent: "Scope | None" = None) -> None:
        self.parent = parent
        self.symbols: dict[str, Symbol] = {}

    def lookup(self, name: str) -> Symbol | None:
        scope: Scope | None = self
        while scope is not None:
            if name in scope.symbols:
                return scope.symbols[name]
            scope = scope.parent
        return None

    def declare(self, name: str, ty: Type, slot: int) -> Symbol | None:
        previous = self.symbols.get(name)
        self.symbols[name] = Symbol(name, ty, slot)
        return previous

    def visible_names(self) -> list[str]:
        names: list[str] = []
        scope: Scope | None = self
        while scope is not None:
            names.extend(scope.symbols)
            scope = scope.parent
        return names


@dataclass
class FunctionContext:
    name: str
    return_type: Type
    is_task: bool = False
    next_slot: int = 0
    max_slot: int = 0
    loop_depth: int = 0

    def alloc_slot(self) -> int:
        slot = self.next_slot
        self.next_slot += 1
        self.max_slot = max(self.max_slot, self.next_slot)
        return slot


@dataclass
class TaskInfo:
    decl: ast.TaskDecl
    name: str
    function_index: int
    param_names: list[str]
    param_types: list[Type]
    return_type: Type
    max_locals: int = 0


@dataclass
class StructureInfo:
    decl: ast.StructureDecl
    name: str
    fields: list[tuple[str, Type]]


@dataclass
class AnalysisResult:
    program: ast.Program
    script_max_locals: int
    tasks: list[TaskInfo] = field(default_factory=list)
    structures: dict[str, StructureInfo] = field(default_factory=dict)
    modules: list[str] = field(default_factory=list)
    builtins: list[str] = field(default_factory=list)

    def task_by_index(self, index: int) -> TaskInfo:
        return self.tasks[index - 1]


# --------------------------------------------------------------------------
# Analyser
# --------------------------------------------------------------------------


class SemanticAnalyzer:
    def __init__(
        self,
        program: ast.Program,
        file: str = "<source>",
        diagnostics: DiagnosticBag | None = None,
    ) -> None:
        self.program = program
        self.file = file
        self.diagnostics = (
            diagnostics if diagnostics is not None else DiagnosticBag(file=file)
        )
        self.tasks: dict[str, TaskInfo] = {}
        self.structures: dict[str, StructureInfo] = {}
        self.struct_indices: dict[str, int] = {}
        self.included: list[str] = []
        self.builtins: list[str] = []
        self._builtin_indices: dict[str, int] = {}
        self.script_context = FunctionContext("__script__", VOID)

    # -- diagnostics ---------------------------------------------------
    @staticmethod
    def _close_match(name: str, candidates) -> str | None:
        matches = difflib.get_close_matches(name, list(candidates), n=1, cutoff=0.6)
        return matches[0] if matches else None

    def _did_you_mean(self, name: str, candidates, fallback: str) -> str:
        match = self._close_match(name, candidates)
        if match is not None:
            return f"Did you mean '{match}'?"
        return fallback

    def _error(self, node, code: str, message: str, suggestion: str | None = None) -> None:
        self.diagnostics.error(
            code,
            message,
            line=getattr(node, "line", 1),
            column=getattr(node, "column", 1),
            suggestion=suggestion,
        )

    # -- driver --------------------------------------------------------
    def analyze(self) -> AnalysisResult:
        self._collect_declarations()
        self._handle_includes()

        for info in self.tasks.values():
            self._analyze_task(info)

        self._analyze_script()

        return AnalysisResult(
            program=self.program,
            script_max_locals=self.script_context.max_slot,
            tasks=list(self.tasks.values()),
            structures=self.structures,
            modules=list(self.included),
            builtins=list(self.builtins),
        )

    # -- pass 1: declarations -----------------------------------------
    def _collect_declarations(self) -> None:
        next_index = 1  # function index 0 is the implicit script
        for stmt in self.program.statements:
            if isinstance(stmt, ast.StructureDecl):
                if stmt.name in BUILTIN_TYPES or stmt.name in self.structures:
                    self._error(
                        stmt,
                        MTX_DUPLICATE_DECLARATION,
                        f"Type '{stmt.name}' is already declared.",
                        suggestion="Choose a different structure name.",
                    )
                    continue
                fields: list[tuple[str, Type]] = []
                seen: set[str] = set()
                for fld in stmt.fields:
                    if fld.name in seen:
                        self._error(
                            fld,
                            MTX_DUPLICATE_FIELD,
                            f"Structure '{stmt.name}' already declares a field '{fld.name}'.",
                        )
                        continue
                    seen.add(fld.name)
                    fields.append((fld.name, self._resolve_type_name(fld.type_name, fld)))
                self.struct_indices[stmt.name] = len(self.struct_indices)
                self.structures[stmt.name] = StructureInfo(
                    decl=stmt, name=stmt.name, fields=fields
                )
            elif isinstance(stmt, ast.TaskDecl):
                if stmt.name in self.tasks:
                    self._error(
                        stmt,
                        MTX_DUPLICATE_DECLARATION,
                        f"Task '{stmt.name}' is already declared.",
                        suggestion="Give each task a unique name; overloading is planned.",
                    )
                    continue
                return_type = (
                    self._resolve_type_name(stmt.return_type_name, stmt)
                    if stmt.return_type_name
                    else VOID
                )
                if return_type is ANY:
                    self._error(
                        stmt,
                        MTX_UNKNOWN_TYPE,
                        "'Any' cannot be used as a task return type.",
                        suggestion="Return a concrete type or omit the return type for Void.",
                    )
                    return_type = ERROR
                param_types: list[Type] = []
                param_names: list[str] = []
                seen_params: set[str] = set()
                for param in stmt.params:
                    if param.name in seen_params:
                        self._error(
                            param,
                            MTX_DUPLICATE_DECLARATION,
                            f"Duplicate parameter '{param.name}' in task '{stmt.name}'.",
                        )
                    seen_params.add(param.name)
                    ptype = self._resolve_type_name(param.type_name, param)
                    if ptype is VOID:
                        self._error(
                            param,
                            MTX_UNKNOWN_TYPE,
                            f"Parameter '{param.name}' cannot have type Void.",
                            suggestion="Use a value type such as Number, Decimal, Text or Boolean.",
                        )
                        ptype = ERROR
                    if ptype is ANY:
                        self._error(
                            param,
                            MTX_UNKNOWN_TYPE,
                            f"Parameter '{param.name}' cannot have type Any.",
                        )
                        ptype = ERROR
                    param_types.append(ptype)
                    param_names.append(param.name)
                info = TaskInfo(
                    decl=stmt,
                    name=stmt.name,
                    function_index=next_index,
                    param_names=param_names,
                    param_types=param_types,
                    return_type=return_type,
                )
                stmt.function_index = next_index
                self.tasks[stmt.name] = info
                next_index += 1

    def _handle_includes(self) -> None:
        for stmt in self.program.statements:
            if not isinstance(stmt, ast.IncludeStmt):
                continue
            module = stmt.module
            if module in self.included:
                continue
            if module in stdlib_registry.MODULES:
                self.included.append(module)
                continue
            if module in stdlib_registry.PLANNED_MODULES:
                self._error(
                    stmt,
                    MTX_MODULE_PLANNED,
                    f"Standard library module '{module}' is not implemented in MutyX 0.3.",
                    suggestion=stdlib_registry.PLANNED_MODULES[module],
                )
                continue
            available = ", ".join(stdlib_registry.available_modules())
            self._error(
                stmt,
                MTX_UNKNOWN_MODULE,
                f"Unknown standard library module '{module}'.",
                suggestion=self._did_you_mean(
                    module,
                    stdlib_registry.available_modules()
                    + list(stdlib_registry.PLANNED_MODULES),
                    f"Available modules: {available}.",
                ),
            )

    def _resolve_type_name(self, name: str | None, node) -> Type:
        if name is None:
            return VOID
        if name.endswith("[]"):
            base_name = name[:-2]
            if base_name.endswith("[]"):
                self._error(
                    node,
                    MTX_UNKNOWN_TYPE,
                    "Nested list types are not supported in MutyX 0.3.",
                    suggestion="Use a single 'Name[]' element type.",
                )
                return ERROR
            base = self._resolve_type_name(base_name, node)
            if base is VOID or base is ANY or base.is_error:
                if not base.is_error:
                    self._error(
                        node,
                        MTX_UNKNOWN_TYPE,
                        f"'{base}' cannot be a list element type.",
                        suggestion="Use Number, Decimal, Text, Boolean or a structure.",
                    )
                return ERROR
            return list_type(base)
        if name in BUILTIN_TYPES:
            return BUILTIN_TYPES[name]
        if name in self.structures:
            return structure_type(name)
        self._error(
            node,
            MTX_UNKNOWN_TYPE,
            f"Unknown type '{name}'.",
            suggestion=self._did_you_mean(
                name,
                list(BUILTIN_TYPES) + list(self.structures),
                "Known types: Number, Decimal, Text, Boolean, Void, a structure, or Name[].",
            ),
        )
        return ERROR

    # -- tasks ---------------------------------------------------------
    def _analyze_task(self, info: TaskInfo) -> None:
        task = info.decl
        ctx = FunctionContext(task.name, info.return_type, is_task=True)
        scope = Scope(None)

        for index, (param, ptype) in enumerate(zip(task.params, info.param_types)):
            slot = ctx.alloc_slot()
            param.slot = slot
            previous = scope.declare(param.name, ptype, slot)
            if previous is not None:
                self._error(
                    param,
                    MTX_DUPLICATE_DECLARATION,
                    f"Duplicate parameter '{param.name}'.",
                )

        if task.body is not None:
            self._analyze_block(task.body, scope, ctx, new_scope=False)
            if info.return_type is not VOID and not self._block_terminates(task.body):
                self._error(
                    task,
                    MTX_MISSING_RETURN,
                    f"Task '{task.name}' must return {info.return_type} on every path.",
                    suggestion=(
                        f"Add 'return <{info.return_type} expression>' at the end of the task."
                    ),
                )

        info.max_locals = ctx.max_slot
        task.max_locals = ctx.max_slot

    def _analyze_script(self) -> None:
        ctx = self.script_context
        scope = Scope(None)
        for stmt in self.program.statements:
            if isinstance(stmt, (ast.TaskDecl, ast.StructureDecl, ast.IncludeStmt)):
                continue
            self._analyze_statement(stmt, scope, ctx)

    # -- statements ----------------------------------------------------
    def _analyze_block(
        self,
        block: ast.Block | None,
        scope: Scope,
        ctx: FunctionContext,
        new_scope: bool = True,
    ) -> None:
        if block is None:
            return
        if new_scope:
            scope = Scope(scope)
        saved_slot = ctx.next_slot
        for stmt in block.statements:
            self._analyze_statement(stmt, scope, ctx)
        ctx.next_slot = saved_slot

    def _analyze_statement(
        self, stmt: ast.Statement, scope: Scope, ctx: FunctionContext
    ) -> None:
        if isinstance(stmt, ast.EntityDecl):
            self._analyze_entity(stmt, scope, ctx)
        elif isinstance(stmt, ast.Assignment):
            self._analyze_assignment(stmt, scope, ctx)
        elif isinstance(stmt, ast.DisplayStmt):
            ty = self._analyze_expr(stmt.value, scope, ctx)
            if ty is VOID:
                self._error(
                    stmt,
                    MTX_VOID_EXPRESSION,
                    "'display' cannot print a Void value.",
                    suggestion="Call a task that returns a value, or remove 'display'.",
                )
        elif isinstance(stmt, ast.EachLoopStmt):
            self._analyze_each_loop(stmt, scope, ctx)
        elif isinstance(stmt, ast.UnsafeStmt):
            self._error(
                stmt,
                MTX_NOT_IMPLEMENTED,
                "'unsafe' is a MutyX Systems statement, not a managed statement.",
                suggestion=(
                    "Compile the file with 'mutyx native build' for Systems mode."
                ),
            )
        elif isinstance(stmt, ast.FieldAssignment):
            self._analyze_field_assignment(stmt, scope, ctx)
        elif isinstance(stmt, ast.IndexAssignment):
            self._analyze_index_assignment(stmt, scope, ctx)
        elif isinstance(stmt, ast.WhenStmt):
            self._analyze_when(stmt, scope, ctx)
        elif isinstance(stmt, ast.LoopStmt):
            self._analyze_loop(stmt, scope, ctx)
        elif isinstance(stmt, (ast.BreakStmt, ast.ContinueStmt)):
            if ctx.loop_depth == 0:
                keyword = "break" if isinstance(stmt, ast.BreakStmt) else "continue"
                self._error(
                    stmt,
                    MTX_CONTROL_FLOW,
                    f"'{keyword}' can only be used inside a loop.",
                    suggestion="Place the statement inside a 'loop' block.",
                )
        elif isinstance(stmt, ast.ReturnStmt):
            self._analyze_return(stmt, scope, ctx)
        elif isinstance(stmt, ast.ExpressionStmt):
            self._analyze_expr(stmt.expression, scope, ctx)
        elif isinstance(stmt, ast.TaskDecl):
            self._error(
                stmt,
                MTX_CONTROL_FLOW,
                "Tasks must be declared at the top level.",
                suggestion="Move the task declaration outside the enclosing block.",
            )
        elif isinstance(stmt, ast.StructureDecl):
            self._error(
                stmt,
                MTX_CONTROL_FLOW,
                "Structures must be declared at the top level.",
            )
        elif isinstance(stmt, ast.IncludeStmt):
            self._error(
                stmt,
                MTX_CONTROL_FLOW,
                "'include' must appear at the top level of a file.",
                suggestion="Move 'include' to the top of the source file.",
            )

    def _analyze_entity(
        self, stmt: ast.EntityDecl, scope: Scope, ctx: FunctionContext
    ) -> None:
        declared: Type | None = None
        if stmt.type_name is not None:
            declared = self._resolve_type_name(stmt.type_name, stmt)
            if declared is VOID or declared is ANY:
                self._error(
                    stmt,
                    MTX_UNKNOWN_TYPE,
                    f"Entity '{stmt.name}' cannot have type {declared}.",
                    suggestion="Use Number, Decimal, Text, Boolean, a structure type or Name[].",
                )
                declared = ERROR

        value_type = self._analyze_expr(stmt.value, scope, ctx, expected=declared)
        if value_type is VOID:
            self._error(
                stmt,
                MTX_VOID_EXPRESSION,
                f"Cannot initialise entity '{stmt.name}' with a Void value.",
                suggestion="Assign an expression that produces a value.",
            )
            value_type = ERROR

        if declared is None:
            declared = value_type

        if not assignable(declared, value_type):
            self._error(
                stmt,
                MTX_TYPE_MISMATCH,
                mismatch_message(declared, value_type),
                suggestion=mismatch_suggestion(declared, value_type),
            )
            declared = ERROR

        slot = ctx.alloc_slot()
        stmt.slot = slot
        stmt.ty = declared
        previous = scope.declare(stmt.name, declared, slot)
        if previous is not None:
            self._error(
                stmt,
                MTX_DUPLICATE_DECLARATION,
                f"Entity '{stmt.name}' is already declared in this scope.",
                suggestion="Assign to the existing entity or choose a different name.",
            )

    def _analyze_assignment(
        self, stmt: ast.Assignment, scope: Scope, ctx: FunctionContext
    ) -> None:
        symbol = scope.lookup(stmt.name)
        if symbol is None:
            self._analyze_expr(stmt.value, scope, ctx)
            self._error(
                stmt,
                MTX_UNKNOWN_IDENTIFIER,
                f"Unknown entity '{stmt.name}'.",
                suggestion=self._did_you_mean(
                    stmt.name,
                    scope.visible_names(),
                    f"Declare it first with 'entity {stmt.name} = ...'.",
                ),
            )
            return
        value_type = self._analyze_expr(stmt.value, scope, ctx, expected=symbol.type)
        stmt.slot = symbol.slot
        stmt.ty = symbol.type
        if value_type is VOID:
            self._error(
                stmt,
                MTX_VOID_EXPRESSION,
                f"Cannot assign a Void value to '{stmt.name}'.",
            )
            return
        if stmt.op == "=":
            result_type = value_type
        else:
            result_type = self._binary_type(stmt.op, symbol.type, value_type, stmt)
        if not assignable(symbol.type, result_type):
            self._error(
                stmt,
                MTX_TYPE_MISMATCH,
                mismatch_message(symbol.type, result_type),
                suggestion=mismatch_suggestion(symbol.type, result_type),
            )
            return
        if stmt.op == "/" and symbol.type is NUMBER:
            self._error(
                stmt,
                MTX_TYPE_MISMATCH,
                "'/' always produces a Decimal, so it cannot be stored in a Number.",
                suggestion="Use core.to_number(total / n) or math.floor(total / n).",
            )

    def _analyze_when(
        self, stmt: ast.WhenStmt, scope: Scope, ctx: FunctionContext
    ) -> None:
        for branch in stmt.branches:
            if branch.condition is not None:
                cond_type = self._analyze_expr(branch.condition, scope, ctx)
                if cond_type is not BOOLEAN and not cond_type.is_error:
                    self._error(
                        branch.condition,
                        MTX_TYPE_MISMATCH,
                        f"Condition of 'when' must be Boolean, but it is {cond_type}.",
                        suggestion="Use a comparison such as 'count > 0'.",
                    )
            self._analyze_block(branch.body, scope, ctx)

    def _analyze_loop(
        self, stmt: ast.LoopStmt, scope: Scope, ctx: FunctionContext
    ) -> None:
        if stmt.count is not None:
            count_type = self._analyze_expr(stmt.count, scope, ctx)
            if count_type is not NUMBER and not count_type.is_error:
                self._error(
                    stmt.count,
                    MTX_TYPE_MISMATCH,
                    f"The loop count must be Number, but it is {count_type}.",
                    suggestion="Use an integer expression, e.g. 'loop 5 { ... }'.",
                )
            stmt.counter_slot = ctx.alloc_slot()
        ctx.loop_depth += 1
        try:
            self._analyze_block(stmt.body, scope, ctx)
        finally:
            ctx.loop_depth -= 1

    def _analyze_return(
        self, stmt: ast.ReturnStmt, scope: Scope, ctx: FunctionContext
    ) -> None:
        if not ctx.is_task:
            self._error(
                stmt,
                MTX_CONTROL_FLOW,
                "'return' can only be used inside a task.",
                suggestion="Wrap the code in a task, or remove the 'return'.",
            )
            if stmt.value is not None:
                self._analyze_expr(stmt.value, scope, ctx)
            return

        declared = ctx.return_type
        stmt.ty = declared
        if stmt.value is None:
            if declared is not VOID and not declared.is_error:
                self._error(
                    stmt,
                    MTX_RETURN_TYPE,
                    f"Task '{ctx.name}' must return {declared}, but 'return' has no value.",
                    suggestion=f"Write 'return <{declared} expression>'.",
                )
            return

        value_type = self._analyze_expr(
            stmt.value, scope, ctx, expected=declared if declared is not VOID else None
        )
        if value_type is VOID:
            self._error(
                stmt.value,
                MTX_VOID_EXPRESSION,
                "Cannot return a Void value.",
                suggestion="Return an expression that produces a value.",
            )
            return
        if declared is VOID:
            self._error(
                stmt,
                MTX_RETURN_TYPE,
                f"Task '{ctx.name}' is declared Void and cannot return a value.",
                suggestion="Remove the returned expression or declare a return type.",
            )
            return
        if not assignable(declared, value_type):
            self._error(
                stmt,
                MTX_RETURN_TYPE,
                f"Cannot return {value_type} from task '{ctx.name}' declared -> {declared}.",
                suggestion=mismatch_suggestion(declared, value_type),
            )

    # -- termination analysis -----------------------------------------
    def _block_terminates(self, block: ast.Block | None) -> bool:
        if block is None or not block.statements:
            return False
        return self._statement_terminates(block.statements[-1])

    def _statement_terminates(self, stmt: ast.Statement) -> bool:
        if isinstance(stmt, ast.ReturnStmt):
            return True
        if isinstance(stmt, ast.Block):
            return self._block_terminates(stmt)
        if isinstance(stmt, ast.WhenStmt):
            branches = stmt.branches
            if not branches or branches[-1].condition is not None:
                return False
            return all(self._block_terminates(branch.body) for branch in branches)
        if isinstance(stmt, ast.LoopStmt):
            return stmt.count is None and not self._block_has_break(stmt.body)
        return False

    def _block_has_break(self, block: ast.Block | None) -> bool:
        if block is None:
            return False
        for stmt in block.statements:
            if isinstance(stmt, ast.BreakStmt):
                return True
            if isinstance(stmt, ast.LoopStmt):
                continue  # breaks belong to the inner loop
            if isinstance(stmt, ast.WhenStmt):
                if any(self._block_has_break(branch.body) for branch in stmt.branches):
                    return True
            if isinstance(stmt, ast.Block) and self._block_has_break(stmt):
                return True
        return False

    # -- expressions ---------------------------------------------------
    def _unary_type(self, op: str, operand_type: Type, node) -> Type:
        """The type of a unary operation, or ``ERROR`` after reporting it.

        Split out from ``_analyze_expr`` so it is a pure function of the
        operator and the operand type: the MutyX port is held to it over every
        operator/type pair in ``tests/test_typecheck_port.py``.
        """
        if operand_type.is_error:
            return ERROR
        if op == "-":
            if not is_numeric(operand_type):
                self._error(
                    node,
                    MTX_INVALID_OPERATION,
                    f"Operator '-' cannot be applied to {operand_type}.",
                    suggestion="Use a Number or Decimal expression.",
                )
                return ERROR
            return operand_type
        if op == "not":
            if operand_type is not BOOLEAN:
                self._error(
                    node,
                    MTX_INVALID_OPERATION,
                    f"Operator 'not' requires Boolean, but got {operand_type}.",
                    suggestion="Use a Boolean expression such as 'flag == false'.",
                )
                return ERROR
            return BOOLEAN
        if op == "~":
            if operand_type is not NUMBER:
                self._error(
                    node,
                    MTX_INVALID_OPERATION,
                    f"Operator '~' requires a Number, but got {operand_type}.",
                    suggestion="Bitwise not works on whole Numbers.",
                )
                return ERROR
            return NUMBER
        return ERROR

    def _analyze_expr(
        self,
        expr: ast.Expression | None,
        scope: Scope,
        ctx: FunctionContext,
        expected: Type | None = None,
    ) -> Type:
        if expr is None:
            return ERROR

        if isinstance(expr, ast.NumberLiteral):
            expr.ty = DECIMAL if expr.is_decimal else NUMBER
            return expr.ty

        if isinstance(expr, ast.TextLiteral):
            expr.ty = TEXT
            return expr.ty

        if isinstance(expr, ast.BooleanLiteral):
            expr.ty = BOOLEAN
            return expr.ty

        if isinstance(expr, ast.ListLiteral):
            return self._analyze_list_literal(expr, scope, ctx, expected)

        if isinstance(expr, ast.IndexAccess):
            return self._analyze_index_access(expr, scope, ctx)

        if isinstance(expr, ast.Identifier):
            symbol = scope.lookup(expr.name)
            if symbol is None:
                self._error(
                    expr,
                    MTX_UNKNOWN_IDENTIFIER,
                    f"Unknown entity '{expr.name}'.",
                    suggestion=self._did_you_mean(
                        expr.name,
                        scope.visible_names(),
                        f"Declare it first with 'entity {expr.name} = ...'.",
                    ),
                )
                expr.ty = ERROR
                return ERROR
            expr.slot = symbol.slot
            expr.ty = symbol.type
            return expr.ty

        if isinstance(expr, ast.Unary):
            expr.ty = self._unary_type(
                expr.op, self._analyze_expr(expr.operand, scope, ctx), expr
            )
            return expr.ty

        if isinstance(expr, ast.Binary):
            left_type = self._analyze_expr(expr.left, scope, ctx)
            right_type = self._analyze_expr(expr.right, scope, ctx)
            expr.ty = self._binary_type(expr.op, left_type, right_type, expr)
            return expr.ty

        if isinstance(expr, ast.Call):
            return self._analyze_call(expr, scope, ctx)

        if isinstance(expr, ast.MemberAccess):
            return self._analyze_member_access(expr, scope, ctx)

        expr.ty = ERROR
        return ERROR

    def _binary_type(
        self, op: str, left: Type, right: Type, node
    ) -> Type:
        if left.is_error or right.is_error:
            return ERROR

        if op in ("and", "or"):
            if left is BOOLEAN and right is BOOLEAN:
                return BOOLEAN
            self._error(
                node,
                MTX_INVALID_OPERATION,
                f"Operator '{op}' requires Boolean operands, but got {left} and {right}.",
                suggestion="Combine comparisons, e.g. 'age > 10 and age < 20'.",
            )
            return ERROR

        if op in ("&", "|", "^", "<<", ">>"):
            if left is NUMBER and right is NUMBER:
                return NUMBER
            self._error(
                node,
                MTX_INVALID_OPERATION,
                f"Operator '{op}' requires Number operands, but got {left} and {right}.",
                suggestion=(
                    "Bitwise operators work on whole Numbers; convert a Decimal "
                    "with math.floor(value) first."
                ),
            )
            return ERROR

        if op == "+":
            if left is TEXT and right is TEXT:
                return TEXT
            if is_numeric(left) and is_numeric(right):
                return numeric_result(left, right)
            suggestion = None
            if TEXT in (left, right):
                suggestion = "Convert the value with core.to_text(value) before concatenating."
            else:
                suggestion = "Use Number/Decimal operands, or Text + Text."
            self._error(
                node,
                MTX_INVALID_OPERATION,
                f"Operator '+' cannot be applied to {left} and {right}.",
                suggestion=suggestion,
            )
            return ERROR

        if op in ("-", "*", "%"):
            if is_numeric(left) and is_numeric(right):
                return numeric_result(left, right)
            self._error(
                node,
                MTX_INVALID_OPERATION,
                f"Operator '{op}' cannot be applied to {left} and {right}.",
                suggestion="Use Number or Decimal operands.",
            )
            return ERROR

        if op == "/":
            if is_numeric(left) and is_numeric(right):
                return DECIMAL
            self._error(
                node,
                MTX_INVALID_OPERATION,
                f"Operator '/' cannot be applied to {left} and {right}.",
                suggestion="Use Number or Decimal operands.",
            )
            return ERROR

        if op in ("==", "!="):
            # Type equality, not object identity: ``left is right`` is true for
            # the primitive singletons but false for two freshly built
            # ``P``/``Number[]`` types, so `a == b` for two values of the same
            # structure was rejected with "Cannot compare P with P" even
            # though the reference allows comparing equal types.
            if left == right or (is_numeric(left) and is_numeric(right)):
                return BOOLEAN
            self._error(
                node,
                MTX_INVALID_OPERATION,
                f"Cannot compare {left} with {right} using '{op}'.",
                suggestion="Compare values of the same type.",
            )
            return ERROR

        if op in ("<", "<=", ">", ">="):
            if (is_numeric(left) and is_numeric(right)) or (
                left is TEXT and right is TEXT
            ):
                return BOOLEAN
            self._error(
                node,
                MTX_INVALID_OPERATION,
                f"Operator '{op}' cannot compare {left} with {right}.",
                suggestion="Compare two Numbers, two Decimals or two Texts.",
            )
            return ERROR

        self._error(node, MTX_INVALID_OPERATION, f"Unknown operator '{op}'.")
        return ERROR

    def _signature_type(self, name: str, node) -> Type:
        if name.endswith("[]"):
            return list_type(self._signature_type(name[:-2], node))
        if name == "Any":
            return ANY
        if name in BUILTIN_TYPES:
            return BUILTIN_TYPES[name]
        if name in self.structures:
            return structure_type(name)
        self._error(
            node,
            MTX_UNKNOWN_TYPE,
            f"Standard library signature refers to unknown type '{name}'.",
        )
        return ERROR

    def _register_builtin(self, qualified_name: str) -> int:
        index = self._builtin_indices.get(qualified_name)
        if index is None:
            index = len(self.builtins)
            self.builtins.append(qualified_name)
            self._builtin_indices[qualified_name] = index
        return index

    def _analyze_call(
        self, expr: ast.Call, scope: Scope, ctx: FunctionContext
    ) -> Type:
        params, returns, label, kind, payload = self._resolve_call_target(expr)

        arg_types: list[Type] = []
        for index, arg in enumerate(expr.args):
            expected = (
                params[index]
                if params is not None and index < len(params)
                else None
            )
            arg_types.append(self._analyze_expr(arg, scope, ctx, expected=expected))
        for arg, arg_type in zip(expr.args, arg_types):
            if arg_type is VOID:
                self._error(
                    arg,
                    MTX_VOID_EXPRESSION,
                    "A Void value cannot be passed as an argument.",
                )

        if params is None:
            expr.ty = ERROR
            return ERROR

        self._check_call(expr, params, arg_types, label)
        expr.param_types = params
        if kind == "user":
            expr.callee_kind = "user"
            expr.function_index = payload
        elif kind == "builtin":
            expr.callee_kind = "builtin"
            expr.builtin_index = payload
        else:
            expr.callee_kind = "struct"
            expr.struct_index = payload
        expr.ty = returns
        return returns

    def _resolve_call_target(self, expr: ast.Call):
        """Resolve a call to a task, a structure constructor or a builtin."""
        if expr.namespace is not None:
            module = expr.namespace
            # 'core' is always available; every other module needs 'include'.
            if module not in self.included and module != "core":
                if module in stdlib_registry.PLANNED_MODULES:
                    self._error(
                        expr,
                        MTX_MODULE_PLANNED,
                        f"Standard library module '{module}' is not implemented in MutyX 0.3.",
                        suggestion=stdlib_registry.PLANNED_MODULES[module],
                    )
                elif module in stdlib_registry.MODULES:
                    self._error(
                        expr,
                        MTX_UNKNOWN_MODULE,
                        f"Module '{module}' is not included in this file.",
                        suggestion=f"Add 'include {module}' at the top of the file.",
                    )
                else:
                    self._error(
                        expr,
                        MTX_UNKNOWN_MODULE,
                        f"Unknown module '{module}'.",
                        suggestion=self._did_you_mean(
                            module,
                            stdlib_registry.available_modules()
                            + list(stdlib_registry.PLANNED_MODULES),
                            "Available modules: "
                            + ", ".join(stdlib_registry.available_modules())
                            + ".",
                        ),
                    )
                return (None, ERROR, "", "", -1)

            functions = stdlib_registry.MODULES[module]
            signature = functions.get(expr.name)
            if signature is None:
                available = (
                    ", ".join(stdlib_registry.module_functions(module)) or "none"
                )
                self._error(
                    expr,
                    MTX_UNKNOWN_FUNCTION,
                    f"Module '{module}' has no function '{expr.name}'.",
                    suggestion=f"Available in {module}: {available}.",
                )
                return (None, ERROR, "", "", -1)

            params = [self._signature_type(name, expr) for name in signature.params]
            returns = self._signature_type(signature.returns, expr)
            return (
                params,
                returns,
                signature.qualified_name,
                "builtin",
                self._register_builtin(signature.qualified_name),
            )

        struct = self.structures.get(expr.name)
        if struct is not None:
            field_types = [ty for _, ty in struct.fields]
            return (
                field_types,
                structure_type(struct.name),
                f"structure {struct.name}",
                "struct",
                self.struct_indices[struct.name],
            )

        info = self.tasks.get(expr.name)
        if info is None:
            suggestion = None
            for module in self.included:
                if expr.name in stdlib_registry.MODULES[module]:
                    suggestion = (
                        f"Call it as '{module}.{expr.name}(...)' and add "
                        f"'include {module}'."
                    )
                    break
            if suggestion is None:
                suggestion = self._did_you_mean(
                    expr.name,
                    list(self.tasks) + list(self.structures),
                    f"Declare it with 'task {expr.name}(...) {{ ... }}'.",
                )
            self._error(
                expr,
                MTX_UNKNOWN_FUNCTION,
                f"Unknown task '{expr.name}'.",
                suggestion=suggestion,
            )
            return (None, ERROR, "", "", -1)

        return (
            info.param_types,
            info.return_type,
            expr.name,
            "user",
            info.function_index,
        )

    def _analyze_list_literal(
        self,
        expr: ast.ListLiteral,
        scope: Scope,
        ctx: FunctionContext,
        expected: Type | None,
    ) -> Type:
        item_types = [
            self._analyze_expr(item, scope, ctx) for item in expr.items
        ]
        if any(item_type.is_error for item_type in item_types):
            expr.ty = list_type(ERROR)
            return expr.ty

        element: Type | None = None
        if (
            expected is not None
            and expected.kind == "list"
            and expected.element is not None
            and not expected.element.is_error
            and all(assignable(expected.element, t) for t in item_types)
        ):
            element = expected.element

        if element is None:
            if not item_types:
                self._error(
                    expr,
                    MTX_TYPE_MISMATCH,
                    "Cannot infer the element type of an empty list.",
                    suggestion=(
                        "Annotate it, e.g. 'entity values: Number[] = []'."
                    ),
                )
                expr.ty = list_type(ERROR)
                return expr.ty
            if all(is_numeric(t) for t in item_types):
                element = NUMBER
                for item_type in item_types:
                    element = numeric_result(element, item_type)
            else:
                element = item_types[0]
                for index, item_type in enumerate(item_types[1:], start=1):
                    if item_type == element:
                        continue
                    self._error(
                        expr.items[index],
                        MTX_TYPE_MISMATCH,
                        "List elements must all have the same type; "
                        f"expected {element}, but got {item_type}.",
                        suggestion=mismatch_suggestion(element, item_type),
                    )
                    expr.ty = list_type(ERROR)
                    return expr.ty

        expr.ty = list_type(element)
        return expr.ty

    def _analyze_index_access(
        self, expr: ast.IndexAccess, scope: Scope, ctx: FunctionContext
    ) -> Type:
        target_type = self._analyze_expr(expr.target, scope, ctx)
        index_type = self._analyze_expr(expr.index, scope, ctx)
        if index_type is not NUMBER and not index_type.is_error:
            self._error(
                expr.index,
                MTX_TYPE_MISMATCH,
                f"List index must be Number, but it is {index_type}.",
                suggestion="Use an integer expression, e.g. 'items[0]'.",
            )
        if not is_list(target_type):
            if not target_type.is_error:
                self._error(
                    expr,
                    MTX_INVALID_OPERATION,
                    f"Only a list can be indexed, but the target is {target_type}.",
                    suggestion="Index a value declared as 'Type[]'.",
                )
            expr.ty = ERROR
            return ERROR
        expr.ty = target_type.element or ERROR
        return expr.ty

    def _analyze_member_access(
        self, expr: ast.MemberAccess, scope: Scope, ctx: FunctionContext
    ) -> Type:
        target_type = self._analyze_expr(expr.target, scope, ctx)
        info = (
            self.structures.get(target_type.name)
            if target_type.kind == "struct"
            else None
        )
        if info is None:
            if not target_type.is_error:
                self._error(
                    expr,
                    MTX_INVALID_OPERATION,
                    f"Field access requires a structure, but the target is "
                    f"{target_type}.",
                    suggestion="Field access works on structure values.",
                )
            expr.ty = ERROR
            return ERROR
        for index, (name, ty) in enumerate(info.fields):
            if name == expr.field:
                expr.field_index = index
                expr.ty = ty
                return ty
        self._error(
            expr,
            MTX_UNKNOWN_IDENTIFIER,
            f"Structure '{info.name}' has no field '{expr.field}'.",
            suggestion=self._did_you_mean(
                expr.field,
                [name for name, _ in info.fields],
                "Available fields: "
                + ", ".join(name for name, _ in info.fields)
                + ".",
            ),
        )
        expr.ty = ERROR
        return ERROR

    def _analyze_each_loop(
        self, stmt: ast.EachLoopStmt, scope: Scope, ctx: FunctionContext
    ) -> None:
        iterable_type = self._analyze_expr(stmt.iterable, scope, ctx)
        if not is_list(iterable_type):
            if not iterable_type.is_error:
                self._error(
                    stmt.iterable,
                    MTX_INVALID_OPERATION,
                    f"'loop each' requires a list, but got {iterable_type}.",
                    suggestion="Iterate a value declared as 'Type[]'.",
                )
            element_type = ERROR
        else:
            element_type = iterable_type.element or ERROR

        stmt.list_slot = ctx.alloc_slot()
        stmt.index_slot = ctx.alloc_slot()
        stmt.item_slot = ctx.alloc_slot()
        saved_slot = ctx.next_slot
        body_scope = Scope(scope)
        body_scope.declare(stmt.target_name, element_type, stmt.item_slot)

        ctx.loop_depth += 1
        try:
            self._analyze_block(stmt.body, body_scope, ctx, new_scope=False)
        finally:
            ctx.loop_depth -= 1
        ctx.next_slot = saved_slot

    def _analyze_field_assignment(
        self, stmt: ast.FieldAssignment, scope: Scope, ctx: FunctionContext
    ) -> None:
        target_type = self._analyze_expr(stmt.target, scope, ctx)
        info = (
            self.structures.get(target_type.name)
            if target_type.kind == "struct"
            else None
        )
        if info is None:
            self._analyze_expr(stmt.value, scope, ctx)
            if not target_type.is_error:
                self._error(
                    stmt,
                    MTX_INVALID_OPERATION,
                    "Field assignment requires a structure, but the target "
                    f"is {target_type}.",
                    suggestion="Field assignment works on structure values.",
                )
            return

        field_index = -1
        field_type = ERROR
        for index, (name, ty) in enumerate(info.fields):
            if name == stmt.field:
                field_index = index
                field_type = ty
                break
        if field_index < 0:
            self._analyze_expr(stmt.value, scope, ctx)
            self._error(
                stmt,
                MTX_UNKNOWN_IDENTIFIER,
                f"Structure '{info.name}' has no field '{stmt.field}'.",
                suggestion=self._did_you_mean(
                    stmt.field,
                    [name for name, _ in info.fields],
                    "Available fields: "
                    + ", ".join(name for name, _ in info.fields)
                    + ".",
                ),
            )
            return

        stmt.field_index = field_index
        stmt.ty = field_type
        value_type = self._analyze_expr(
            stmt.value, scope, ctx, expected=field_type
        )
        if stmt.op == "=":
            result_type = value_type
        else:
            result_type = self._binary_type(
                stmt.op, field_type, value_type, stmt
            )
        if not assignable(field_type, result_type):
            self._error(
                stmt,
                MTX_TYPE_MISMATCH,
                mismatch_message(field_type, result_type),
                suggestion=mismatch_suggestion(field_type, result_type),
            )

    def _analyze_index_assignment(
        self, stmt: ast.IndexAssignment, scope: Scope, ctx: FunctionContext
    ) -> None:
        symbol = scope.lookup(stmt.name)
        if symbol is None:
            self._analyze_expr(stmt.index, scope, ctx)
            self._analyze_expr(stmt.value, scope, ctx)
            self._error(
                stmt,
                MTX_UNKNOWN_IDENTIFIER,
                f"Unknown entity '{stmt.name}'.",
                suggestion=self._did_you_mean(
                    stmt.name,
                    scope.visible_names(),
                    f"Declare it first with 'entity {stmt.name} = ...'.",
                ),
            )
            return
        stmt.slot = symbol.slot
        index_type = self._analyze_expr(stmt.index, scope, ctx)
        if index_type is not NUMBER and not index_type.is_error:
            self._error(
                stmt.index,
                MTX_TYPE_MISMATCH,
                f"List index must be Number, but it is {index_type}.",
                suggestion="Use an integer expression, e.g. 'items[0]'.",
            )
        if not is_list(symbol.type):
            self._analyze_expr(stmt.value, scope, ctx)
            self._error(
                stmt,
                MTX_INVALID_OPERATION,
                f"'{stmt.name}' is a {symbol.type}, not a list, so it cannot be indexed.",
                suggestion="Index a value declared as 'Type[]'.",
            )
            return

        element_type = symbol.type.element or ERROR
        stmt.ty = element_type
        value_type = self._analyze_expr(
            stmt.value, scope, ctx, expected=element_type
        )
        if stmt.op != "=":
            self._error(
                stmt,
                MTX_NOT_IMPLEMENTED,
                "Compound assignment to a list element is not supported.",
                suggestion=(
                    f"Write '{stmt.name}[i] = {stmt.name}[i] {stmt.op} value'."
                ),
            )
            return
        if not assignable(element_type, value_type):
            self._error(
                stmt,
                MTX_TYPE_MISMATCH,
                mismatch_message(element_type, value_type),
                suggestion=mismatch_suggestion(element_type, value_type),
            )

    def _check_call(
        self,
        expr: ast.Call,
        param_types: list[Type],
        arg_types: list[Type],
        label: str,
    ) -> None:
        if len(param_types) != len(arg_types):
            self._error(
                expr,
                MTX_ARGUMENT_COUNT,
                f"'{label}' expects {len(param_types)} argument(s), but {len(arg_types)} were given.",
                suggestion=(
                    "Pass exactly "
                    f"{len(param_types)} argument(s): "
                    + ", ".join(str(t) for t in param_types)
                    + "."
                ),
            )
            return
        for index, (expected, actual) in enumerate(zip(param_types, arg_types)):
            if not assignable(expected, actual):
                self._error(
                    expr.args[index],
                    MTX_WRONG_ARGUMENT_TYPE,
                    f"Argument {index + 1} of '{label}' expects {expected}, but got {actual}.",
                    suggestion=mismatch_suggestion(expected, actual),
                )


def analyze(
    program: ast.Program,
    file: str = "<source>",
    diagnostics: DiagnosticBag | None = None,
) -> AnalysisResult:
    """Run semantic analysis over *program*; diagnostics are collected."""
    return SemanticAnalyzer(program, file=file, diagnostics=diagnostics).analyze()
