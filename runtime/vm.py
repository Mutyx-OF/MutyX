"""The MutyX virtual machine.

Architecture: **stack based**, one operand stack per VM (frames record their
base), one locals array per call frame, absolute jump offsets, explicit frames
with a return address.  Rationale is documented in docs/vm.md.

The VM never imports Python's ``eval`` and never executes MutyX as Python: each
instruction is dispatched explicitly below.  Python is only the host that runs
the interpreter loop.

Values on the stack:

* ``int``       Number (checked against the signed 64-bit range)
* ``float``     Decimal
* ``bool``      Boolean
* ``TextObject`` Text (heap allocated)
* ``None``      placeholder (locals before initialisation)

Roots for the collector: constant pool, operand stack, every frame's locals.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field
from typing import Callable

from compiler.bytecode import BytecodeProgram, FunctionInfo
from compiler.diagnostics import (
    MTX_ARGUMENT_ERROR,
    MTX_DIVISION_BY_ZERO,
    MTX_EXECUTION_LIMIT,
    MTX_LIST_INDEX,
    MTX_NUMBER_OVERFLOW,
    MTX_RUNTIME_TYPE_ERROR,
    MTX_STACK_OVERFLOW,
    MTX_UNKNOWN_FIELD,
)
from stdlib import registry as stdlib_registry

from .garbage_collector import TracingCollector
from .instructions import Op
from .loader import BytecodeLoadError, load_bytes  # noqa: F401  (re-exported)
from .memory import Heap, HeapObject, ListObject, StructObject, TextObject
from .runtime_errors import MutyxRuntimeError

NUM_MIN = -(2**63)
NUM_MAX = 2**63 - 1

MAX_CALL_DEPTH = 1024
DEFAULT_GC_THRESHOLD = 64 * 1024


class _ExitRequested(Exception):
    def __init__(self, code: int) -> None:
        self.code = code
        super().__init__(f"exit {code}")


@dataclass
class Frame:
    function_index: int
    locals: list
    stack_base: int
    return_pc: int | None


@dataclass
class ExecutionResult:
    exit_code: int = 0
    error: MutyxRuntimeError | None = None
    steps: int = 0
    heap: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error is None and self.exit_code == 0


@dataclass
class _DecodedFunction:
    info: FunctionInfo
    code: dict[int, tuple[Op, tuple]]
    next_offset: dict[int, int]
    #: offset -> (opcode, operands, next offset).  One dict lookup in the
    #: interpreter loop instead of two plus a function call.
    steps: dict[int, tuple[Op, tuple, int]]
    start: int
    end: int


class VirtualMachine:
    def __init__(
        self,
        program: BytecodeProgram,
        output: Callable[[str], None] | None = None,
        flush: Callable[[], None] | None = None,
        error_output: Callable[[str], None] | None = None,
        input_source: Callable[[], str] | None = None,
        gc_threshold: int = DEFAULT_GC_THRESHOLD,
        max_call_depth: int = MAX_CALL_DEPTH,
        max_steps: int | None = None,
        arguments: list[str] | None = None,
        decoded_functions: list[_DecodedFunction] | None = None,
    ) -> None:
        self.program = program
        self.write = output if output is not None else sys.stdout.write
        self.write_error = (
            error_output if error_output is not None else sys.stderr.write
        )
        if flush is not None:
            self._flush = flush
        elif output is None:
            self._flush = sys.stdout.flush
        else:
            self._flush = None
        self._flush_error = None if error_output is not None else sys.stderr.flush
        self.arguments = list(arguments) if arguments else []
        self._input_source = (
            input_source if input_source is not None else sys.stdin.readline
        )
        self.max_call_depth = max_call_depth
        self.max_steps = max_steps
        self.runtime_version = "1.1"
        self.structs = program.metadata.get("structs", [])
        self.struct_fields = {
            entry["name"]: [field[0] for field in entry["fields"]]
            for entry in self.structs
        }

        self.heap = Heap(gc_threshold=gc_threshold)
        self.collector = TracingCollector()
        self.heap.set_collector(lambda heap: self.collect_garbage())

        # Roots must exist before the first allocation: a small gc_threshold
        # can run a collection while the constant pool is still being built.
        self.constants: list = []
        self.stack: list = []
        self.frames: list[Frame] = []
        for value in program.constants:
            self.constants.append(
                self.heap.alloc_text(value) if isinstance(value, str) else value
            )

        builtin_names = program.metadata.get("builtins", [])
        self.builtins = []
        for name in builtin_names:
            signature = stdlib_registry.get_builtin(name)
            if signature is None:  # pragma: no cover - loader rejects this
                raise BytecodeLoadError(
                    "MTX3013",
                    f"Bytecode requires unknown standard library function '{name}'.",
                )
            self.builtins.append(signature)

        # Guest-task worker VMs execute helper tasks from the same immutable
        # bytecode image. Reuse its decoded instruction tables instead of
        # rescanning the whole bootstrap image once per spawned guest task.
        self.decoded = (
            decoded_functions
            if decoded_functions is not None
            else self._decode(program)
        )
        self.steps = 0
        self.pc = 0
        self.exit_code = 0
        self.exit_requested = False
        self.error: MutyxRuntimeError | None = None
        #: Set by ``RET`` when the outermost call finishes; ``call_function``
        #: reads it to return a spawned task's value to the thread module.
        self.return_value = None
        #: Created lazily by the ``threads`` module, closed by ``run``.
        self.thread_registry = None

    # -- program decoding ---------------------------------------------
    @staticmethod
    def _decode(program: BytecodeProgram) -> list[_DecodedFunction]:
        decoded: list[_DecodedFunction] = []
        for index, function in enumerate(program.functions):
            code: dict[int, tuple[Op, tuple]] = {}
            for offset, op, operands in program.instructions(index):
                code[offset] = (op, operands)
            offsets = sorted(code)
            next_offset: dict[int, int] = {}
            for position, offset in enumerate(offsets):
                if position + 1 < len(offsets):
                    next_offset[offset] = offsets[position + 1]
            steps: dict[int, tuple[Op, tuple, int]] = {}
            for offset in offsets:
                op, operands = code[offset]
                # The last instruction (a terminator) keeps its own offset as
                # "next"; it returns before the value is used.
                steps[offset] = (op, operands, next_offset.get(offset, offset))
            decoded.append(
                _DecodedFunction(
                    info=function,
                    code=code,
                    next_offset=next_offset,
                    steps=steps,
                    start=function.code_offset,
                    end=offsets[-1] if offsets else function.code_offset,
                )
            )
        return decoded

    # -- public API ----------------------------------------------------
    def call_function(self, function_index: int, arguments: list):
        """Run one function on a fresh VM and return its value.

        Used by the ``threads`` module: a worker thread gets its own VM over
        the same (immutable) bytecode, its own heap, stack and frames.  The
        caller must pass arguments already allocated on this VM's heap and
        rooted for the duration of the call.
        """
        if self.frames:
            raise RuntimeError("call_function requires a fresh VM")
        if not 0 <= function_index < len(self.decoded):
            raise ValueError(f"no function with index {function_index}")
        info = self.decoded[function_index].info
        if len(arguments) != info.arity:
            raise ValueError(
                f"'{info.name}' takes {info.arity} argument(s), "
                f"not {len(arguments)}"
            )
        locals_ = list(arguments) + [None] * (info.max_locals - len(arguments))
        self.frames.append(
            Frame(
                function_index=function_index,
                locals=locals_,
                stack_base=0,
                return_pc=None,
            )
        )
        result = self.run(cleanup=False)
        if result.error is not None:
            raise result.error
        return self.return_value

    def run(self, cleanup: bool = True) -> ExecutionResult:
        try:
            self._execute()
            exit_code = self.exit_code
        except _ExitRequested as exc:
            exit_code = exc.code
            self.exit_code = exc.code
        except MutyxRuntimeError as exc:
            self.error = exc
            exit_code = 1
        except RecursionError:  # pragma: no cover - defensive
            self.error = MutyxRuntimeError(
                MTX_STACK_OVERFLOW, "The host ran out of call stack."
            )
            exit_code = 1
        finally:
            # A VM's own spawned tasks are joined before the VM finishes, so
            # a program cannot leave worker threads behind.
            if self.thread_registry is not None:
                self.thread_registry.close()
            # Modules that own OS resources (networking sockets) free them
            # here, so a program that errors before `close` does not leak.
            # A worker VM (call_function) shares its parent's process and must
            # not run the global cleanup, which would close the parent's
            # sockets out from under it.
            if cleanup:
                stdlib_registry.shutdown()
        return ExecutionResult(
            exit_code=exit_code,
            error=self.error,
            steps=self.steps,
            heap=self.heap.stats(),
        )

    def request_exit(self, code: int) -> None:
        self.exit_requested = True
        self.exit_code = code

    def flush_output(self) -> None:
        if self._flush is not None:
            self._flush()

    def flush_error(self) -> None:
        if self._flush_error is not None:
            self._flush_error()

    def read_line(self) -> str:
        """Read one line of MutyX program input; "" at end of input."""
        if self._input_source is None:
            return ""
        try:
            line = self._input_source()
        except (EOFError, OSError):
            return ""
        if line is None:
            return ""
        return line.rstrip("\r\n")

    def collect_garbage(self) -> int:
        freed = self.collector.collect(self.heap, self._live_values())
        self.heap.collections += 1
        self.heap.after_collection()
        return freed

    def _live_values(self):
        yield from self.constants
        yield from self.stack
        for frame in self.frames:
            yield from frame.locals

    # -- errors --------------------------------------------------------
    def _fail(self, code: str, message: str, suggestion: str | None = None):
        line = self.program.line_for_offset(self.pc) if self.program.debug_lines else 0
        function = (
            self.decoded[self.frames[-1].function_index].info.name
            if self.frames
            else None
        )
        raise MutyxRuntimeError(
            code,
            message,
            suggestion=suggestion,
            line=line,
            function=function,
        )

    # -- helpers -------------------------------------------------------
    def _pop(self):
        if not self.stack:  # pragma: no cover - verifier prevents this
            self._fail(MTX_RUNTIME_TYPE_ERROR, "Operand stack underflow.")
        return self.stack.pop()

    def _push(self, value) -> None:
        self.stack.append(value)

    def _box(self, value):
        if isinstance(value, str):
            return self.heap.alloc_text(value)
        if isinstance(value, list):
            return self.heap.alloc_list([self._box(item) for item in value])
        return value

    def box(self, value):
        """Box a native value for storage on the heap.

        Builtins receive their arguments unboxed, so a builtin that writes a
        value *into* a heap object (``collections.push``) must box it first:
        an unboxed ``str`` stored in a ``Text[]`` used to break every later
        operation that needs a real Text (``a + b``, ``text.length(a)``).
        """
        return self._box(value)

    # -- value formatting ----------------------------------------------
    def format_value(self, value) -> str:
        """Render a value for display, core.to_text and core.write."""
        if isinstance(value, TextObject):
            return value.value
        if isinstance(value, ListObject):
            return "[" + ", ".join(
                self._container_text(item) for item in value.items
            ) + "]"
        if isinstance(value, StructObject):
            names = self.struct_fields.get(value.type_name, [])
            parts = []
            for index, field in enumerate(value.fields):
                name = names[index] if index < len(names) else f"{index}"
                parts.append(f"{name}={self._container_text(field)}")
            return f"{value.type_name}({', '.join(parts)})"
        return stdlib_registry.format_value(value)

    def _container_text(self, value) -> str:
        if isinstance(value, TextObject):
            escaped = (
                value.value.replace("\\", "\\\\")
                .replace('"', '\\"')
                .replace("\n", "\\n")
            )
            return f'"{escaped}"'
        return self.format_value(value)

    @staticmethod
    def _native(value):
        if isinstance(value, TextObject):
            return value.value
        return value

    @staticmethod
    def _numeric(value) -> int | float | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return value
        return None

    @staticmethod
    def _as_i64(value: int) -> int:
        """Fold an integer into the signed 64-bit range (bitwise wraps)."""
        value &= 0xFFFFFFFFFFFFFFFF
        return value - 0x10000000000000000 if value >= 0x8000000000000000 else value

    def _bitwise(self, op: str, left: int, right: int) -> int:
        if op == "band":
            return self._as_i64(left & right)
        if op == "bor":
            return self._as_i64(left | right)
        if op == "bxor":
            return self._as_i64(left ^ right)
        if right < 0 or right > 63:
            self._fail(
                MTX_ARGUMENT_ERROR,
                f"Shift count {right} is outside 0..63.",
                suggestion="Shift by at most 63 bits.",
            )
        if op == "shl":
            return self._as_i64(left << right)
        return self._as_i64(left >> right)

    def _checked_int(self, value: int) -> int:
        if value < NUM_MIN or value > NUM_MAX:
            self._fail(
                MTX_NUMBER_OVERFLOW,
                f"Number overflow: {value} is outside the signed 64-bit range.",
                suggestion="Use Decimal for very large values.",
            )
        return value

    def _require_bool(self, value, action: str) -> bool:
        if not isinstance(value, bool):
            self._fail(
                MTX_RUNTIME_TYPE_ERROR,
                f"{action} expects a Boolean, but got {stdlib_registry.type_name_of(self._native(value))}.",
            )
        return value

    def _require_int(self, value, action: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            self._fail(
                MTX_RUNTIME_TYPE_ERROR,
                f"{action} expects a Number, but got {stdlib_registry.type_name_of(self._native(value))}.",
            )
        return value

    # -- arithmetic ----------------------------------------------------
    def _add(self, left, right):
        if isinstance(left, TextObject) or isinstance(right, TextObject):
            if isinstance(left, TextObject) and isinstance(right, TextObject):
                # Concatenation is O(1) (a rope node), not a full copy, so
                # repeated appends stay linear.  Both operands were popped
                # off the operand stack already; re-root them while the
                # allocation runs, because it may trigger a collection and
                # the new node that links them is not reachable yet.
                stack = self.stack
                stack.append(left)
                stack.append(right)
                try:
                    return self.heap.concat_text(left, right)
                finally:
                    del stack[-2:]
            self._fail(
                MTX_RUNTIME_TYPE_ERROR,
                "Text concatenation requires two Text values.",
            )
        lnumeric = self._numeric(left)
        rnumeric = self._numeric(right)
        if lnumeric is None or rnumeric is None:
            self._fail(
                MTX_RUNTIME_TYPE_ERROR,
                f"'add' cannot combine {stdlib_registry.type_name_of(self._native(left))} "
                f"and {stdlib_registry.type_name_of(self._native(right))}.",
            )
        if isinstance(lnumeric, int) and isinstance(rnumeric, int):
            return self._checked_int(lnumeric + rnumeric)
        return float(lnumeric) + float(rnumeric)

    def _numeric_binary(self, op: str, left, right):
        lnumeric = self._numeric(left)
        rnumeric = self._numeric(right)
        if lnumeric is None or rnumeric is None:
            self._fail(
                MTX_RUNTIME_TYPE_ERROR,
                f"'{op}' requires numeric operands, but got "
                f"{stdlib_registry.type_name_of(self._native(left))} and "
                f"{stdlib_registry.type_name_of(self._native(right))}.",
            )
        both_int = isinstance(lnumeric, int) and isinstance(rnumeric, int)
        if op == "sub":
            return self._checked_int(lnumeric - rnumeric) if both_int else float(lnumeric) - float(rnumeric)
        if op == "mul":
            return self._checked_int(lnumeric * rnumeric) if both_int else float(lnumeric) * float(rnumeric)
        if op == "div":
            if rnumeric == 0:
                self._fail(
                    MTX_DIVISION_BY_ZERO,
                    "Division by zero.",
                    suggestion="Guard the divisor with a 'when' check.",
                )
            return float(lnumeric) / float(rnumeric)
        if op == "mod":
            if rnumeric == 0:
                self._fail(
                    MTX_DIVISION_BY_ZERO,
                    "Modulo by zero.",
                    suggestion="Guard the divisor with a 'when' check.",
                )
            if both_int:
                return self._checked_int(lnumeric % rnumeric)
            return math.fmod(float(lnumeric), float(rnumeric))
        if op in ("band", "bor", "bxor", "shl", "shr"):
            if not both_int:
                self._fail(
                    MTX_RUNTIME_TYPE_ERROR,
                    f"'{op}' requires Number operands.",
                )
            return self._bitwise(op, int(lnumeric), int(rnumeric))
        self._fail(  # pragma: no cover - internal invariant
            MTX_RUNTIME_TYPE_ERROR, f"Unknown arithmetic operation '{op}'."
        )

    def _negate(self, value):
        numeric = self._numeric(value)
        if numeric is None:
            self._fail(
                MTX_RUNTIME_TYPE_ERROR,
                f"'neg' requires a numeric value, but got {stdlib_registry.type_name_of(self._native(value))}.",
            )
        if isinstance(numeric, int):
            return self._checked_int(-numeric)
        return -numeric

    def _equals(self, left, right) -> bool:
        if isinstance(left, TextObject) or isinstance(right, TextObject):
            if isinstance(left, TextObject) and isinstance(right, TextObject):
                return left.value == right.value
            return False
        if isinstance(left, bool) or isinstance(right, bool):
            return isinstance(left, bool) and isinstance(right, bool) and left == right
        left_num = self._numeric(left)
        right_num = self._numeric(right)
        if left_num is not None and right_num is not None:
            return left_num == right_num
        return left == right

    def _compare(self, left, right) -> int:
        if isinstance(left, TextObject) and isinstance(right, TextObject):
            if left.value == right.value:
                return 0
            return -1 if left.value < right.value else 1
        left_num = self._numeric(left)
        right_num = self._numeric(right)
        if left_num is not None and right_num is not None:
            if left_num == right_num:
                return 0
            return -1 if left_num < right_num else 1
        self._fail(
            MTX_RUNTIME_TYPE_ERROR,
            f"Cannot compare {stdlib_registry.type_name_of(self._native(left))} with "
            f"{stdlib_registry.type_name_of(self._native(right))}.",
        )

    def _render(self, value, type_code: int) -> str:
        if type_code == 6:  # Any: render whatever the value actually is
            return self.format_value(value)
        if type_code in (7, 8):
            if type_code == 7 and not isinstance(value, ListObject):
                self._fail(
                    MTX_RUNTIME_TYPE_ERROR,
                    "DISPLAY expected a list but found "
                    f"{stdlib_registry.type_name_of(self._native(value))}.",
                )
            if type_code == 8 and not isinstance(value, StructObject):
                self._fail(
                    MTX_RUNTIME_TYPE_ERROR,
                    "DISPLAY expected a structure but found "
                    f"{stdlib_registry.type_name_of(self._native(value))}.",
                )
            return self.format_value(value)

        names = {1: "Number", 2: "Decimal", 3: "Text", 4: "Boolean"}
        expected = names.get(type_code, "?")
        if isinstance(value, TextObject):
            if type_code != 3:
                self._fail(
                    MTX_RUNTIME_TYPE_ERROR,
                    f"DISPLAY expected {expected} but found Text.",
                )
            return value.value
        actual = stdlib_registry.type_name_of(value)
        if type_code != 3 and actual != expected:
            self._fail(
                MTX_RUNTIME_TYPE_ERROR,
                f"DISPLAY expected {expected} but found {actual}.",
            )
        return stdlib_registry.format_value(value)

    # -- execution -----------------------------------------------------
    def _execute(self) -> None:
        if not self.frames:
            entry = self.decoded[self.program.entry]
            self.frames.append(
                Frame(
                    function_index=self.program.entry,
                    locals=[None] * entry.info.max_locals,
                    stack_base=0,
                    return_pc=None,
                )
            )
        decoded = self.decoded[self.frames[-1].function_index]
        pc = decoded.start
        stack = self.stack
        frames = self.frames
        while True:
            self.steps += 1
            if self.max_steps is not None and self.steps > self.max_steps:
                self.pc = pc
                self._fail(
                    MTX_EXECUTION_LIMIT,
                    f"Execution exceeded the {self.max_steps} instruction limit.",
                    suggestion="Check for an infinite loop.",
                )
            self.pc = pc
            try:
                op, operands, next_pc = decoded.steps[pc]
            except KeyError:  # pragma: no cover - verifier prevents this
                if pc > decoded.end:
                    raise MutyxRuntimeError(
                        MTX_RUNTIME_TYPE_ERROR,
                        "Control flow fell off the end of a function.",
                    ) from None
                self._fail(
                    MTX_RUNTIME_TYPE_ERROR,
                    f"Program counter {pc} is not an instruction boundary.",
                )
                return
            frame = frames[-1]
            locals_ = frame.locals

            if op is Op.CONST:
                stack.append(self.constants[operands[0]])

            elif op is Op.LOAD:
                stack.append(locals_[operands[0]])

            elif op is Op.STORE:
                locals_[operands[0]] = stack.pop()

            elif op is Op.POP:
                stack.pop()

            elif op is Op.DUP:
                stack.append(stack[-1])

            elif op is Op.NOP:
                pass

            elif op is Op.ADD:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._add(left, right))

            elif op is Op.SUB:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("sub", left, right))

            elif op is Op.MUL:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("mul", left, right))

            elif op is Op.DIV:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("div", left, right))

            elif op is Op.MOD:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("mod", left, right))

            elif op is Op.BAND:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("band", left, right))

            elif op is Op.BOR:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("bor", left, right))

            elif op is Op.BXOR:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("bxor", left, right))

            elif op is Op.SHL:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("shl", left, right))

            elif op is Op.SHR:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._numeric_binary("shr", left, right))

            elif op is Op.BNOT:
                value = stack.pop()
                if isinstance(value, bool) or not isinstance(value, int):
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR, "'~' requires a Number."
                    )
                stack.append(self._as_i64(~value))

            elif op is Op.NEG:
                stack.append(self._negate(stack.pop()))

            elif op is Op.NOT:
                stack.append(
                    not self._require_bool(stack.pop(), "'not'")
                )

            elif op is Op.EQ:
                right = stack.pop()
                left = stack.pop()
                stack.append(self._equals(left, right))

            elif op is Op.NE:
                right = stack.pop()
                left = stack.pop()
                stack.append(not self._equals(left, right))

            elif op in (Op.LT, Op.LE, Op.GT, Op.GE):
                right = stack.pop()
                left = stack.pop()
                comparison = self._compare(left, right)
                result = {
                    Op.LT: comparison < 0,
                    Op.LE: comparison <= 0,
                    Op.GT: comparison > 0,
                    Op.GE: comparison >= 0,
                }[op]
                stack.append(result)

            elif op is Op.JUMP:
                pc = operands[0]
                continue

            elif op is Op.JUMP_IF_FALSE:
                condition = self._require_bool(stack.pop(), "'when'")
                pc = operands[0] if not condition else next_pc
                continue

            elif op is Op.JUMP_IF_TRUE:
                condition = self._require_bool(stack.pop(), "'when'")
                pc = operands[0] if condition else next_pc
                continue

            elif op is Op.CALL:
                callee_index, argc = operands
                callee = self.decoded[callee_index]
                arguments = stack[len(stack) - argc :] if argc else []
                if argc:
                    del stack[len(stack) - argc :]
                if len(frames) >= self.max_call_depth:
                    self._fail(
                        MTX_STACK_OVERFLOW,
                        f"Call stack limit of {self.max_call_depth} frames exceeded.",
                        suggestion="Reduce recursion depth or use a loop.",
                    )
                new_frame = Frame(
                    function_index=callee_index,
                    locals=list(arguments)
                    + [None] * (callee.info.max_locals - argc),
                    stack_base=len(stack),
                    return_pc=next_pc,
                )
                frames.append(new_frame)
                decoded = callee
                pc = callee.start
                continue

            elif op is Op.CALL_BUILTIN:
                builtin_index, argc = operands
                signature = self.builtins[builtin_index]
                arguments = stack[len(stack) - argc :] if argc else []
                # The arguments stay on the operand stack until the call
                # returns.  A builtin may allocate (boxing a Text it stores in
                # a list), and that allocation can trigger a collection, so
                # the list being mutated has to stay reachable.
                try:
                    if (
                        argc == 1
                        and signature.qualified_name == "text.length"
                        and isinstance(arguments[0], TextObject)
                    ):
                        # Text.length is O(1) on the rope; passing the native
                        # str would flatten it just to count its characters.
                        result = arguments[0].length
                    else:
                        result = signature.impl(
                            self, [self._native(argument) for argument in arguments]
                        )
                except stdlib_registry.StdlibError as exc:
                    self._fail(exc.code, exc.message)
                    return
                except (OSError, ValueError) as exc:  # pragma: no cover - defensive
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        f"'{signature.qualified_name}' failed: {exc}",
                    )
                    return
                if self.exit_requested:
                    raise _ExitRequested(self.exit_code)
                if argc:
                    del stack[len(stack) - argc :]
                if signature.returns != "Void":
                    if result is None:
                        self._fail(
                            MTX_RUNTIME_TYPE_ERROR,
                            f"'{signature.qualified_name}' did not return a value.",
                        )
                    stack.append(self._box(result))

            elif op is Op.RET:
                finished = frames.pop()
                returns_value = decoded.info.return_type != "Void"
                value = stack.pop() if returns_value else None
                del stack[finished.stack_base :]
                if not frames:
                    self.return_value = value
                    return
                if returns_value:
                    stack.append(value)
                decoded = self.decoded[frames[-1].function_index]
                pc = finished.return_pc
                continue

            elif op is Op.HALT:
                return

            elif op is Op.DISPLAY:
                value = stack.pop()
                self.write(self._render(value, operands[0]) + "\n")

            elif op is Op.CONVERT:
                value = stack.pop()
                if isinstance(value, float):
                    stack.append(value)
                elif isinstance(value, int) and not isinstance(value, bool):
                    stack.append(float(value))
                else:
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        f"Cannot convert {stdlib_registry.type_name_of(self._native(value))} to Decimal.",
                    )

            elif op is Op.NEW_LIST:
                count = operands[0]
                self.heap.maybe_collect()
                if count:
                    items = stack[len(stack) - count :]
                    del stack[len(stack) - count :]
                else:
                    items = []
                stack.append(self.heap.alloc_list(items))

            elif op is Op.NEW_STRUCT:
                layout = self.structs[operands[0]]
                count = len(layout["fields"])
                self.heap.maybe_collect()
                if count:
                    fields = stack[len(stack) - count :]
                    del stack[len(stack) - count :]
                else:
                    fields = []
                stack.append(
                    self.heap.alloc_struct(layout["name"], fields)
                )

            elif op is Op.GETFIELD:
                index = operands[0]
                target = stack.pop()
                if not isinstance(target, StructObject):
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        "Field access expects a structure, but got "
                        f"{stdlib_registry.type_name_of(self._native(target))}.",
                    )
                if index >= len(target.fields):
                    self._fail(
                        MTX_UNKNOWN_FIELD,
                        f"Structure '{target.type_name}' has no field at index {index}.",
                    )
                stack.append(target.fields[index])

            elif op is Op.SETFIELD:
                index = operands[0]
                value = stack.pop()
                target = stack.pop()
                if not isinstance(target, StructObject):
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        "Field assignment expects a structure, but got "
                        f"{stdlib_registry.type_name_of(self._native(target))}.",
                    )
                if index >= len(target.fields):
                    self._fail(
                        MTX_UNKNOWN_FIELD,
                        f"Structure '{target.type_name}' has no field at index {index}.",
                    )
                target.fields[index] = value

            elif op is Op.INDEX_GET:
                index = stack.pop()
                target = stack.pop()
                if not isinstance(target, ListObject):
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        "Indexing expects a list, but got "
                        f"{stdlib_registry.type_name_of(self._native(target))}.",
                    )
                if isinstance(index, bool) or not isinstance(index, int):
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        "List index must be a Number.",
                    )
                if index < 0 or index >= len(target.items):
                    self._fail(
                        MTX_LIST_INDEX,
                        f"List index {index} is out of range for a list of "
                        f"length {len(target.items)}.",
                        suggestion=(
                            "Check the index with 'when index >= 0 and index < "
                            "collections.length(values)'."
                        ),
                    )
                stack.append(target.items[index])

            elif op is Op.INDEX_SET:
                value = stack.pop()
                index = stack.pop()
                target = stack.pop()
                if not isinstance(target, ListObject):
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        "Index assignment expects a list, but got "
                        f"{stdlib_registry.type_name_of(self._native(target))}.",
                    )
                if isinstance(index, bool) or not isinstance(index, int):
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        "List index must be a Number.",
                    )
                if index < 0 or index >= len(target.items):
                    self._fail(
                        MTX_LIST_INDEX,
                        f"List index {index} is out of range for a list of "
                        f"length {len(target.items)}.",
                        suggestion=(
                            "Check the index with 'when index >= 0 and index < "
                            "collections.length(values)'."
                        ),
                    )
                target.items[index] = value

            elif op is Op.LEN:
                target = stack.pop()
                if not isinstance(target, ListObject):
                    self._fail(
                        MTX_RUNTIME_TYPE_ERROR,
                        "List length expects a list, but got "
                        f"{stdlib_registry.type_name_of(self._native(target))}.",
                    )
                stack.append(len(target.items))

            else:  # pragma: no cover - verifier prevents unknown opcodes
                self._fail(
                    MTX_RUNTIME_TYPE_ERROR, f"Unsupported opcode {op.name}."
                )

            pc = next_pc

def run_program(
    program: BytecodeProgram,
    output: Callable[[str], None] | None = None,
    **options,
) -> ExecutionResult:
    return VirtualMachine(program, output=output, **options).run()
