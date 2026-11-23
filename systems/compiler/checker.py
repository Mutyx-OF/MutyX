"""Systems-mode semantic analysis for the native compiler.

This is deliberately a *separate* checker from the managed analyser.  Systems
mode has different rules: no heap objects, no garbage collector, no Text
values, explicit pointers behind ``unsafe``, and 32-bit integer semantics.

Only the subset implemented by :mod:`systems.compiler.codegen` is accepted;
everything else is rejected with ``MTX5002`` so nothing is silently
miscompiled.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from compiler import ast_nodes as ast
from compiler.diagnostics import (
    MTX_CONTROL_FLOW,
    MTX_DUPLICATE_DECLARATION,
    MTX_MISSING_RETURN,
    MTX_NATIVE_UNSUPPORTED,
    MTX_RETURN_TYPE,
    MTX_UNKNOWN_IDENTIFIER,
    MTX_VOID_EXPRESSION,
    DiagnosticBag,
)

NUMBER = "Number"
BOOLEAN = "Boolean"
POINTER = "Pointer"
VOID = "Void"
TEXT = "Text"

VALUE_TYPES = {NUMBER, BOOLEAN, POINTER}

#: qualified builtin name -> (argument types, return type, requires unsafe)
BUILTINS: dict[str, tuple[list[str], str, bool]] = {
    "memory.alloc": ([NUMBER], POINTER, True),
    "memory.free": ([POINTER], VOID, True),
    "memory.load": ([POINTER], NUMBER, True),
    "memory.store": ([POINTER, NUMBER], VOID, True),
    "memory.load_byte": ([POINTER], NUMBER, True),
    "memory.store_byte": ([POINTER, NUMBER], VOID, True),
    "memory.volatile_load": ([POINTER], NUMBER, True),
    "memory.volatile_store": ([POINTER, NUMBER], VOID, True),
    "io.outb": ([NUMBER, NUMBER], VOID, True),
    "io.inb": ([NUMBER], NUMBER, True),
}
BUILTIN_ORDER = list(BUILTINS)


@dataclass
class NativeTask:
    name: str
    params: list[ast.Parameter]
    param_types: list[str]
    return_type: str
    body: ast.Block
    max_slots: int = 0
    index: int = 0


@dataclass
class NativeScript:
    statements: list[ast.Statement]
    max_slots: int = 0


@dataclass
class NativeAnalysis:
    tasks: list[NativeTask] = field(default_factory=list)
    script: NativeScript | None = None
    task_map: dict[str, NativeTask] = field(default_factory=dict)


@dataclass
class _Symbol:
    name: str
    ty: str
    slot: int


class _Scope:
    def __init__(self, parent: "_Scope | None" = None) -> None:
        self.parent = parent
        self.symbols: dict[str, _Symbol] = {}

    def lookup(self, name: str) -> _Symbol | None:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.symbols:
                return scope.symbols[name]
            scope = scope.parent
        return None


class _Function:
    def __init__(
        self,
        name: str,
        return_type: str,
        is_script: bool,
        next_slot: int = 0,
    ) -> None:
        self.name = name
        self.return_type = return_type
        self.is_script = is_script
        self.next_slot = next_slot
        self.max_slots = next_slot
        self.loop_depth = 0
        self.unsafe_depth = 0

    def alloc(self) -> int:
        slot = self.next_slot
        self.next_slot += 1
        self.max_slots = max(self.max_slots, self.next_slot)
        return slot


class NativeChecker:
    def __init__(self, diagnostics: DiagnosticBag, word_size: int = 4) -> None:
        self.diagnostics = diagnostics
        self.word_size = word_size
        self.analysis = NativeAnalysis()
        self.scope: _Scope | None = None
        self.function: _Function | None = None

    # -- diagnostics ---------------------------------------------------
    def _error(self, node: ast.Node, code: str, message: str, suggestion=None):
        self.diagnostics.error(
            code,
            message,
            line=node.line,
            column=node.column,
            suggestion=suggestion,
        )

    def _unsupported(self, node: ast.Node, what: str) -> None:
        self._error(
            node,
            MTX_NATIVE_UNSUPPORTED,
            f"{what} is not supported by the native Systems compiler yet.",
            suggestion=(
                "Use Number, Boolean or Pointer values, tasks, when, loop, "
                "display and unsafe memory access."
            ),
        )

    # -- scopes --------------------------------------------------------
    def _push_scope(self) -> None:
        self.scope = _Scope(self.scope)

    def _pop_scope(self) -> None:
        assert self.scope is not None
        self.scope = self.scope.parent

    def _declare(self, node: ast.Node, name: str, ty: str) -> _Symbol:
        assert self.scope is not None
        if self.scope.symbols.get(name) is not None:
            self._error(
                node,
                MTX_DUPLICATE_DECLARATION,
                f"'{name}' is already declared in this scope.",
                suggestion="Rename one of the entities.",
            )
        assert self.function is not None
        symbol = _Symbol(name, ty, self.function.alloc())
        self.scope.symbols[name] = symbol
        return symbol

    def _lookup(self, node: ast.Node, name: str) -> _Symbol | None:
        symbol = self.scope.lookup(name) if self.scope else None
        if symbol is None:
            self._error(
                node,
                MTX_UNKNOWN_IDENTIFIER,
                f"Unknown identifier '{name}'.",
                suggestion="Declare it with 'entity' before using it.",
            )
        return symbol

    # -- entry point ---------------------------------------------------
    def check(self, program: ast.Program) -> NativeAnalysis:
        script_statements: list[ast.Statement] = []
        for statement in program.statements:
            if isinstance(statement, ast.TaskDecl):
                self._declare_task(statement)
            elif isinstance(statement, (ast.IncludeStmt, ast.StructureDecl)):
                self._unsupported(statement, "include/structure")
            else:
                script_statements.append(statement)

        self.analysis.script = NativeScript(statements=script_statements)
        for task in self.analysis.tasks:
            self._check_task(task)

        self.function = _Function("__script__", VOID, True)
        self.scope = None
        self._push_scope()
        for statement in script_statements:
            self._statement(statement)
        self.analysis.script.max_slots = self.function.max_slots
        self._pop_scope()
        return self.analysis

    # -- tasks ---------------------------------------------------------
    def _resolve_type(self, node: ast.Node, name: str | None) -> str:
        if name is None:
            return VOID
        if name in {NUMBER, BOOLEAN, POINTER}:
            return name
        if name == TEXT:
            self._error(
                node,
                MTX_NATIVE_UNSUPPORTED,
                "Text values are not supported in native Systems code yet.",
                suggestion="Use display with a text literal, or numbers.",
            )
            return NUMBER
        self._unsupported(node, f"type '{name}'")
        return NUMBER

    def _declare_task(self, node: ast.TaskDecl) -> None:
        if node.name in self.analysis.task_map:
            self._error(
                node,
                MTX_DUPLICATE_DECLARATION,
                f"Task '{node.name}' is already declared.",
                suggestion="Rename one of the tasks.",
            )
            return
        param_types: list[str] = []
        seen: set[str] = set()
        for parameter in node.params:
            param_types.append(self._resolve_type(parameter, parameter.type_name))
            if parameter.name in seen:
                self._error(
                    parameter,
                    MTX_DUPLICATE_DECLARATION,
                    f"Parameter '{parameter.name}' is declared twice.",
                )
            seen.add(parameter.name)
        return_type = self._resolve_type(node, node.return_type_name)
        if return_type == VOID:
            return_type = VOID
        task = NativeTask(
            name=node.name,
            params=node.params,
            param_types=param_types,
            return_type=return_type,
            body=node.body,
            index=len(self.analysis.tasks),
        )
        node.function_index = task.index
        self.analysis.tasks.append(task)
        self.analysis.task_map[node.name] = task

    def _check_task(self, task: NativeTask) -> None:
        self.function = _Function(task.name, task.return_type, False, len(task.params))
        self.scope = None
        self._push_scope()
        for index, parameter in enumerate(task.params):
            parameter.slot = index
            assert self.scope is not None
            self.scope.symbols[parameter.name] = _Symbol(
                parameter.name, task.param_types[index], index
            )
        self._block_body(task.body)
        if task.return_type != VOID and not self._terminates(task.body):
            self._error(
                task.body,
                MTX_MISSING_RETURN,
                f"Task '{task.name}' must return a {task.return_type} value on every path.",
                suggestion="Add a return statement, or return Void.",
            )
        task.max_slots = self.function.max_slots
        self._pop_scope()

    # -- statements ----------------------------------------------------
    def _block_body(self, block: ast.Block | None) -> None:
        if block is None:
            return
        saved = self.function.next_slot
        self._push_scope()
        for statement in block.statements:
            self._statement(statement)
        self._pop_scope()
        self.function.next_slot = saved

    def _statement(self, statement: ast.Statement) -> None:
        assert self.function is not None
        if isinstance(statement, ast.Block):
            self._block_body(statement)
        elif isinstance(statement, ast.EntityDecl):
            self._entity(statement)
        elif isinstance(statement, ast.Assignment):
            self._assignment(statement)
        elif isinstance(statement, ast.DisplayStmt):
            ty = self._expr(statement.value)
            statement.value_type = ty
            if ty not in {NUMBER, BOOLEAN, TEXT}:
                self._error(
                    statement,
                    MTX_VOID_EXPRESSION,
                    "display needs a Number, Boolean or text literal.",
                )
            elif ty == TEXT and not isinstance(statement.value, ast.TextLiteral):
                self._unsupported(statement, "Text variables")
        elif isinstance(statement, ast.WhenStmt):
            self._when(statement)
        elif isinstance(statement, ast.LoopStmt):
            self._loop(statement)
        elif isinstance(statement, (ast.BreakStmt, ast.ContinueStmt)):
            if self.function.loop_depth == 0:
                self._error(
                    statement,
                    MTX_CONTROL_FLOW,
                    f"'{type(statement).__name__[:-4].lower()}' used outside a loop.",
                    suggestion="Put it inside a loop.",
                )
        elif isinstance(statement, ast.ReturnStmt):
            self._return(statement)
        elif isinstance(statement, ast.UnsafeStmt):
            self.function.unsafe_depth += 1
            self._block_body(statement.body)
            self.function.unsafe_depth -= 1
        elif isinstance(statement, ast.ExpressionStmt):
            self._expr(statement.expression)
        elif isinstance(statement, ast.TaskDecl):
            self._unsupported(statement, "nested task")
        elif isinstance(statement, (ast.FieldAssignment, ast.IndexAssignment)):
            self._unsupported(statement, "structure/list assignment")
        elif isinstance(statement, (ast.EachLoopStmt, ast.IncludeStmt, ast.StructureDecl)):
            self._unsupported(statement, type(statement).__name__)
        else:  # pragma: no cover - future AST nodes
            self._unsupported(statement, type(statement).__name__)

    def _entity(self, statement: ast.EntityDecl) -> None:
        value_type = self._expr(statement.value)
        if statement.type_name is not None:
            declared = self._resolve_type(statement, statement.type_name)
            if declared != value_type and value_type != "Error":
                self._error(
                    statement,
                    MTX_RETURN_TYPE,
                    f"Cannot store {value_type} in a {declared} entity.",
                )
            ty = declared
        else:
            ty = value_type
        if ty == TEXT:
            self._unsupported(statement, "Text entities")
            ty = NUMBER
        if ty == VOID:
            self._error(
                statement,
                MTX_VOID_EXPRESSION,
                "A Void call cannot be stored in an entity.",
            )
            ty = NUMBER
        symbol = self._declare(statement, statement.name, ty)
        statement.slot = symbol.slot

    def _assignment(self, statement: ast.Assignment) -> None:
        symbol = self._lookup(statement, statement.name)
        value_type = self._expr(statement.value)
        if symbol is None:
            return
        statement.slot = symbol.slot
        if statement.op != "=":
            if symbol.ty != NUMBER or value_type != NUMBER:
                self._error(
                    statement,
                    MTX_NATIVE_UNSUPPORTED,
                    "Compound assignment is only available for Numbers.",
                )
            return
        if symbol.ty != value_type:
            self._error(
                statement,
                MTX_RETURN_TYPE,
                f"Cannot store {value_type} in '{statement.name}' ({symbol.ty}).",
            )

    def _when(self, statement: ast.WhenStmt) -> None:
        if not statement.branches:
            self._error(statement, MTX_NATIVE_UNSUPPORTED, "Empty 'when' statement.")
            return
        for branch in statement.branches:
            if branch.condition is not None:
                ty = self._expr(branch.condition)
                if ty != BOOLEAN:
                    self._error(
                        branch.condition,
                        MTX_RETURN_TYPE,
                        f"'when' condition must be Boolean, got {ty}.",
                    )
            self._block_body(branch.body)

    def _loop(self, statement: ast.LoopStmt) -> None:
        if statement.count is not None:
            ty = self._expr(statement.count)
            if ty != NUMBER:
                self._error(
                    statement.count,
                    MTX_RETURN_TYPE,
                    f"Loop count must be a Number, got {ty}.",
                )
        assert self.function is not None
        if statement.count is not None:
            statement.counter_slot = self.function.alloc()
        self.function.loop_depth += 1
        self._block_body(statement.body)
        self.function.loop_depth -= 1

    def _return(self, statement: ast.ReturnStmt) -> None:
        assert self.function is not None
        if self.function.is_script:
            self._error(
                statement,
                MTX_CONTROL_FLOW,
                "'return' cannot be used outside a task.",
            )
            return
        if statement.value is None:
            if self.function.return_type != VOID:
                self._error(
                    statement,
                    MTX_RETURN_TYPE,
                    f"Task must return a {self.function.return_type} value.",
                )
            return
        ty = self._expr(statement.value)
        if self.function.return_type == VOID:
            self._error(
                statement,
                MTX_RETURN_TYPE,
                "A Void task cannot return a value.",
            )
        elif ty != self.function.return_type:
            self._error(
                statement,
                MTX_RETURN_TYPE,
                f"Task returns {self.function.return_type}, got {ty}.",
            )

    # -- termination ---------------------------------------------------
    def _terminates(self, statement: ast.Statement | None) -> bool:
        if statement is None:
            return False
        if isinstance(statement, ast.ReturnStmt):
            return True
        if isinstance(statement, ast.Block):
            return any(self._terminates(item) for item in statement.statements)
        if isinstance(statement, ast.WhenStmt):
            has_else = any(branch.condition is None for branch in statement.branches)
            return has_else and all(
                self._terminates(branch.body) for branch in statement.branches
            )
        if isinstance(statement, ast.UnsafeStmt):
            return self._terminates(statement.body)
        return False

    # -- expressions ---------------------------------------------------
    def _expr(self, expression: ast.Expression | None) -> str:
        if expression is None:
            return "Error"
        if isinstance(expression, ast.NumberLiteral):
            if expression.is_decimal:
                self._unsupported(expression, "Decimal")
                return NUMBER
            bits = self.word_size * 8
            limit = 2 ** (bits - 1)
            if not -limit <= expression.value <= limit - 1:
                self._error(
                    expression,
                    MTX_NATIVE_UNSUPPORTED,
                    f"Native Numbers are {bits}-bit signed integers on this target; "
                    "this literal is out of range.",
                    suggestion=f"Keep values between {-limit} and {limit - 1}.",
                )
            return NUMBER
        if isinstance(expression, ast.BooleanLiteral):
            return BOOLEAN
        if isinstance(expression, ast.TextLiteral):
            return TEXT
        if isinstance(expression, ast.Identifier):
            symbol = self._lookup(expression, expression.name)
            if symbol is None:
                return "Error"
            expression.slot = symbol.slot
            return symbol.ty
        if isinstance(expression, ast.Unary):
            ty = self._expr(expression.operand)
            if expression.op == "-":
                if ty != NUMBER:
                    self._error(expression, MTX_RETURN_TYPE, "Unary '-' needs a Number.")
                return NUMBER
            if expression.op == "not":
                if ty != BOOLEAN:
                    self._error(expression, MTX_RETURN_TYPE, "'not' needs a Boolean.")
                return BOOLEAN
            self._unsupported(expression, f"unary '{expression.op}'")
            return NUMBER
        if isinstance(expression, ast.Binary):
            return self._binary(expression)
        if isinstance(expression, ast.Call):
            return self._call(expression)
        self._unsupported(expression, type(expression).__name__)
        return "Error"

    def _binary(self, expression: ast.Binary) -> str:
        left = self._expr(expression.left)
        right = self._expr(expression.right)
        op = expression.op
        if op in {"+", "-", "*", "/", "%"}:
            if left != NUMBER or right != NUMBER:
                self._error(
                    expression,
                    MTX_RETURN_TYPE,
                    f"Operator '{op}' needs two Numbers.",
                )
            return NUMBER
        if op in {"<", "<=", ">", ">="}:
            if left != right or left not in {NUMBER, POINTER}:
                self._error(
                    expression,
                    MTX_RETURN_TYPE,
                    f"Operator '{op}' needs two Numbers or two Pointers.",
                )
            return BOOLEAN
        if op in {"==", "!="}:
            if left != right:
                self._error(
                    expression,
                    MTX_RETURN_TYPE,
                    f"Cannot compare {left} with {right}.",
                )
            return BOOLEAN
        if op in {"and", "or"}:
            if left != BOOLEAN or right != BOOLEAN:
                self._error(
                    expression,
                    MTX_RETURN_TYPE,
                    f"Operator '{op}' needs two Booleans.",
                )
            return BOOLEAN
        self._unsupported(expression, f"operator '{op}'")
        return "Error"

    def _call(self, expression: ast.Call) -> str:
        if expression.namespace is not None:
            qualified = f"{expression.namespace}.{expression.name}"
            signature = BUILTINS.get(qualified)
            if signature is None:
                self._error(
                    expression,
                    MTX_UNKNOWN_IDENTIFIER,
                    f"Unknown Systems builtin '{qualified}'.",
                    suggestion=(
                        "Available: " + ", ".join(sorted(BUILTINS)) + "."
                    ),
                )
                return "Error"
            arg_types, return_type, requires_unsafe = signature
            if requires_unsafe and (self.function is None or self.function.unsafe_depth == 0):
                self._error(
                    expression,
                    MTX_NATIVE_UNSUPPORTED,
                    f"'{qualified}' must be used inside an 'unsafe' block.",
                    suggestion="Wrap memory and port access in 'unsafe { ... }'.",
                )
            self._check_args(expression, arg_types)
            expression.callee_kind = "native_builtin"
            expression.builtin_index = BUILTIN_ORDER.index(qualified)
            return return_type

        task = self.analysis.task_map.get(expression.name)
        if task is None:
            self._error(
                expression,
                MTX_UNKNOWN_IDENTIFIER,
                f"Unknown task '{expression.name}'.",
                suggestion="Declare the task before the script runs.",
            )
            return "Error"
        self._check_args(expression, task.param_types)
        expression.callee_kind = "native_task"
        expression.function_index = task.index
        return task.return_type

    def _check_args(self, call: ast.Call, expected: list[str]) -> None:
        if len(call.args) != len(expected):
            self._error(
                call,
                MTX_RETURN_TYPE,
                f"Expected {len(expected)} argument(s), got {len(call.args)}.",
            )
        for index, (arg, ty) in enumerate(zip(call.args, expected)):
            actual = self._expr(arg)
            if actual != ty and actual != "Error":
                self._error(
                    arg,
                    MTX_RETURN_TYPE,
                    f"Argument {index + 1} must be {ty}, got {actual}.",
                )


def check_native(
    program: ast.Program, diagnostics: DiagnosticBag, word_size: int = 4
) -> NativeAnalysis:
    return NativeChecker(diagnostics, word_size).check(program)
