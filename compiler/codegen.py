"""Bytecode generator: annotated AST -> IR -> ``.mtyxc`` image."""

from __future__ import annotations

import datetime

from runtime.instructions import Op

from . import ast_nodes as ast
from .bytecode import (
    FORMAT_VERSION,
    TYPE_CODES,
    BytecodeProgram,
    FunctionInfo,
)
from .diagnostics import MTX_CODEGEN_ERROR
from .ir import IRBuildError, IRFunction
from .semantic import AnalysisResult
from .typesystem import DECIMAL, NUMBER, VOID, Type

COMPILER_ID = "MutyX Compiler 0.5.0"

_BINARY_OPS = {
    "+": Op.ADD,
    "-": Op.SUB,
    "*": Op.MUL,
    "/": Op.DIV,
    "%": Op.MOD,
    "==": Op.EQ,
    "!=": Op.NE,
    "<": Op.LT,
    "<=": Op.LE,
    ">": Op.GT,
    ">=": Op.GE,
    "&": Op.BAND,
    "|": Op.BOR,
    "^": Op.BXOR,
    "<<": Op.SHL,
    ">>": Op.SHR,
}


class CodegenError(Exception):
    def __init__(
        self, code: str, message: str, line: int = 1, column: int = 1, suggestion=None
    ) -> None:
        self.code = code
        self.message = message
        self.line = line
        self.column = column
        self.suggestion = suggestion
        super().__init__(f"{code}: {message}")


class ConstantPool:
    def __init__(self) -> None:
        self.values: list = []
        self._indices: dict[tuple, int] = {}

    def add(self, value: object) -> int:
        key = (type(value).__name__, value)
        index = self._indices.get(key)
        if index is None:
            index = len(self.values)
            self.values.append(value)
            self._indices[key] = index
        return index


class BytecodeGenerator:
    def __init__(
        self,
        result: AnalysisResult,
        file: str = "<source>",
        compiled_at: str | None = None,
    ) -> None:
        self.result = result
        self.file = file
        self.pool = ConstantPool()
        self.builder: IRFunction | None = None
        self.loops: list[tuple] = []  # (break_label, continue_label)
        self.compiled_at = compiled_at or datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat(timespec="seconds")

    # -- helpers -------------------------------------------------------
    @property
    def ir(self) -> IRFunction:
        if self.builder is None:  # pragma: no cover - internal invariant
            raise CodegenError(MTX_CODEGEN_ERROR, "no active function")
        return self.builder

    def _emit(self, op: Op, *operands, pops=None, pushes=None, line=1) -> None:
        self.ir.emit(op, *operands, pops=pops, pushes=pushes, line=line)

    def _constant(self, value: object, line: int) -> None:
        self._emit(Op.CONST, self.pool.add(value), line=line)

    def _type_code(self, ty: Type, line: int) -> int:
        try:
            return TYPE_CODES[str(ty)]
        except KeyError:
            raise CodegenError(
                MTX_CODEGEN_ERROR,
                f"Type '{ty}' cannot be represented in MutyX 0.3 bytecode.",
                line=line,
            ) from None

    # -- driver --------------------------------------------------------
    def generate(self) -> BytecodeProgram:
        script = self._build_script()
        tasks = [self._build_task(info) for info in self.result.tasks]

        code = bytearray()
        functions: list[FunctionInfo] = []
        debug: list[tuple[int, int]] = []

        for index, ir_function in enumerate([script] + tasks):
            try:
                max_stack = ir_function.compute_max_stack()
                blob, pairs = ir_function.assemble(len(code))
            except IRBuildError as exc:
                raise CodegenError(
                    MTX_CODEGEN_ERROR, f"internal code generation failure: {exc}"
                ) from None
            functions.append(
                FunctionInfo(
                    name=ir_function.name,
                    kind=0 if index == 0 else 1,
                    param_types=[str(ty) for ty in ir_function.param_types],
                    return_type=str(ir_function.return_type),
                    code_offset=len(code),
                    code_length=len(blob),
                    max_locals=ir_function.max_locals,
                    max_stack=max_stack,
                )
            )
            code += blob
            debug.extend(pairs)

        return BytecodeProgram(
            constants=list(self.pool.values),
            functions=functions,
            code=bytes(code),
            entry=0,
            metadata=self._metadata(functions),
            debug_lines=debug,
        )

    def _metadata(self, functions: list[FunctionInfo]) -> dict:
        return {
            "language": "MutyX",
            "compiler": COMPILER_ID,
            "compiled_at": self.compiled_at,
            "format": f"{FORMAT_VERSION[0]}.{FORMAT_VERSION[1]}",
            "source": self.file,
            "modules": list(self.result.modules),
            "builtins": list(self.result.builtins),
            "structs": [
                {
                    "name": name,
                    "fields": [[field, str(ty)] for field, ty in info.fields],
                }
                for name, info in self.result.structures.items()
            ],
            "functions": [
                {
                    "name": function.name,
                    "params": list(function.param_types),
                    "returns": function.return_type,
                }
                for function in functions
            ],
        }

    def _build_script(self) -> IRFunction:
        self.builder = IRFunction(
            name="__script__",
            kind="script",
            param_types=[],
            return_type=VOID,
            max_locals=self.result.script_max_locals,
        )
        last_line = 1
        for stmt in self.result.program.statements:
            if isinstance(stmt, (ast.TaskDecl, ast.StructureDecl, ast.IncludeStmt)):
                continue
            last_line = stmt.line
            self._statement(stmt)
        self._emit(Op.HALT, line=last_line)
        return self.builder

    def _build_task(self, info) -> IRFunction:
        self.builder = IRFunction(
            name=info.name,
            kind="task",
            param_types=list(info.param_types),
            return_type=info.return_type,
            max_locals=info.max_locals,
        )
        last_line = info.decl.line
        if info.decl.body is not None:
            for stmt in info.decl.body.statements:
                last_line = stmt.line
                self._statement(stmt)
        pops = 1 if info.return_type is not VOID else 0
        self._emit(Op.RET, pops=pops, line=last_line)
        return self.builder

    # -- statements ----------------------------------------------------
    def _statement(self, stmt: ast.Statement) -> None:
        line = stmt.line

        if isinstance(stmt, ast.EntityDecl):
            target = getattr(stmt, "ty", None)
            self._emit_expr(stmt.value, target)
            self._emit(Op.STORE, stmt.slot, line=line)
            return

        if isinstance(stmt, ast.Assignment):
            target = getattr(stmt, "ty", None)
            if stmt.op == "=":
                self._emit_expr(stmt.value, target)
                self._emit(Op.STORE, stmt.slot, line=line)
            else:
                self._emit(Op.LOAD, stmt.slot, line=line)
                self._emit_expr(stmt.value, target)
                self._emit(_BINARY_OPS[stmt.op], line=line)
                self._emit(Op.STORE, stmt.slot, line=line)
            return

        if isinstance(stmt, ast.DisplayStmt):
            value_type = self._expr(stmt.value)
            self._emit(Op.DISPLAY, self._display_code(value_type, line), line=line)
            return

        if isinstance(stmt, ast.WhenStmt):
            end = self.ir.new_label()
            for branch in stmt.branches:
                if branch.condition is None:
                    self._block(branch.body)
                    break
                next_branch = self.ir.new_label()
                self._expr(branch.condition)
                self._emit(Op.JUMP_IF_FALSE, next_branch, line=branch.line)
                self._block(branch.body)
                self._emit(Op.JUMP, end, line=branch.line)
                self.ir.mark(next_branch)
            self.ir.mark(end)
            return

        if isinstance(stmt, ast.LoopStmt):
            self._loop(stmt)
            return

        if isinstance(stmt, ast.EachLoopStmt):
            self._each_loop(stmt)
            return

        if isinstance(stmt, ast.FieldAssignment):
            self._field_assignment(stmt)
            return

        if isinstance(stmt, ast.IndexAssignment):
            self._index_assignment(stmt)
            return

        if isinstance(stmt, ast.BreakStmt):
            if not self.loops:
                raise CodegenError(
                    MTX_CODEGEN_ERROR, "'break' outside a loop reached the code generator."
                )
            self._emit(Op.JUMP, self.loops[-1][0], line=line)
            return

        if isinstance(stmt, ast.ContinueStmt):
            if not self.loops:
                raise CodegenError(
                    MTX_CODEGEN_ERROR, "'continue' outside a loop reached the code generator."
                )
            self._emit(Op.JUMP, self.loops[-1][1], line=line)
            return

        if isinstance(stmt, ast.ReturnStmt):
            target = getattr(stmt, "ty", None)
            if stmt.value is None:
                self._emit(Op.RET, pops=0, line=line)
            else:
                self._emit_expr(stmt.value, target)
                self._emit(Op.RET, pops=1, line=line)
            return

        if isinstance(stmt, ast.ExpressionStmt):
            value_type = self._expr(stmt.expression)
            if value_type is not VOID:
                self._emit(Op.POP, line=line)
            return

        if isinstance(stmt, ast.TaskDecl):
            raise CodegenError(
                MTX_CODEGEN_ERROR,
                "nested task declarations are not supported in MutyX 0.3.",
                line=line,
            )

        raise CodegenError(
            MTX_CODEGEN_ERROR,
            f"unsupported statement {type(stmt).__name__} in the code generator.",
            line=line,
        )

    def _loop(self, stmt: ast.LoopStmt) -> None:
        line = stmt.line
        if stmt.count is not None:
            counter_slot = getattr(stmt, "counter_slot", None)
            if counter_slot is None:
                raise CodegenError(
                    MTX_CODEGEN_ERROR, "loop counter slot was not allocated.", line=line
                )
            start = self.ir.new_label()
            condition = self.ir.new_label()
            step = self.ir.new_label()
            end = self.ir.new_label()

            self._emit_expr(stmt.count, NUMBER)
            self._emit(Op.STORE, counter_slot, line=line)
            self._emit(Op.JUMP, condition, line=line)
            self.ir.mark(start)
            # A counted loop is still a loop: `break` leaves it and
            # `continue` jumps to the counter step.  Without this entry the
            # code generator rejected both inside `loop N { ... }`.
            self.loops.append((end, step))
            try:
                self._block(stmt.body)
            finally:
                self.loops.pop()
            self.ir.mark(step)
            self._emit(Op.LOAD, counter_slot, line=line)
            self._constant(1, line)
            self._emit(Op.SUB, line=line)
            self._emit(Op.STORE, counter_slot, line=line)
            self.ir.mark(condition)
            self._emit(Op.LOAD, counter_slot, line=line)
            self._constant(0, line)
            self._emit(Op.GT, line=line)
            self._emit(Op.JUMP_IF_TRUE, start, line=line)
            self.ir.mark(end)
            return

        start = self.ir.new_label()
        end = self.ir.new_label()
        self.ir.mark(start)
        self.loops.append((end, start))
        try:
            self._block(stmt.body)
        finally:
            self.loops.pop()
        self._emit(Op.JUMP, start, line=line)
        self.ir.mark(end)

    def _each_loop(self, stmt: ast.EachLoopStmt) -> None:
        line = stmt.line
        start = self.ir.new_label()
        condition = self.ir.new_label()
        step = self.ir.new_label()
        end = self.ir.new_label()

        self._expr(stmt.iterable)
        self._emit(Op.STORE, stmt.list_slot, line=line)
        self._constant(0, line)
        self._emit(Op.STORE, stmt.index_slot, line=line)
        self._emit(Op.JUMP, condition, line=line)

        self.ir.mark(start)
        self._emit(Op.LOAD, stmt.list_slot, line=line)
        self._emit(Op.LOAD, stmt.index_slot, line=line)
        self._emit(Op.INDEX_GET, line=line)
        self._emit(Op.STORE, stmt.item_slot, line=line)

        self.loops.append((end, step))
        try:
            self._block(stmt.body)
        finally:
            self.loops.pop()

        self.ir.mark(step)
        self._emit(Op.LOAD, stmt.index_slot, line=line)
        self._constant(1, line)
        self._emit(Op.ADD, line=line)
        self._emit(Op.STORE, stmt.index_slot, line=line)

        self.ir.mark(condition)
        self._emit(Op.LOAD, stmt.index_slot, line=line)
        self._emit(Op.LOAD, stmt.list_slot, line=line)
        self._emit(Op.LEN, line=line)
        self._emit(Op.LT, line=line)
        self._emit(Op.JUMP_IF_TRUE, start, line=line)
        self.ir.mark(end)

    def _field_assignment(self, stmt: ast.FieldAssignment) -> None:
        line = stmt.line
        if stmt.op == "=":
            self._expr(stmt.target)
            self._emit_expr(stmt.value, stmt.ty)
            self._emit(Op.SETFIELD, stmt.field_index, line=line)
            return
        self._expr(stmt.target)
        self._emit(Op.DUP, line=line)
        self._emit(Op.GETFIELD, stmt.field_index, line=line)
        self._emit_expr(stmt.value, stmt.ty)
        self._emit(_BINARY_OPS[stmt.op], line=line)
        self._emit(Op.SETFIELD, stmt.field_index, line=line)

    def _index_assignment(self, stmt: ast.IndexAssignment) -> None:
        line = stmt.line
        self._emit(Op.LOAD, stmt.slot, line=line)
        self._expr(stmt.index)
        self._emit_expr(stmt.value, stmt.ty)
        self._emit(Op.INDEX_SET, line=line)

    def _block(self, block: ast.Block | None) -> None:
        if block is None:
            return
        for stmt in block.statements:
            self._statement(stmt)

    # -- expressions ---------------------------------------------------
    def _display_code(self, ty: Type, line: int) -> int:
        if ty.kind == "list":
            return 7
        if ty.kind == "struct":
            return 8
        return self._type_code(ty, line)

    def _emit_expr(self, expr: ast.Expression, target: Type | None = None) -> Type:
        value_type = self._expr(expr)
        if target is DECIMAL and value_type is NUMBER:
            self._emit(Op.CONVERT, TYPE_CODES["Decimal"], line=expr.line)
            return DECIMAL
        return value_type

    def _expr(self, expr: ast.Expression | None) -> Type:
        if expr is None:
            raise CodegenError(MTX_CODEGEN_ERROR, "missing expression.")

        line = expr.line

        if isinstance(expr, ast.NumberLiteral):
            self._constant(expr.value, line)
            return DECIMAL if expr.is_decimal else NUMBER

        if isinstance(expr, ast.TextLiteral):
            self._constant(expr.value, line)
            return expr.ty

        if isinstance(expr, ast.BooleanLiteral):
            self._constant(bool(expr.value), line)
            return expr.ty

        if isinstance(expr, ast.Identifier):
            self._emit(Op.LOAD, expr.slot, line=line)
            return expr.ty

        if isinstance(expr, ast.ListLiteral):
            return self._list_literal(expr)

        if isinstance(expr, ast.IndexAccess):
            self._expr(expr.target)
            self._expr(expr.index)
            self._emit(Op.INDEX_GET, line=line)
            return expr.ty

        if isinstance(expr, ast.MemberAccess):
            self._expr(expr.target)
            self._emit(Op.GETFIELD, expr.field_index, line=line)
            return expr.ty

        if isinstance(expr, ast.Unary):
            # The positive magnitude of the signed minimum is not itself an
            # encodable Number constant. Fold this one spelling into the
            # minimum so bytecode images preserve the full signed 64-bit range.
            if (
                expr.op == "-"
                and isinstance(expr.operand, ast.NumberLiteral)
                and not expr.operand.is_decimal
                and expr.operand.raw == "9223372036854775808"
            ):
                self._constant(-(2**63), line)
                return expr.ty
            self._expr(expr.operand)
            unary_ops = {"-": Op.NEG, "not": Op.NOT, "~": Op.BNOT}
            self._emit(unary_ops[expr.op], line=line)
            return expr.ty

        if isinstance(expr, ast.Binary):
            if expr.op in ("and", "or"):
                end = self.ir.new_label()
                self._expr(expr.left)
                self._emit(Op.DUP, line=line)
                op = Op.JUMP_IF_FALSE if expr.op == "and" else Op.JUMP_IF_TRUE
                self._emit(op, end, line=line)
                self._emit(Op.POP, line=line)
                self._expr(expr.right)
                self.ir.mark(end)
                return expr.ty
            self._expr(expr.left)
            self._expr(expr.right)
            self._emit(_BINARY_OPS[expr.op], line=line)
            return expr.ty

        if isinstance(expr, ast.Call):
            return self._call(expr)

        raise CodegenError(
            MTX_CODEGEN_ERROR,
            f"unsupported expression {type(expr).__name__} in the code generator.",
            line=line,
        )

    def _list_literal(self, expr: ast.ListLiteral) -> Type:
        line = expr.line
        element = (
            expr.ty.element
            if expr.ty is not None and expr.ty.kind == "list"
            else None
        )
        for item in expr.items:
            if element is None or element.is_error:
                self._expr(item)
            else:
                self._emit_expr(item, element)
        count = len(expr.items)
        if count > 0xFFFF:
            raise CodegenError(
                MTX_CODEGEN_ERROR,
                f"List literal has {count} elements; the format supports 65535.",
                line=line,
            )
        self._emit(Op.NEW_LIST, count, pops=count, pushes=1, line=line)
        return expr.ty

    def _call(self, expr: ast.Call) -> Type:
        line = expr.line
        param_types = getattr(expr, "param_types", [])
        for index, arg in enumerate(expr.args):
            target = param_types[index] if index < len(param_types) else None
            self._emit_expr(arg, target)

        argc = len(expr.args)
        if argc > 0xFF:
            raise CodegenError(
                MTX_CODEGEN_ERROR,
                f"'{expr.name}' is called with {argc} arguments; the format supports 255.",
                line=line,
            )
        returns_value = expr.ty is not VOID
        pushes = 1 if returns_value else 0

        if expr.callee_kind == "user":
            self._emit(
                Op.CALL,
                expr.function_index,
                argc,
                pops=argc,
                pushes=pushes,
                line=line,
            )
        elif expr.callee_kind == "builtin":
            self._emit(
                Op.CALL_BUILTIN,
                expr.builtin_index,
                argc,
                pops=argc,
                pushes=pushes,
                line=line,
            )
        elif expr.callee_kind == "struct":
            self._emit(
                Op.NEW_STRUCT,
                expr.struct_index,
                pops=argc,
                pushes=1,
                line=line,
            )
        else:  # pragma: no cover - semantic analysis guarantees a callee kind
            raise CodegenError(
                MTX_CODEGEN_ERROR, f"unresolved call to '{expr.name}'.", line=line
            )
        return expr.ty
