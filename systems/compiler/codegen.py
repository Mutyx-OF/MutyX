"""Lower the checked Systems subset to 32-bit x86 machine code.

Values live in ``eax``; ``ecx``/``edx`` are scratch.  Every task uses a frame
pointer and a fixed local-slot layout documented in ``abi.py``.  Calls and
memory accesses are emitted as real machine instructions; there is no VM.
"""

from __future__ import annotations

from compiler import ast_nodes as ast

from systems.backend.assembler import (
    EAX,
    EBP,
    ECX,
    EDX,
    ESP,
    AssemblerError,
    NativeAssembler,
)
from systems.backend.linker import NativeObject

from .checker import BOOLEAN, NUMBER, NativeAnalysis, NativeTask

class CodegenError(Exception):
    """Raised when a checked node cannot be encoded."""


class NativeCodegen:
    def __init__(self, analysis: NativeAnalysis, slot_size: int = 4) -> None:
        if slot_size not in (4, 8):
            raise CodegenError("slot size must be 4 or 8 bytes")
        self.analysis = analysis
        self.slot_size = slot_size
        self.wide = slot_size == 8
        self.asm = NativeAssembler()
        self.strings: dict[str, str] = {}
        self.epilogue = ""
        self.break_targets: list[str] = []
        self.continue_targets: list[str] = []
        self.next_label = 0
        self.next_string = 0

    # -- helpers -------------------------------------------------------
    def label(self, prefix: str) -> str:
        self.next_label += 1
        return f"__{prefix}_{self.next_label}"

    def string(self, text: str) -> str:
        if text in self.strings:
            return self.strings[text]
        try:
            encoded = text.encode("ascii")
        except UnicodeEncodeError:
            raise CodegenError("text literals must be ASCII in native Systems code")
        label = f"__str_{self.next_string}"
        self.next_string += 1
        self.strings[text] = label
        self.asm.data_label(label)
        self.asm.data_bytes(encoded + b"\x00")
        return label

    def slot_disp(self, slot: int) -> int:
        return -self.slot_size * (slot + 1)

    def load_slot(self, slot: int) -> None:
        self.asm.mov_reg_local(EAX, self.slot_disp(slot), self.wide)

    def store_slot(self, slot: int) -> None:
        self.asm.mov_local_reg(self.slot_disp(slot), EAX, self.wide)

    def copy_slot(self, destination: int, source: int) -> None:
        self.asm.mov_reg_local(EAX, self.slot_disp(source), self.wide)
        self.asm.mov_local_reg(self.slot_disp(destination), EAX, self.wide)

    # -- program -------------------------------------------------------
    def generate(self) -> NativeObject:
        """Emit a relocatable program object (no boot entry, no runtime)."""
        for index, task in enumerate(self.analysis.tasks):
            self._emit_task(task, f"__task_{index}")
        script = self.analysis.script
        if script is None:
            raise CodegenError("missing script")
        self._emit_function("__script__", script.statements, script.max_slots, 0, None)
        try:
            code, data, relocations = self.asm.assemble_object()
        except AssemblerError as exc:
            raise CodegenError(str(exc)) from exc
        return NativeObject(
            name="program",
            code=code,
            data=data,
            code_symbols=self.asm.symbols,
            data_symbols=self.asm.data_symbols,
            relocations=relocations,
        )

    def _emit_task(self, task: NativeTask, label: str) -> None:
        self._emit_function(
            label,
            task.body.statements,
            task.max_slots,
            len(task.params),
            task.return_type,
        )

    def _emit_function(
        self,
        label: str,
        statements: list[ast.Statement],
        max_slots: int,
        param_count: int,
        return_type: str | None,
    ) -> None:
        self.asm.label(label)
        self.asm.push_reg(EBP, self.wide)
        self.asm.mov_reg_reg(EBP, ESP, self.wide)
        if max_slots:
            self.asm.sub_reg_imm(ESP, max_slots * self.slot_size, self.wide)
        for index in range(param_count):
            # return address (slot_size bytes) + saved ebp (slot_size bytes)
            offset = self.slot_size * 2 + self.slot_size * (param_count - 1 - index)
            self.asm.mov_reg_local(EAX, offset, self.wide)
            self.asm.mov_local_reg(self.slot_disp(index), EAX, self.wide)
        self.epilogue = self.label("epilogue")
        for statement in statements:
            self._statement(statement)
        if return_type not in (None, "Void"):
            self.asm.mov_reg_imm(EAX, 0)
        self.asm.label(self.epilogue)
        self.asm.mov_reg_reg(ESP, EBP, self.wide)
        self.asm.pop_reg(EBP, self.wide)
        self.asm.ret()

    # -- statements ----------------------------------------------------
    def _statement(self, statement: ast.Statement) -> None:
        if isinstance(statement, ast.Block):
            for item in statement.statements:
                self._statement(item)
        elif isinstance(statement, ast.EntityDecl):
            self._expr(statement.value)
            self.store_slot(statement.slot)
        elif isinstance(statement, ast.Assignment):
            if statement.op == "=":
                self._expr(statement.value)
            else:
                self.load_slot(statement.slot)
                self.asm.push_reg(EAX, self.wide)
                self._expr(statement.value)
                self.asm.mov_reg_reg(ECX, EAX, self.wide)
                self.asm.pop_reg(EAX, self.wide)
                self._binary_op(statement.op)
            self.store_slot(statement.slot)
        elif isinstance(statement, ast.DisplayStmt):
            self._display(statement)
        elif isinstance(statement, ast.WhenStmt):
            self._when(statement)
        elif isinstance(statement, ast.LoopStmt):
            self._loop(statement)
        elif isinstance(statement, ast.BreakStmt):
            self.asm.jmp_label(self.break_targets[-1])
        elif isinstance(statement, ast.ContinueStmt):
            self.asm.jmp_label(self.continue_targets[-1])
        elif isinstance(statement, ast.ReturnStmt):
            if statement.value is not None:
                self._expr(statement.value)
            self.asm.jmp_label(self.epilogue)
        elif isinstance(statement, ast.UnsafeStmt):
            if statement.body is not None:
                for item in statement.body.statements:
                    self._statement(item)
        elif isinstance(statement, ast.ExpressionStmt):
            self._expr(statement.expression)
        else:
            raise CodegenError(
                f"cannot encode statement {type(statement).__name__}"
            )

    def _display(self, statement: ast.DisplayStmt) -> None:
        if isinstance(statement.value, ast.TextLiteral):
            label = self.string(statement.value.value)
            self.asm.mov_reg_abs(EAX, label)
            self.asm.call_label("__rt_print_text")
            return
        value_type = getattr(statement, "value_type", NUMBER)
        self._expr(statement.value)
        if value_type == BOOLEAN:
            self.asm.call_label("__rt_print_bool")
        else:
            self.asm.call_label("__rt_print_number")

    def _when(self, statement: ast.WhenStmt) -> None:
        end = self.label("when_end")
        for branch in statement.branches:
            next_branch = self.label("when_next")
            if branch.condition is not None:
                self._expr(branch.condition)
                self.asm.test_reg_reg(EAX, EAX)
                self.asm.jcc_label("z", next_branch)
            if branch.body is not None:
                for item in branch.body.statements:
                    self._statement(item)
            self.asm.jmp_label(end)
            self.asm.label(next_branch)
        self.asm.label(end)

    def _loop(self, statement: ast.LoopStmt) -> None:
        start = self.label("loop_start")
        end = self.label("loop_end")
        cont = self.label("loop_continue")
        self.break_targets.append(end)
        self.continue_targets.append(cont)
        if statement.count is None:
            self.asm.label(start)
            if statement.body is not None:
                for item in statement.body.statements:
                    self._statement(item)
            self.asm.label(cont)
            self.asm.jmp_label(start)
        else:
            self._expr(statement.count)
            self.store_slot(statement.counter_slot)
            self.asm.label(start)
            self.load_slot(statement.counter_slot)
            self.asm.cmp_reg_imm(EAX, 0, self.wide)
            self.asm.jcc_label("le", end)
            if statement.body is not None:
                for item in statement.body.statements:
                    self._statement(item)
            self.asm.label(cont)
            self.load_slot(statement.counter_slot)
            self.asm.sub_reg_imm(EAX, 1, self.wide)
            self.store_slot(statement.counter_slot)
            self.asm.jmp_label(start)
        self.asm.label(end)
        self.break_targets.pop()
        self.continue_targets.pop()

    # -- expressions ---------------------------------------------------
    def _expr(self, expression: ast.Expression | None) -> None:
        if expression is None:
            raise CodegenError("missing expression")
        if isinstance(expression, ast.NumberLiteral):
            self.asm.mov_reg_imm(EAX, expression.value, self.wide)
        elif isinstance(expression, ast.BooleanLiteral):
            self.asm.mov_reg_imm(EAX, 1 if expression.value else 0, self.wide)
        elif isinstance(expression, ast.Identifier):
            self.load_slot(expression.slot)
        elif isinstance(expression, ast.Unary):
            self._expr(expression.operand)
            if expression.op == "-":
                self.asm.neg_reg(EAX, self.wide)
            elif expression.op == "not":
                self.asm.test_reg_reg(EAX, EAX, self.wide)
                self.asm.setcc_al("e")
                self.asm.movzx_eax_al()
            else:
                raise CodegenError(f"unsupported unary '{expression.op}'")
        elif isinstance(expression, ast.Binary):
            self._binary(expression)
        elif isinstance(expression, ast.Call):
            self._call(expression)
        else:
            raise CodegenError(
                f"cannot encode expression {type(expression).__name__}"
            )

    def _binary(self, expression: ast.Binary) -> None:
        op = expression.op
        if op in {"and", "or"}:
            short = self.label("short")
            end = self.label("bool_end")
            self._expr(expression.left)
            self.asm.test_reg_reg(EAX, EAX, self.wide)
            self.asm.jcc_label("z" if op == "and" else "nz", short)
            self._expr(expression.right)
            self.asm.test_reg_reg(EAX, EAX, self.wide)
            self.asm.setcc_al("ne")
            self.asm.movzx_eax_al()
            self.asm.jmp_label(end)
            self.asm.label(short)
            self.asm.mov_reg_imm(EAX, 0 if op == "and" else 1, self.wide)
            self.asm.label(end)
            return

        self._expr(expression.left)
        self.asm.push_reg(EAX, self.wide)
        self._expr(expression.right)
        self.asm.mov_reg_reg(ECX, EAX, self.wide)
        self.asm.pop_reg(EAX, self.wide)
        self._binary_op(op)

    def _binary_op(self, op: str) -> None:
        wide = self.wide
        if op == "+":
            self.asm.add_reg_reg(EAX, ECX, wide)
        elif op == "-":
            self.asm.sub_reg_reg(EAX, ECX, wide)
        elif op == "*":
            self.asm.imul_reg_reg(EAX, ECX, wide)
        elif op == "/":
            if wide:
                self.asm.cqo()
            else:
                self.asm.cdq()
            self.asm.idiv_reg(ECX, wide)
        elif op == "%":
            if wide:
                self.asm.cqo()
            else:
                self.asm.cdq()
            self.asm.idiv_reg(ECX, wide)
            self.asm.mov_reg_reg(EAX, EDX, wide)
        elif op in {"<", "<=", ">", ">=", "==", "!="}:
            self.asm.cmp_reg_reg(EAX, ECX, wide)
            self.asm.setcc_al(
                {
                    "<": "l",
                    "<=": "le",
                    ">": "g",
                    ">=": "ge",
                    "==": "e",
                    "!=": "ne",
                }[op]
            )
            self.asm.movzx_eax_al()
        else:
            raise CodegenError(f"unsupported operator '{op}'")

    def _call(self, call: ast.Call) -> None:
        if call.callee_kind == "native_task":
            for argument in call.args:
                self._expr(argument)
                self.asm.push_reg(EAX, self.wide)
            self.asm.call_label(f"__task_{call.function_index}")
            if call.args:
                self.asm.add_reg_imm(ESP, self.slot_size * len(call.args), self.wide)
            return
        if call.callee_kind != "native_builtin":
            raise CodegenError(f"unresolved call '{call.name}'")
        from .checker import BUILTIN_ORDER

        name = BUILTIN_ORDER[call.builtin_index]
        if name == "memory.alloc":
            self._expr(call.args[0])
            self.asm.call_label("__rt_alloc")
        elif name == "memory.free":
            self._expr(call.args[0])
            self.asm.call_label("__rt_free")
        elif name in {"memory.load", "memory.volatile_load"}:
            self._expr(call.args[0])
            self.asm.mov_reg_ptr(EAX, EAX, self.wide)
        elif name in {"memory.store", "memory.volatile_store"}:
            self._expr(call.args[0])
            self.asm.push_reg(EAX, self.wide)
            self._expr(call.args[1])
            self.asm.pop_reg(ECX, self.wide)
            self.asm.mov_ptr_reg(ECX, EAX, self.wide)
        elif name == "memory.load_byte":
            self._expr(call.args[0])
            self.asm.mov_reg_byte_ptr(EAX, EAX)
        elif name == "memory.store_byte":
            self._expr(call.args[0])
            self.asm.push_reg(EAX, self.wide)
            self._expr(call.args[1])
            self.asm.pop_reg(ECX, self.wide)
            self.asm.mov_byte_ptr_reg(ECX, 0, 0)
        elif name == "io.outb":
            self._expr(call.args[0])
            self.asm.push_reg(EAX, self.wide)
            self._expr(call.args[1])
            self.asm.pop_reg(EDX, self.wide)
            self.asm.out_dx_al()
        elif name == "io.inb":
            self._expr(call.args[0])
            self.asm.mov_reg_reg(EDX, EAX, self.wide)
            self.asm.xor_reg_reg(EAX, EAX, self.wide)
            self.asm.in_al_dx()
        else:  # pragma: no cover - checker keeps this closed
            raise CodegenError(f"unsupported builtin '{name}'")
