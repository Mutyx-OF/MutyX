"""LLVM back end: annotated MutyX AST -> portable LLVM IR.

This is the *native* back end introduced after MutyX Systems was paused.  It
reuses the whole managed front end (lexer, parser, semantic analyser and type
checker) and replaces the bytecode generator, so a program that type-checks for
the VM lowers here with the same language rules.

Generated IR is platform portable: it calls a small freestanding runtime
(``runtime_c.py``) that only uses raw OS primitives, so the same IR can be
compiled for Windows, Linux and FreeBSD.

Implemented surface: ``Number``, ``Decimal``, ``Text``, ``Boolean``, ``Void``,
tasks with parameters/returns/recursion, ``when``/``elsewhen``/``else``,
counted and infinite ``loop`` with ``break``/``continue``, arithmetic with
64-bit overflow checks, Text concatenation/comparison/slicing, lists,
structures, standard input, and the subset of stdlib builtins listed in
``SUPPORTED_BUILTINS``. Unsupported constructs and builtins are rejected with
``MTX5002`` instead of silently doing something different from managed mode.
"""

from __future__ import annotations

from .. import ast_nodes as ast
from ..diagnostics import MTX_NATIVE_UNSUPPORTED
from ..semantic import AnalysisResult
from ..typesystem import (
    BOOLEAN,
    DECIMAL,
    ERROR,
    NUMBER,
    TEXT,
    VOID,
    Type,
    is_numeric,
    list_type,
)
from .builder import IRError, Module

IR_NUMBER = "i64"
IR_DECIMAL = "double"
IR_BOOLEAN = "i1"
IR_TEXT = "ptr"
IR_VOID = "void"

_IR_TYPES = {
    "number": IR_NUMBER,
    "decimal": IR_DECIMAL,
    "boolean": IR_BOOLEAN,
    "text": IR_TEXT,
    "void": IR_VOID,
    "list": IR_TEXT,  # a list is a pointer to the runtime list object
    "struct": IR_TEXT,  # a structure is a pointer to its field block
}

#: Element kind tags stored in a native list header (see ``runtime_c.py``).
_LIST_KINDS = {"number": 0, "decimal": 1, "text": 2, "boolean": 3, "struct": 4}

#: Runtime entry points the generated IR calls.
RUNTIME_SIGNATURES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("void", "mutyx_print_i64", (IR_NUMBER,)),
    ("void", "mutyx_print_f64", (IR_DECIMAL,)),
    ("void", "mutyx_print_bool", ("i32",)),
    ("void", "mutyx_print_text", (IR_TEXT,)),
    ("void", "mutyx_write_text", (IR_TEXT,)),
    ("void", "mutyx_write_error", (IR_TEXT,)),
    ("void", "mutyx_write_text_file", (IR_TEXT, IR_TEXT)),
    ("void", "mutyx_write_bytes", (IR_TEXT, IR_TEXT)),
    (IR_TEXT, "mutyx_text_concat", (IR_TEXT, IR_TEXT)),
    ("i64", "mutyx_text_cmp", (IR_TEXT, IR_TEXT)),
    ("i64", "mutyx_text_len", (IR_TEXT,)),
    (IR_TEXT, "mutyx_read_line", ()),
    (IR_TEXT, "mutyx_text_trim", (IR_TEXT,)),
    (IR_TEXT, "mutyx_text_slice", (IR_TEXT, IR_NUMBER, IR_NUMBER)),
    (IR_TEXT, "mutyx_text_char_at", (IR_TEXT, IR_NUMBER)),
    ("i32", "mutyx_text_starts_with", (IR_TEXT, IR_TEXT)),
    ("i32", "mutyx_text_ends_with", (IR_TEXT, IR_TEXT)),
    ("i32", "mutyx_text_contains", (IR_TEXT, IR_TEXT)),
    ("i64", "mutyx_text_index_of", (IR_TEXT, IR_TEXT)),
    (IR_TEXT, "mutyx_list_new", (IR_NUMBER, IR_NUMBER)),
    (IR_TEXT, "mutyx_list_data", (IR_TEXT,)),
    (IR_TEXT, "mutyx_list_clone", (IR_TEXT,)),
    (IR_TEXT, "mutyx_list_clone_with", (IR_TEXT, IR_TEXT)),
    ("ptr", "mutyx_alloc", (IR_NUMBER,)),
    (IR_TEXT, "mutyx_args", ()),
    ("i64", "mutyx_system_run", (IR_TEXT,)),
    ("i64", "mutyx_system_run_until", (IR_TEXT, IR_TEXT, IR_NUMBER)),
    ("i64", "mutyx_cpu_count", ()),
    ("i64", "mutyx_thread_spawn", (IR_TEXT, IR_TEXT, IR_TEXT)),
    (IR_VOID, "mutyx_thread_argument_type_fail", (IR_TEXT, IR_NUMBER, IR_TEXT, IR_TEXT)),
    ("void", "mutyx_thread_validate_arguments", (IR_TEXT, IR_NUMBER, IR_TEXT)),
    ("ptr", "mutyx_thread_data", (IR_TEXT,)),
    ("void", "mutyx_thread_set_result", (IR_TEXT, IR_NUMBER, IR_NUMBER, IR_TEXT)),
    ("i64", "mutyx_thread_done", (IR_NUMBER,)),
    ("void", "mutyx_thread_wait", (IR_NUMBER,)),
    (IR_NUMBER, "mutyx_thread_join_result", (IR_NUMBER, IR_NUMBER)),
    (IR_NUMBER, "mutyx_thread_join_decimal", (IR_NUMBER,)),
    (IR_TEXT, "mutyx_process_stdout", ()),
    (IR_TEXT, "mutyx_process_stderr", ()),
    ("i32", "mutyx_process_started", ()),
    ("void", "mutyx_exit", (IR_NUMBER,)),
    ("i64", "mutyx_list_len", (IR_TEXT,)),
    ("void", "mutyx_list_clear", (IR_TEXT,)),
    ("i32", "mutyx_list_is_empty", (IR_TEXT,)),
    ("i32", "mutyx_list_contains", (IR_TEXT, IR_NUMBER, IR_NUMBER)),
    ("i64", "mutyx_list_index_of", (IR_TEXT, IR_NUMBER, IR_NUMBER)),
    ("i64", "mutyx_list_get", (IR_TEXT, IR_NUMBER)),
    ("void", "mutyx_list_set", (IR_TEXT, IR_NUMBER, IR_NUMBER)),
    ("void", "mutyx_list_push", (IR_TEXT, IR_NUMBER)),
    ("void", "mutyx_list_sort_text", (IR_TEXT,)),
    ("void", "mutyx_list_sort_numbers", (IR_TEXT,)),
    ("i64", "mutyx_list_remove_at", (IR_TEXT, IR_NUMBER)),
    ("void", "mutyx_list_insert", (IR_TEXT, IR_NUMBER, IR_NUMBER)),
    ("void", "mutyx_list_reverse", (IR_TEXT,)),
    ("void", "mutyx_print_list", (IR_TEXT,)),
    (IR_TEXT, "mutyx_list_to_text", (IR_TEXT,)),
    (IR_TEXT, "mutyx_text_quote", (IR_TEXT,)),
    (IR_TEXT, "mutyx_list_struct_to_text", (IR_TEXT, IR_TEXT)),
    (IR_TEXT, "mutyx_struct_new", (IR_NUMBER,)),
    ("i64", "mutyx_text_code_at", (IR_TEXT, IR_NUMBER)),
    (IR_TEXT, "mutyx_text_from_code", (IR_NUMBER,)),
    (IR_TEXT, "mutyx_text_from_codes", (IR_TEXT,)),
    (IR_TEXT, "mutyx_text_from_codes_utf8", (IR_TEXT,)),
    (IR_TEXT, "mutyx_text_repeat", (IR_TEXT, IR_NUMBER)),
    (IR_TEXT, "mutyx_text_lower", (IR_TEXT,)),
    (IR_TEXT, "mutyx_text_upper", (IR_TEXT,)),
    (IR_TEXT, "mutyx_text_replace", (IR_TEXT, IR_TEXT, IR_TEXT)),
    (IR_TEXT, "mutyx_read_bytes", (IR_TEXT,)),
    (IR_TEXT, "mutyx_read_text", (IR_TEXT,)),
    (IR_TEXT, "mutyx_basename", (IR_TEXT,)),
    (IR_TEXT, "mutyx_path_join", (IR_TEXT, IR_TEXT)),
    ("i32", "mutyx_file_exists", (IR_TEXT,)),
    ("i32", "mutyx_is_directory", (IR_TEXT,)),
    ("i64", "mutyx_file_size", (IR_TEXT,)),
    ("void", "mutyx_remove_file", (IR_TEXT,)),
    ("void", "mutyx_blit", (IR_TEXT, IR_NUMBER, IR_NUMBER)),
    (
        "void",
        "mutyx_blit_cells",
        (IR_TEXT, IR_TEXT, IR_NUMBER, IR_NUMBER),
    ),
    ("i64", "mutyx_net_listen", (IR_NUMBER, IR_NUMBER)),
    ("i64", "mutyx_net_port", (IR_NUMBER,)),
    ("i64", "mutyx_net_accept", (IR_NUMBER,)),
    ("i64", "mutyx_net_connect", (IR_TEXT, IR_NUMBER)),
    ("i64", "mutyx_net_send", (IR_NUMBER, IR_TEXT)),
    (IR_TEXT, "mutyx_net_recv", (IR_NUMBER, IR_NUMBER)),
    (IR_TEXT, "mutyx_net_address", (IR_NUMBER,)),
    ("void", "mutyx_net_close", (IR_NUMBER,)),
    (IR_TEXT, "mutyx_i64_to_text", (IR_NUMBER,)),
    (IR_TEXT, "mutyx_f64_to_text", (IR_DECIMAL,)),
    (IR_TEXT, "mutyx_bool_to_text", ("i32",)),
    ("i64", "mutyx_parse_i64", (IR_TEXT,)),
    (IR_DECIMAL, "mutyx_parse_f64", (IR_TEXT,)),
    (IR_DECIMAL, "mutyx_fmod", (IR_DECIMAL, IR_DECIMAL)),
    ("void", "mutyx_panic_overflow", ()),
    ("void", "mutyx_panic_divzero", ()),
    ("void", "mutyx_panic_shift", ()),
    ("void", "mutyx_assert_failed", (IR_TEXT,)),
    ("i64", "mutyx_millis", ()),
    ("i64", "mutyx_now", ()),
    (IR_TEXT, "mutyx_iso8601", (IR_NUMBER,)),
    ("void", "mutyx_sleep", (IR_NUMBER,)),
    (IR_TEXT, "mutyx_read_key", ()),
    (IR_TEXT, "mutyx_env", (IR_TEXT,)),
    (IR_TEXT, "mutyx_os", ()),
    (IR_TEXT, "mutyx_arch", ()),
    (IR_TEXT, "mutyx_runtime_version", ()),
    ("void", "mutyx_window_open", (IR_TEXT, IR_NUMBER, IR_NUMBER)),
    ("void", "mutyx_window_close", ()),
    ("void", "mutyx_window_frameless", (IR_NUMBER, IR_NUMBER)),
    ("void", "mutyx_window_opacity", (IR_NUMBER,)),
    ("void", "mutyx_window_drag", ()),
    ("void", "mutyx_window_fill", (IR_NUMBER,) * 5),
    ("void", "mutyx_window_round", (IR_NUMBER,) * 6),
    ("void", "mutyx_window_ring", (IR_NUMBER,) * 6),
    ("void", "mutyx_window_line", (IR_NUMBER,) * 5),
    (
        "void",
        "mutyx_window_text",
        (IR_TEXT, IR_NUMBER, IR_NUMBER, IR_NUMBER, IR_NUMBER, IR_NUMBER),
    ),
    ("i64", "mutyx_window_text_width", (IR_TEXT, IR_NUMBER, IR_NUMBER)),
    ("i64", "mutyx_window_text_height", (IR_NUMBER, IR_NUMBER)),
    ("void", "mutyx_window_present", ()),
    (IR_TEXT, "mutyx_window_event", ()),
    ("i64", "mutyx_window_mouse_x", ()),
    ("i64", "mutyx_window_mouse_y", ()),
    ("i64", "mutyx_window_closed", ()),
    ("i64", "mutyx_window_visible", ()),
    ("void", "mutyx_graphics3d_open", ()),
    ("void", "mutyx_graphics3d_begin_model", ()),
    ("void", "mutyx_graphics3d_end_model", ()),
    ("void", "mutyx_graphics3d_cube", (IR_NUMBER,) * 5),
    ("void", "mutyx_graphics3d_begin_frame", (IR_NUMBER,)),
    ("void", "mutyx_graphics3d_camera", (IR_NUMBER,) * 6),
    ("void", "mutyx_graphics3d_draw_model", ()),
    ("void", "mutyx_graphics3d_hud_box", (IR_NUMBER,) * 5),
    ("void", "mutyx_graphics3d_hud_text", (IR_TEXT, IR_NUMBER, IR_NUMBER, IR_NUMBER)),
    ("void", "mutyx_graphics3d_present", ()),
    ("i32", "mutyx_is_console", ()),
    ("i32", "mutyx_is_stdout_console", ()),
    ("i32", "mutyx_console_width", ()),
    ("i32", "mutyx_console_height", ()),
    ("i64", "mutyx_floor", (IR_DECIMAL,)),
    ("i64", "mutyx_ceil", (IR_DECIMAL,)),
    ("i64", "mutyx_round", (IR_DECIMAL,)),
    ("i64", "mutyx_float_bits", (IR_DECIMAL,)),
    (IR_DECIMAL, "mutyx_bits_float", (IR_NUMBER,)),
    ("void", "mutyx_random_seed", (IR_NUMBER,)),
    ("i64", "mutyx_random_int", (IR_NUMBER, IR_NUMBER)),
    (IR_DECIMAL, "mutyx_random_decimal", ()),
    ("i32", "mutyx_random_bool", ()),
    (IR_DECIMAL, "mutyx_pow", (IR_DECIMAL, IR_DECIMAL)),
    ("void", "mutyx_panic_sqrt", ()),
    (IR_TEXT, "mutyx_text_split", (IR_TEXT, IR_TEXT)),
    (IR_TEXT, "mutyx_list_join", (IR_TEXT, IR_TEXT)),
)

#: Builtins lowered natively, by qualified name.
SUPPORTED_BUILTINS = (
    "core.to_text",
    "core.write",
    "core.write_error",
    "core.read_line",
    "core.to_number",
    "core.to_decimal",
    "core.assert",
    "core.gc",
    "text.length",
    "text.trim",
    "text.slice",
    "text.char_at",
    "text.starts_with",
    "text.ends_with",
    "text.contains",
    "text.index_of",
    "text.split",
    "text.repeat",
    "text.lower",
    "text.upper",
    "text.replace",
    "collections.length",
    "collections.clear",
    "collections.contains",
    "collections.index_of",
    "collections.is_empty",
    "collections.push",
    "collections.sort_numbers",
    "collections.sort_text",
    "collections.remove_at",
    "collections.insert",
    "collections.reverse",
    "collections.join",
    "text.code_at",
    "text.from_code",
    "text.from_codes",
    "core._text_from_codes",
    "filesystem.exists",
    "filesystem.is_directory",
    "filesystem.file_size",
    "filesystem.remove_file",
    "filesystem.basename",
    "filesystem.join",
    "filesystem.read_text",
    "filesystem.write_text",
    "filesystem.write_bytes",
    "filesystem.read_bytes",
    "system.blit",
    "system.blit_cells",
    "networking.listen",
    "networking.listen_public",
    "networking.port",
    "networking.accept",
    "networking.connect",
    "networking.send",
    "networking.recv",
    "networking.address",
    "networking.close",
    "math.abs",
    "math.min",
    "math.max",
    "math.pi",
    "math.floor",
    "math.ceil",
    "math.round",
    "math.float_bits",
    "math.bits_float",
    "math.sqrt",
    "math.pow",
    "random.seed",
    "random.int",
    "random.decimal",
    "random.bool",
    "time.millis",
    "time.now",
    "time.iso8601",
    "time.sleep",
    "system.read_key",
    "system.is_console",
    "system.stdout_is_console",
    "system.console_width",
    "system.console_height",
    "system.env",
    "system.os",
    "system.arch",
    "system.runtime",
    "system.args",
    "system.run",
    "system.run_until",
    "threads.cpu_count",
    "threads.spawn",
    "threads.join_number",
    "threads.join_decimal",
    "threads.join_boolean",
    "threads.join_text",
    "threads.wait",
    "threads.done",
    "system.process_stdout",
    "system.process_stderr",
    "system.process_started",
    "system.exit",
    "window.open",
    "window.close",
    "window.frameless",
    "window.opacity",
    "window.drag",
    "window.fill",
    "window.round",
    "window.ring",
    "window.line",
    "window.text",
    "window.text_width",
    "window.text_height",
    "window.present",
    "window.event",
    "window.mouse_x",
    "window.mouse_y",
    "window.closed",
    "window.visible",
    "graphics3d.open",
    "graphics3d.begin_model",
    "graphics3d.end_model",
    "graphics3d.cube",
    "graphics3d.begin_frame",
    "graphics3d.camera",
    "graphics3d.draw_model",
    "graphics3d.hud_box",
    "graphics3d.hud_text",
    "graphics3d.present",
)


class UnsupportedFeature(Exception):
    """A construct the LLVM back end does not implement yet."""

    def __init__(
        self,
        code: str,
        message: str,
        line: int = 1,
        column: int = 1,
        suggestion: str | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.line = line
        self.column = column
        self.suggestion = suggestion
        super().__init__(f"{code}: {message}")


def _f64_literal(value: float) -> str:
    if value != value:
        return "0x7FF8000000000000"
    if value == float("inf"):
        return "0x7FF0000000000000"
    if value == float("-inf"):
        return "0xFFF0000000000000"
    text = repr(float(value))
    if "e" in text:
        mantissa, _, exponent = text.partition("e")
        if "." not in mantissa:
            mantissa += ".0"
        return f"{mantissa}e{exponent}"
    if "." not in text:
        text += ".0"
    return text


class LLVMLowerer:
    def __init__(
        self,
        analysis: AnalysisResult,
        module: Module,
        file: str = "<source>",
    ) -> None:
        self.analysis = analysis
        self.module = module
        self.file = file
        self.fn = None
        self.max_locals = 1
        self.current_return: Type = VOID
        self.loops: list[tuple[str, str]] = []
        self.fail_blocks: dict[str, object] = {}
        # The script/main function is inserted before its body is lowered, so
        # bootstrap's first selector helper receives function index 1.
        self.thread_clone_structs: set[str] = set()
        self.struct_formatters: set[str] = set()
        for return_type, name, parameters in RUNTIME_SIGNATURES:
            module.declare(return_type, name, list(parameters))

    # -- driver --------------------------------------------------------
    def lower(self) -> Module:
        self.module.comments.append(
            "; backend: MutyX LLVM back end (managed front end, native output)"
        )
        self._lower_script()
        for info in self.analysis.tasks:
            self._lower_task(info)
            self._lower_thread_adapter(info)
        return self.module

    def _lower_thread_adapter(self, info) -> None:
        adapter = self.module.function(
            f"mutyx_thread_entry_{info.function_index}",
            "void",
            [("ptr", "%record")],
        )
        # Keep the generated function shape aligned with bootstrap's shared
        # llvm_codegen_begin helper, which reserves the minimum local frame.
        adapter.emit("%locals = alloca [1 x i64], align 8")
        task_name = f"mutyx_task_{info.function_index}_{info.name}"
        result_type = self._ir_type(info.return_type)
        arguments = []
        if info.param_types:
            data = adapter.temp()
            adapter.emit(f"{data} = call ptr @mutyx_thread_data(ptr %record)")
            for index, ty in enumerate(info.param_types):
                address = adapter.temp()
                raw = adapter.temp()
                adapter.emit(f"{address} = getelementptr i64, ptr {data}, i64 {index}")
                adapter.emit(f"{raw} = load i64, ptr {address}, align 8")
                kind = getattr(ty, "kind", "")
                if kind == "decimal":
                    value = adapter.temp()
                    adapter.emit(f"{value} = bitcast i64 {raw} to double")
                elif kind == "boolean":
                    value = adapter.temp()
                    adapter.emit(f"{value} = trunc i64 {raw} to i1")
                elif kind in ("text", "list", "struct"):
                    value = adapter.temp()
                    adapter.emit(f"{value} = inttoptr i64 {raw} to ptr")
                else:
                    value = raw
                arguments.append(f"{self._ir_type(ty)} {value}")
        call_args = ", ".join(arguments)
        if info.return_type.kind == "void":
            adapter.emit(f"call void @{task_name}({call_args})")
            adapter.emit(
                f"call void @mutyx_thread_set_result(ptr %record, i64 0, i64 4, ptr {self.module.string_constant('Void')})"
            )
        else:
            result = adapter.temp()
            adapter.emit(f"{result} = call {result_type} @{task_name}({call_args})")
            if info.return_type.kind == "decimal":
                boxed = adapter.temp()
                adapter.emit(f"{boxed} = bitcast double {result} to i64")
                kind = 1
            elif info.return_type.kind == "boolean":
                boxed = adapter.temp()
                adapter.emit(f"{boxed} = zext i1 {result} to i64")
                kind = 3
            elif info.return_type.kind == "text":
                boxed = adapter.temp()
                adapter.emit(f"{boxed} = ptrtoint ptr {result} to i64")
                kind = 2
            elif info.return_type.kind in ("list", "struct"):
                boxed = adapter.temp()
                adapter.emit(f"{boxed} = ptrtoint ptr {result} to i64")
                kind = 5 if info.return_type.kind == "list" else 6
            else:
                boxed = result
                kind = 0
            adapter.emit(
                f"call void @mutyx_thread_set_result(ptr %record, i64 {boxed}, i64 {kind}, ptr {self.module.string_constant(info.return_type.name)})"
            )
        adapter.terminate("ret void")

    def _ensure_thread_clone_struct(self, name: str) -> str:
        structures = self.analysis.structures
        names = list(structures)
        index = names.index(name)
        helper_name = f"mutyx_thread_clone_struct_{index}"
        if name in self.thread_clone_structs:
            return helper_name
        self.thread_clone_structs.add(name)
        info = structures[name]
        helper = self.module.function(helper_name, IR_TEXT, [(IR_TEXT, "%source")])
        helper.emit("%locals = alloca [1 x i64], align 8")
        size = max(8, len(info.fields) * 8)
        clone = helper.temp()
        helper.emit(f"{clone} = call ptr @mutyx_alloc(i64 {size})")
        for field_index, (_, ty) in enumerate(info.fields):
            address = helper.temp()
            raw = helper.temp()
            helper.emit(f"{address} = getelementptr i64, ptr %source, i64 {field_index}")
            helper.emit(f"{raw} = load i64, ptr {address}, align 8")
            kind = getattr(ty, "kind", "")
            if kind == "struct":
                nested_name = self._ensure_thread_clone_struct(ty.name)
                pointer = helper.temp()
                copied = helper.temp()
                helper.emit(f"{pointer} = inttoptr i64 {raw} to ptr")
                helper.emit(f"{copied} = call ptr @{nested_name}(ptr {pointer})")
                raw = helper.temp()
                helper.emit(f"{raw} = ptrtoint ptr {copied} to i64")
            elif kind == "list":
                pointer = helper.temp()
                copied = helper.temp()
                helper.emit(f"{pointer} = inttoptr i64 {raw} to ptr")
                element_kind = getattr(getattr(ty, "element", None), "kind", "")
                if element_kind == "struct":
                    nested_name = self._ensure_thread_clone_struct(ty.element.name)
                    helper.emit(f"{copied} = call ptr @mutyx_list_clone_with(ptr {pointer}, ptr @{nested_name})")
                else:
                    helper.emit(f"{copied} = call ptr @mutyx_list_clone(ptr {pointer})")
                raw = helper.temp()
                helper.emit(f"{raw} = ptrtoint ptr {copied} to i64")
            target = helper.temp()
            helper.emit(f"{target} = getelementptr i64, ptr {clone}, i64 {field_index}")
            helper.emit(f"store i64 {raw}, ptr {target}, align 8")
        helper.terminate(f"ret ptr {clone}")
        return helper_name

    def _thread_clone_argument(self, value: str, ty: Type) -> str:
        kind = getattr(ty, "kind", "")
        if kind == "struct":
            helper = self._ensure_thread_clone_struct(ty.name)
            copied = self.fn.temp()
            self.fn.emit(f"{copied} = call ptr @{helper}(ptr {value})")
            return copied
        if kind == "list":
            element_kind = getattr(getattr(ty, "element", None), "kind", "")
            if element_kind == "struct":
                helper = self._ensure_thread_clone_struct(ty.element.name)
                return self._call_runtime(
                    IR_TEXT, "mutyx_list_clone_with",
                    f"{IR_TEXT} {value}", f"{IR_TEXT} @{helper}",
                )
            return self._call_runtime(IR_TEXT, "mutyx_list_clone", f"{IR_TEXT} {value}")
        return value

    def _lower_script(self) -> None:
        self._begin("mutyx_main", IR_VOID, [], self.analysis.script_max_locals)
        self.current_return = VOID
        for stmt in self.analysis.program.statements:
            if isinstance(stmt, (ast.TaskDecl, ast.StructureDecl, ast.IncludeStmt)):
                continue
            self._statement(stmt)
        if not self.fn.terminated:
            self.fn.terminate("ret void")

    def _lower_task(self, info) -> None:
        ir_return = self._ir_type(info.return_type)
        parameters = [
            (self._ir_type(ty), f"%p{index}")
            for index, ty in enumerate(info.param_types)
        ]
        name = f"mutyx_task_{info.function_index}_{info.name}"
        self._begin(name, ir_return, parameters, info.max_locals)
        self.current_return = info.return_type
        for index, param in enumerate(info.decl.params):
            self._store_slot(param.slot, f"%p{index}", info.param_types[index])
        if info.decl.body is not None:
            self._block(info.decl.body)
        if not self.fn.terminated:
            if info.return_type is VOID:
                self.fn.terminate("ret void")
            else:  # pragma: no cover - the analyser reports MTX2008 first
                self.fn.terminate("unreachable")

    def _begin(
        self,
        name: str,
        return_type: str,
        parameters: list[tuple[str, str]],
        max_locals: int,
    ) -> None:
        self.fn = self.module.function(name, return_type, parameters)
        self.max_locals = max(1, int(max_locals))
        self.fn.emit(f"%locals = alloca [{self.max_locals} x i64], align 8")
        self.loops = []
        self.fail_blocks = {}

    # -- types and slots -----------------------------------------------
    def _ir_type(self, ty: Type) -> str:
        ir = _IR_TYPES.get(getattr(ty, "kind", ""))
        if ir is None:
            raise UnsupportedFeature(
                MTX_NATIVE_UNSUPPORTED,
                f"The LLVM back end cannot represent the type {ty} yet.",
                suggestion=(
                    "Lists and structures run in managed mode (`mutyx run`). "
                    "Native support for them is not implemented."
                ),
            )
        return ir

    def _slot_ptr(self, slot: int, node=None) -> str:
        if slot is None or slot < 0:  # pragma: no cover - analyser invariant
            raise IRError("slot was not allocated for a value")
        address = self.fn.temp()
        self.fn.emit(
            f"{address} = getelementptr inbounds [{self.max_locals} x i64], "
            f"ptr %locals, i64 0, i64 {slot}"
        )
        return address

    def _box_value(self, value: str, ty: Type | None) -> str:
        """Box a value into the ``i64`` form slots and list elements share."""
        kind = getattr(ty, "kind", "")
        if kind == "number":
            return value
        if kind in ("decimal", "boolean", "text", "list", "struct"):
            raw = self.fn.temp()
            if kind == "decimal":
                self.fn.emit(f"{raw} = bitcast double {value} to i64")
            elif kind == "boolean":
                self.fn.emit(f"{raw} = zext i1 {value} to i64")
            else:
                self.fn.emit(f"{raw} = ptrtoint ptr {value} to i64")
            return raw
        raise UnsupportedFeature(
            MTX_NATIVE_UNSUPPORTED,
            f"Storing a value of type {ty} is not implemented natively.",
        )

    def _unbox_value(self, raw: str, ty: Type | None) -> str:
        """The inverse of :meth:`_box_value`."""
        kind = getattr(ty, "kind", "")
        if kind == "number":
            return raw
        if kind in ("decimal", "boolean", "text", "list", "struct"):
            value = self.fn.temp()
            if kind == "decimal":
                self.fn.emit(f"{value} = bitcast i64 {raw} to double")
            elif kind == "boolean":
                self.fn.emit(f"{value} = trunc i64 {raw} to i1")
            else:
                self.fn.emit(f"{value} = inttoptr i64 {raw} to ptr")
            return value
        raise UnsupportedFeature(
            MTX_NATIVE_UNSUPPORTED,
            f"Loading a value of type {ty} is not implemented natively.",
        )

    def _store_slot(self, slot: int, value: str, ty: Type | None) -> None:
        address = self._slot_ptr(slot)
        self.fn.emit(f"store i64 {self._box_value(value, ty)}, ptr {address}")

    def _load_slot(self, slot: int, ty: Type) -> tuple[str, Type]:
        address = self._slot_ptr(slot)
        raw = self.fn.temp()
        self.fn.emit(f"{raw} = load i64, ptr {address}")
        return self._unbox_value(raw, ty), ty

    # -- coercion ------------------------------------------------------
    def _coerce(self, value: str, source: Type, target: Type | None) -> str:
        if target is None or source == target:
            return value
        if getattr(source, "is_error", False) or getattr(target, "is_error", False):
            return value
        if target is DECIMAL and source is NUMBER:
            converted = self.fn.temp()
            self.fn.emit(f"{converted} = sitofp i64 {value} to double")
            return converted
        raise UnsupportedFeature(
            MTX_NATIVE_UNSUPPORTED,
            f"Converting {source} to {target} is not implemented natively.",
        )

    def _eval(self, node: ast.Expression, target: Type | None = None) -> str:
        value, ty = self._expr(node)
        return self._coerce(value, ty, target)

    # -- statements ----------------------------------------------------
    def _block(self, block: ast.Block | None) -> None:
        if block is None:
            return
        for stmt in block.statements:
            self._statement(stmt)

    def _statement(self, stmt: ast.Statement) -> None:
        self.fn.ensure_block()
        self.fn.comment(f"line {getattr(stmt, 'line', 1)}")

        if isinstance(stmt, ast.EntityDecl):
            target = getattr(stmt, "ty", None)
            value = self._eval(stmt.value, target)
            self._store_slot(stmt.slot, value, target or getattr(stmt.value, "ty", None))
            return

        if isinstance(stmt, ast.Assignment):
            target = getattr(stmt, "ty", None)
            if stmt.op == "=":
                value = self._eval(stmt.value, target)
            else:
                current, current_type = self._load_slot(stmt.slot, target)
                right = self._eval(stmt.value, target)
                value, _ = self._binary(
                    stmt.op[0],
                    current,
                    current_type,
                    right,
                    target,
                    target,
                    stmt,
                )
            self._store_slot(stmt.slot, value, target)
            return

        if isinstance(stmt, ast.DisplayStmt):
            value, ty = self._expr(stmt.value)
            self._print(value, ty, newline=True)
            return

        if isinstance(stmt, ast.WhenStmt):
            self._when(stmt)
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
            element = getattr(stmt, "ty", None)
            values, _ = self._load_slot(stmt.slot, list_type(element))
            index, _ = self._expr(stmt.index)
            value = self._eval(stmt.value, element)
            self._call_runtime(
                IR_VOID,
                "mutyx_list_set",
                f"{IR_TEXT} {values}",
                f"{IR_NUMBER} {index}",
                f"i64 {self._box_value(value, element)}",
            )
            return

        if isinstance(stmt, ast.BreakStmt):
            if not self.loops:  # pragma: no cover - analyser rejects first
                raise IRError("'break' outside a loop reached the LLVM back end")
            self.fn.terminate(f"br label %{self.loops[-1][0]}")
            return

        if isinstance(stmt, ast.ContinueStmt):
            if not self.loops:  # pragma: no cover - analyser rejects first
                raise IRError("'continue' outside a loop reached the LLVM back end")
            self.fn.terminate(f"br label %{self.loops[-1][1]}")
            return

        if isinstance(stmt, ast.ReturnStmt):
            if stmt.value is None:
                self.fn.terminate("ret void")
                return
            value = self._eval(stmt.value, self.current_return)
            ir = self._ir_type(self.current_return)
            self.fn.terminate(f"ret {ir} {value}")
            return

        if isinstance(stmt, ast.ExpressionStmt):
            self._expr(stmt.expression)
            return

        if isinstance(stmt, ast.TaskDecl):  # pragma: no cover - analyser rejects
            raise IRError("nested task declarations reached the LLVM back end")

        self._unsupported(
            stmt,
            f"The LLVM back end does not implement "
            f"{type(stmt).__name__} statements yet.",
        )

    def _unsupported(self, node, message: str):
        raise UnsupportedFeature(
            MTX_NATIVE_UNSUPPORTED,
            message,
            line=getattr(node, "line", 1),
            column=getattr(node, "column", 1),
            suggestion=(
                "Run the program in managed mode (`mutyx run`) for now; the "
                "LLVM back end covers Number, Decimal, Text, Boolean, tasks, "
                "control flow and display."
            ),
        )

    def _when(self, stmt: ast.WhenStmt) -> None:
        end = self.fn.new_block("when.end")
        pending: object | None = None
        for branch in stmt.branches:
            if branch.condition is None:
                self._block(branch.body)
                if not self.fn.terminated:
                    self.fn.terminate(f"br label %{end.label}")
                pending = None
                break
            condition, _ = self._expr(branch.condition)
            then_block = self.fn.new_block("when.then")
            next_block = self.fn.new_block("when.next")
            self.fn.terminate(
                f"br i1 {condition}, label %{then_block.label}, "
                f"label %{next_block.label}"
            )
            self.fn.start(then_block)
            self._block(branch.body)
            if not self.fn.terminated:
                self.fn.terminate(f"br label %{end.label}")
            self.fn.start(next_block)
            pending = next_block
        if pending is not None and not pending.terminated:
            # No 'else' branch: the fall-through edge goes straight to the end.
            pending.terminate(f"br label %{end.label}")
        self.fn.start(end)

    def _loop(self, stmt: ast.LoopStmt) -> None:
        if stmt.count is not None:
            counter_slot = getattr(stmt, "counter_slot", None)
            if counter_slot is None:  # pragma: no cover - analyser invariant
                raise IRError("loop counter slot was not allocated")
            count = self._eval(stmt.count, NUMBER)
            self._store_slot(counter_slot, count, NUMBER)
            condition = self.fn.new_block("loop.cond")
            body = self.fn.new_block("loop.body")
            step = self.fn.new_block("loop.step")
            end = self.fn.new_block("loop.end")
            self.fn.terminate(f"br label %{condition.label}")

            self.fn.start(condition)
            current, _ = self._load_slot(counter_slot, NUMBER)
            positive = self.fn.temp()
            self.fn.emit(f"{positive} = icmp sgt i64 {current}, 0")
            self.fn.terminate(
                f"br i1 {positive}, label %{body.label}, label %{end.label}"
            )

            self.fn.start(body)
            self.loops.append((end.label, step.label))
            try:
                self._block(stmt.body)
            finally:
                self.loops.pop()
            if not self.fn.terminated:
                self.fn.terminate(f"br label %{step.label}")

            self.fn.start(step)
            current, _ = self._load_slot(counter_slot, NUMBER)
            decremented = self._checked_int("ssub", current, "1")
            self._store_slot(counter_slot, decremented, NUMBER)
            self.fn.terminate(f"br label %{condition.label}")

            self.fn.start(end)
            return

        body = self.fn.new_block("loop.body")
        end = self.fn.new_block("loop.end")
        self.fn.terminate(f"br label %{body.label}")
        self.fn.start(body)
        self.loops.append((end.label, body.label))
        try:
            self._block(stmt.body)
        finally:
            self.loops.pop()
        if not self.fn.terminated:
            self.fn.terminate(f"br label %{body.label}")
        self.fn.start(end)

    def _each_loop(self, stmt: ast.EachLoopStmt) -> None:
        iterable_type = getattr(stmt.iterable, "ty", None)
        element = (
            iterable_type.element
            if getattr(iterable_type, "kind", "") == "list"
            else None
        )
        values = self._eval(stmt.iterable)
        self._store_slot(stmt.list_slot, values, iterable_type)
        self._store_slot(stmt.index_slot, "0", NUMBER)

        condition = self.fn.new_block("each.cond")
        body = self.fn.new_block("each.body")
        step = self.fn.new_block("each.step")
        end = self.fn.new_block("each.end")
        self.fn.terminate(f"br label %{condition.label}")

        self.fn.start(condition)
        cursor, _ = self._load_slot(stmt.index_slot, NUMBER)
        items, _ = self._load_slot(stmt.list_slot, iterable_type)
        length = self._call_runtime(
            "i64", "mutyx_list_len", f"{IR_TEXT} {items}"
        )
        more = self.fn.temp()
        self.fn.emit(f"{more} = icmp slt i64 {cursor}, {length}")
        self.fn.terminate(
            f"br i1 {more}, label %{body.label}, label %{end.label}"
        )

        self.fn.start(body)
        raw = self._call_runtime(
            "i64",
            "mutyx_list_get",
            f"{IR_TEXT} {items}",
            f"{IR_NUMBER} {cursor}",
        )
        self._store_slot(
            stmt.item_slot, self._unbox_value(raw, element), element
        )
        self.loops.append((end.label, step.label))
        try:
            self._block(stmt.body)
        finally:
            self.loops.pop()
        if not self.fn.terminated:
            self.fn.terminate(f"br label %{step.label}")

        self.fn.start(step)
        cursor, _ = self._load_slot(stmt.index_slot, NUMBER)
        self._store_slot(
            stmt.index_slot, self._checked_int("sadd", cursor, "1"), NUMBER
        )
        self.fn.terminate(f"br label %{condition.label}")
        self.fn.start(end)

    # -- expressions ---------------------------------------------------
    def _expr(self, node: ast.Expression | None) -> tuple[str, Type]:
        if node is None:  # pragma: no cover - parser invariant
            raise IRError("missing expression reached the LLVM back end")

        if isinstance(node, ast.NumberLiteral):
            if node.is_decimal:
                return _f64_literal(float(node.value)), DECIMAL
            return str(int(node.value)), NUMBER

        if isinstance(node, ast.TextLiteral):
            return self.module.string_constant(node.value), TEXT

        if isinstance(node, ast.BooleanLiteral):
            return ("true" if node.value else "false"), BOOLEAN

        if isinstance(node, ast.Identifier):
            return self._load_slot(node.slot, node.ty)

        if isinstance(node, ast.Unary):
            return self._unary(node)

        if isinstance(node, ast.Binary):
            return self._binary_expr(node)

        if isinstance(node, ast.Call):
            return self._call(node)

        if isinstance(node, ast.ListLiteral):
            return self._list_literal(node)

        if isinstance(node, ast.IndexAccess):
            return self._index_access(node)

        if isinstance(node, ast.MemberAccess):
            return self._member_access(node)

        self._unsupported(
            node,
            f"The LLVM back end does not implement {type(node).__name__}.",
        )

    def _list_literal(self, node: ast.ListLiteral) -> tuple[str, Type]:
        ty = getattr(node, "ty", None)
        element = ty.element if getattr(ty, "kind", "") == "list" else None
        kind = _LIST_KINDS.get(getattr(element, "kind", ""))
        if kind is None:  # pragma: no cover - the analyser rejects first
            self._unsupported(
                node,
                f"Lists of {element} are not implemented in the LLVM back end.",
            )
        values = self._call_runtime(
            IR_TEXT,
            "mutyx_list_new",
            f"{IR_NUMBER} {len(node.items)}",
            f"{IR_NUMBER} {kind}",
        )
        for index, item in enumerate(node.items):
            value = self._eval(item, element)
            self._call_runtime(
                IR_VOID,
                "mutyx_list_set",
                f"{IR_TEXT} {values}",
                f"{IR_NUMBER} {index}",
                f"i64 {self._box_value(value, element)}",
            )
        return values, ty

    def _index_access(self, node: ast.IndexAccess) -> tuple[str, Type]:
        values, target_type = self._expr(node.target)
        index, _ = self._expr(node.index)
        element = getattr(node, "ty", None)
        if element is None or getattr(element, "is_error", False):
            element = getattr(target_type, "element", None)
        raw = self._call_runtime(
            "i64",
            "mutyx_list_get",
            f"{IR_TEXT} {values}",
            f"{IR_NUMBER} {index}",
        )
        return self._unbox_value(raw, element), element

    def _field_ptr(self, object_: str, index: int) -> str:
        address = self.fn.temp()
        self.fn.emit(
            f"{address} = getelementptr inbounds i64, ptr {object_}, i64 {index}"
        )
        return address

    def _struct_info(self, node, ty):
        info = self.analysis.structures.get(getattr(ty, "name", ""))
        if info is None:  # pragma: no cover - the analyser resolves this first
            self._unsupported(
                node, "Structure access needs a known structure type."
            )
        return info

    def _struct_new(self, node: ast.Call) -> tuple[str, Type]:
        info = self._struct_info(node, node.ty)
        object_ = self._call_runtime(
            IR_TEXT, "mutyx_struct_new", f"{IR_NUMBER} {len(info.fields)}"
        )
        for index, (_, field_type) in enumerate(info.fields):
            value = self._eval(node.args[index], field_type)
            self.fn.emit(
                f"store i64 {self._box_value(value, field_type)}, "
                f"ptr {self._field_ptr(object_, index)}"
            )
        return object_, node.ty

    def _member_access(self, node: ast.MemberAccess) -> tuple[str, Type]:
        info = self._struct_info(node, getattr(node.target, "ty", None))
        object_, _ = self._expr(node.target)
        field_type = info.fields[node.field_index][1]
        raw = self.fn.temp()
        self.fn.emit(
            f"{raw} = load i64, ptr "
            f"{self._field_ptr(object_, node.field_index)}"
        )
        return self._unbox_value(raw, field_type), field_type

    def _field_assignment(self, stmt: ast.FieldAssignment) -> None:
        info = self._struct_info(stmt, getattr(stmt.target, "ty", None))
        field_type = info.fields[stmt.field_index][1]
        object_, _ = self._expr(stmt.target)
        if stmt.op == "=":
            value = self._eval(stmt.value, field_type)
        else:
            raw = self.fn.temp()
            self.fn.emit(
                f"{raw} = load i64, ptr "
                f"{self._field_ptr(object_, stmt.field_index)}"
            )
            current = self._unbox_value(raw, field_type)
            right = self._eval(stmt.value, field_type)
            value, _ = self._binary(
                stmt.op[0],
                current,
                field_type,
                right,
                field_type,
                field_type,
                stmt,
            )
        self.fn.emit(
            f"store i64 {self._box_value(value, field_type)}, "
            f"ptr {self._field_ptr(object_, stmt.field_index)}"
        )

    def _unary(self, node: ast.Unary) -> tuple[str, Type]:
        value, ty = self._expr(node.operand)
        if node.op == "-":
            if ty is NUMBER:
                return self._checked_int("ssub", "0", value), NUMBER
            if ty is DECIMAL:
                result = self.fn.temp()
                self.fn.emit(f"{result} = fneg double {value}")
                return result, DECIMAL
            self._unsupported(node, f"Unary '-' cannot be applied to {ty}.")
        if node.op == "not":
            result = self.fn.temp()
            self.fn.emit(f"{result} = icmp eq i1 {value}, false")
            return result, BOOLEAN
        if node.op == "~":
            if ty is NUMBER:
                result = self.fn.temp()
                self.fn.emit(f"{result} = xor i64 {value}, -1")
                return result, NUMBER
            self._unsupported(node, f"Unary '~' cannot be applied to {ty}.")
        self._unsupported(node, f"Unary operator '{node.op}' is not implemented.")

    def _binary_expr(self, node: ast.Binary) -> tuple[str, Type]:
        if node.op in ("and", "or"):
            return self._short_circuit(node)
        left, left_type = self._expr(node.left)
        right, right_type = self._expr(node.right)
        return self._binary(
            node.op,
            left,
            left_type,
            right,
            right_type,
            getattr(node, "ty", None),
            node,
        )

    def _short_circuit(self, node: ast.Binary) -> tuple[str, Type]:
        left, _ = self._expr(node.left)
        rhs_block = self.fn.new_block("logic.rhs")
        short_block = self.fn.new_block("logic.short")
        end = self.fn.new_block("logic.end")
        if node.op == "and":
            self.fn.terminate(
                f"br i1 {left}, label %{rhs_block.label}, label %{short_block.label}"
            )
            short_value = "false"
        else:
            self.fn.terminate(
                f"br i1 {left}, label %{short_block.label}, label %{rhs_block.label}"
            )
            short_value = "true"

        self.fn.start(rhs_block)
        right, _ = self._expr(node.right)
        rhs_end = self.fn.current
        self.fn.terminate(f"br label %{end.label}")

        self.fn.start(short_block)
        self.fn.terminate(f"br label %{end.label}")

        self.fn.start(end)
        result = self.fn.temp()
        self.fn.emit(
            f"{result} = phi i1 [ {right}, %{rhs_end.label} ], "
            f"[ {short_value}, %{short_block.label} ]"
        )
        return result, BOOLEAN

    def _binary(
        self,
        op: str,
        left: str,
        left_type: Type,
        right: str,
        right_type: Type,
        result_type: Type | None,
        node,
    ) -> tuple[str, Type]:
        numeric = is_numeric(left_type) and is_numeric(right_type)

        if op == "+" and left_type is TEXT and right_type is TEXT:
            result = self._call_runtime(
                IR_TEXT,
                "mutyx_text_concat",
                f"{IR_TEXT} {left}",
                f"{IR_TEXT} {right}",
            )
            return result, TEXT

        if op in ("==", "!=", "<", "<=", ">", ">="):
            if left_type is BOOLEAN and right_type is BOOLEAN and op in ("==", "!="):
                predicate = "eq" if op == "==" else "ne"
                result = self.fn.temp()
                self.fn.emit(f"{result} = icmp {predicate} i1 {left}, {right}")
                return result, BOOLEAN
            if left_type is TEXT and right_type is TEXT:
                compared = self._call_runtime(
                    "i64",
                    "mutyx_text_cmp",
                    f"{IR_TEXT} {left}",
                    f"{IR_TEXT} {right}",
                )
                predicate = {
                    "==": "eq",
                    "!=": "ne",
                    "<": "slt",
                    "<=": "sle",
                    ">": "sgt",
                    ">=": "sge",
                }[op]
                result = self.fn.temp()
                self.fn.emit(f"{result} = icmp {predicate} i64 {compared}, 0")
                return result, BOOLEAN
            if numeric:
                use_decimal = left_type is DECIMAL or right_type is DECIMAL
                if use_decimal:
                    left = self._coerce(left, left_type, DECIMAL)
                    right = self._coerce(right, right_type, DECIMAL)
                    predicate = {
                        "==": "oeq",
                        "!=": "one",
                        "<": "olt",
                        "<=": "ole",
                        ">": "ogt",
                        ">=": "oge",
                    }[op]
                    result = self.fn.temp()
                    self.fn.emit(f"{result} = fcmp {predicate} double {left}, {right}")
                    return result, BOOLEAN
                predicate = {
                    "==": "eq",
                    "!=": "ne",
                    "<": "slt",
                    "<=": "sle",
                    ">": "sgt",
                    ">=": "sge",
                }[op]
                result = self.fn.temp()
                self.fn.emit(f"{result} = icmp {predicate} i64 {left}, {right}")
                return result, BOOLEAN
            self._unsupported(node, f"Cannot compare {left_type} with {right_type}.")

        if op in ("&", "|", "^", "<<", ">>"):
            if left_type is NUMBER and right_type is NUMBER:
                return self._bitwise_op(op, left, right), NUMBER
            self._unsupported(
                node, f"Operator '{op}' requires Number operands."
            )

        if numeric:
            use_decimal = (
                op == "/"
                or left_type is DECIMAL
                or right_type is DECIMAL
                or (result_type is not None and result_type is DECIMAL)
            )
            if use_decimal:
                left = self._coerce(left, left_type, DECIMAL)
                right = self._coerce(right, right_type, DECIMAL)
                if op == "/":
                    # Only division and remainder raise MTX4001; `x + 0.0` must
                    # not be treated as a division by zero (the VM agrees).
                    self._guard_zero_decimal(right)
                    result = self.fn.temp()
                    self.fn.emit(f"{result} = fdiv double {left}, {right}")
                    return result, DECIMAL
                if op == "+":
                    result = self.fn.temp()
                    self.fn.emit(f"{result} = fadd double {left}, {right}")
                    return result, DECIMAL
                if op == "-":
                    result = self.fn.temp()
                    self.fn.emit(f"{result} = fsub double {left}, {right}")
                    return result, DECIMAL
                if op == "*":
                    result = self.fn.temp()
                    self.fn.emit(f"{result} = fmul double {left}, {right}")
                    return result, DECIMAL
                if op == "%":
                    result = self._call_runtime(
                        IR_DECIMAL,
                        "mutyx_fmod",
                        f"{IR_DECIMAL} {left}",
                        f"{IR_DECIMAL} {right}",
                    )
                    return result, DECIMAL
                self._unsupported(node, f"Operator '{op}' is not implemented.")

            if op == "+":
                return self._checked_int("sadd", left, right), NUMBER
            if op == "-":
                return self._checked_int("ssub", left, right), NUMBER
            if op == "*":
                return self._checked_int("smul", left, right), NUMBER
            if op == "%":
                self._guard_zero_integer(right)
                return self._integer_mod(left, right), NUMBER
            if op == "/":  # pragma: no cover - '/' is always Decimal
                self._unsupported(node, "Integer division is not used by MutyX.")

        self._unsupported(
            node,
            f"Operator '{op}' on {left_type} and {right_type} is not "
            "implemented in the LLVM back end.",
        )

    def _call_runtime(self, return_type: str, name: str, *arguments: str) -> str:
        joined = ", ".join(arguments)
        if return_type == IR_VOID:
            self.fn.emit(f"call void @{name}({joined})")
            return ""
        result = self.fn.temp()
        self.fn.emit(f"{result} = call {return_type} @{name}({joined})")
        return result

    def _runtime_boolean(self, name: str, *arguments: str) -> str:
        """Call a runtime predicate returning ``i32``; give back an ``i1``."""
        raw = self._call_runtime("i32", name, *arguments)
        result = self.fn.temp()
        self.fn.emit(f"{result} = icmp ne i32 {raw}, 0")
        return result

    def _checked_int(self, intrinsic: str, left: str, right: str) -> str:
        fail = self._fail_block("overflow", "mutyx_panic_overflow")
        intrinsic_name = f"llvm.{intrinsic}.with.overflow.i64"
        self.module.declare("{ i64, i1 }", intrinsic_name, ["i64", "i64"])
        pair = self.fn.temp()
        self.fn.emit(
            f"{pair} = call {{ i64, i1 }} @{intrinsic_name}(i64 {left}, i64 {right})"
        )
        value = self.fn.temp()
        self.fn.emit(f"{value} = extractvalue {{ i64, i1 }} {pair}, 0")
        overflow = self.fn.temp()
        self.fn.emit(f"{overflow} = extractvalue {{ i64, i1 }} {pair}, 1")
        ok = self.fn.new_block("arith.ok")
        self.fn.terminate(
            f"br i1 {overflow}, label %{fail.label}, label %{ok.label}"
        )
        self.fn.start(ok)
        return value

    def _integer_mod(self, left: str, right: str) -> str:
        """Floored remainder: the result takes the sign of the divisor.

        MutyX documents ``%`` on Numbers as floored division and the VM
        implements it with Python's ``%``, but LLVM's ``srem`` truncates
        (``7 % -3`` is ``1``, not ``-2``).  So ``srem`` is corrected here by
        adding the divisor when the remainder and divisor have opposite
        signs.  ``x % -1`` is folded to 0 because ``srem`` traps on
        ``INT64_MIN % -1``.
        """
        zero = self.fn.new_block("mod.zero")
        compute = self.fn.new_block("mod.compute")
        adjust = self.fn.new_block("mod.adjust")
        end = self.fn.new_block("mod.end")
        minus_one = self.fn.temp()
        self.fn.emit(f"{minus_one} = icmp eq i64 {right}, -1")
        self.fn.terminate(
            f"br i1 {minus_one}, label %{zero.label}, label %{compute.label}"
        )
        self.fn.start(zero)
        self.fn.terminate(f"br label %{end.label}")
        self.fn.start(compute)
        remainder = self.fn.temp()
        self.fn.emit(f"{remainder} = srem i64 {left}, {right}")
        nonzero = self.fn.temp()
        self.fn.emit(f"{nonzero} = icmp ne i64 {remainder}, 0")
        remainder_negative = self.fn.temp()
        self.fn.emit(f"{remainder_negative} = icmp slt i64 {remainder}, 0")
        divisor_negative = self.fn.temp()
        self.fn.emit(f"{divisor_negative} = icmp slt i64 {right}, 0")
        opposite = self.fn.temp()
        self.fn.emit(
            f"{opposite} = icmp ne i1 {remainder_negative}, {divisor_negative}"
        )
        needs_adjust = self.fn.temp()
        self.fn.emit(f"{needs_adjust} = and i1 {nonzero}, {opposite}")
        self.fn.terminate(
            f"br i1 {needs_adjust}, label %{adjust.label}, label %{end.label}"
        )
        self.fn.start(adjust)
        floored = self.fn.temp()
        self.fn.emit(f"{floored} = add i64 {remainder}, {right}")
        self.fn.terminate(f"br label %{end.label}")
        self.fn.start(end)
        result = self.fn.temp()
        self.fn.emit(
            f"{result} = phi i64 [ 0, %{zero.label} ], "
            f"[ {remainder}, %{compute.label} ], "
            f"[ {floored}, %{adjust.label} ]"
        )
        return result

    def _bitwise_op(self, op: str, left: str, right: str) -> str:
        if op in ("<<", ">>"):
            self._guard_shift(right)
            instruction = "shl" if op == "<<" else "ashr"
        else:
            instruction = {"&": "and", "|": "or", "^": "xor"}[op]
        result = self.fn.temp()
        self.fn.emit(f"{result} = {instruction} i64 {left}, {right}")
        return result

    def _guard_shift(self, count: str) -> None:
        """LLVM treats an out-of-range shift as poison; MutyX reports MTX4011."""
        fail = self._fail_block("shift", "mutyx_panic_shift")
        ok = self.fn.new_block("shift.ok")
        too_big = self.fn.temp()
        self.fn.emit(f"{too_big} = icmp ugt i64 {count}, 63")
        self.fn.terminate(
            f"br i1 {too_big}, label %{fail.label}, label %{ok.label}"
        )
        self.fn.start(ok)

    def _guard_zero_integer(self, value: str) -> None:
        fail = self._fail_block("divzero", "mutyx_panic_divzero")
        ok = self.fn.new_block("div.ok")
        is_zero = self.fn.temp()
        self.fn.emit(f"{is_zero} = icmp eq i64 {value}, 0")
        self.fn.terminate(f"br i1 {is_zero}, label %{fail.label}, label %{ok.label}")
        self.fn.start(ok)

    def _guard_negative_decimal(self, value: str) -> None:
        """`math.sqrt` rejects negatives with MTX4010, exactly like the VM."""
        fail = self._fail_block("sqrt", "mutyx_panic_sqrt")
        ok = self.fn.new_block("sqrt.ok")
        negative = self.fn.temp()
        self.fn.emit(f"{negative} = fcmp olt double {value}, 0.0")
        self.fn.terminate(
            f"br i1 {negative}, label %{fail.label}, label %{ok.label}"
        )
        self.fn.start(ok)

    def _guard_zero_decimal(self, value: str) -> None:
        fail = self._fail_block("divzero", "mutyx_panic_divzero")
        ok = self.fn.new_block("div.ok")
        is_zero = self.fn.temp()
        self.fn.emit(f"{is_zero} = fcmp oeq double {value}, 0.0")
        self.fn.terminate(f"br i1 {is_zero}, label %{fail.label}, label %{ok.label}")
        self.fn.start(ok)

    def _fail_block(self, key: str, runtime_function: str):
        existing = self.fail_blocks.get(key)
        if existing is not None:
            return existing
        previous = self.fn.current
        block = self.fn.new_block(f"{key}.fail")
        self.fail_blocks[key] = block
        self.fn.start(block)
        self.fn.emit(f"call void @{runtime_function}()")
        self.fn.terminate("unreachable")
        self.fn.start(previous)
        return block

    # -- calls ---------------------------------------------------------
    def _call(self, node: ast.Call) -> tuple[str, Type]:
        if node.callee_kind == "user":
            return self._user_call(node)
        if node.callee_kind == "builtin":
            return self._builtin_call(node)
        if node.callee_kind == "struct":
            return self._struct_new(node)
        self._unsupported(node, f"Unresolved call to '{node.name}'.")

    def _user_call(self, node: ast.Call) -> tuple[str, Type]:
        info = self.analysis.task_by_index(node.function_index)
        param_types = list(getattr(node, "param_types", []))
        arguments: list[str] = []
        for index, arg in enumerate(node.args):
            target = param_types[index] if index < len(param_types) else None
            ty = info.param_types[index] if index < len(info.param_types) else None
            ir = self._ir_type(ty)
            arguments.append(f"{ir} {self._eval(arg, target)}")
        name = f"mutyx_task_{node.function_index}_{info.name}"
        joined = ", ".join(arguments)
        if node.ty is VOID:
            self.fn.emit(f"call void @{name}({joined})")
            return "", VOID
        result = self.fn.temp()
        self.fn.emit(f"{result} = call {self._ir_type(node.ty)} @{name}({joined})")
        return result, node.ty

    #: ``window.*`` — the desktop-window surface.  Every call is a runtime
    #: call; the C signatures list the Text argument first, MutyX lists it
    #: where it reads best, so the two orders are spelled out here rather than
    #: zipped positionally.
    def _window_call(self, node: ast.Call, qualified: str) -> tuple[str, Type]:
        def numeric(index: int) -> str:
            return f"{IR_NUMBER} {self._eval(node.args[index], NUMBER)}"

        if qualified == "window.open":
            title = f"{IR_TEXT} {self._eval(node.args[0], TEXT)}"
            self._call_runtime(
                IR_VOID, "mutyx_window_open", title, numeric(1), numeric(2)
            )
            return "", VOID

        if qualified == "window.fill":
            self._call_runtime(
                IR_VOID,
                "mutyx_window_fill",
                numeric(0), numeric(1), numeric(2), numeric(3), numeric(4),
            )
            return "", VOID

        if qualified == "window.round":
            self._call_runtime(
                IR_VOID,
                "mutyx_window_round",
                numeric(0), numeric(1), numeric(2), numeric(3), numeric(4),
                numeric(5),
            )
            return "", VOID

        if qualified == "window.ring":
            self._call_runtime(
                IR_VOID,
                "mutyx_window_ring",
                numeric(0), numeric(1), numeric(2), numeric(3), numeric(4),
                numeric(5),
            )
            return "", VOID

        if qualified == "window.line":
            self._call_runtime(
                IR_VOID,
                "mutyx_window_line",
                numeric(0), numeric(1), numeric(2), numeric(3), numeric(4),
            )
            return "", VOID

        if qualified == "window.text":
            x = self._eval(node.args[0], NUMBER)
            y = self._eval(node.args[1], NUMBER)
            value = self._eval(node.args[2], TEXT)
            size = self._eval(node.args[3], NUMBER)
            weight = self._eval(node.args[4], NUMBER)
            colour = self._eval(node.args[5], NUMBER)
            self._call_runtime(
                IR_VOID,
                "mutyx_window_text",
                f"{IR_TEXT} {value}",
                f"{IR_NUMBER} {x}",
                f"{IR_NUMBER} {y}",
                f"{IR_NUMBER} {size}",
                f"{IR_NUMBER} {weight}",
                f"{IR_NUMBER} {colour}",
            )
            return "", VOID

        if qualified == "window.text_width":
            value = self._eval(node.args[0], TEXT)
            return (
                self._call_runtime(
                    "i64",
                    "mutyx_window_text_width",
                    f"{IR_TEXT} {value}",
                    numeric(1),
                    numeric(2),
                ),
                NUMBER,
            )

        if qualified == "window.text_height":
            return (
                self._call_runtime(
                    "i64", "mutyx_window_text_height", numeric(0), numeric(1)
                ),
                NUMBER,
            )

        if qualified == "window.present":
            self._call_runtime(IR_VOID, "mutyx_window_present")
            return "", VOID

        if qualified == "window.close":
            self._call_runtime(IR_VOID, "mutyx_window_close")
            return "", VOID

        if qualified == "window.frameless":
            self._call_runtime(
                IR_VOID, "mutyx_window_frameless", numeric(0), numeric(1)
            )
            return "", VOID

        if qualified == "window.opacity":
            self._call_runtime(IR_VOID, "mutyx_window_opacity", numeric(0))
            return "", VOID

        if qualified == "window.drag":
            self._call_runtime(IR_VOID, "mutyx_window_drag")
            return "", VOID

        if qualified == "window.event":
            return self._call_runtime(IR_TEXT, "mutyx_window_event"), TEXT

        if qualified == "window.mouse_x":
            return self._call_runtime("i64", "mutyx_window_mouse_x"), NUMBER

        if qualified == "window.mouse_y":
            return self._call_runtime("i64", "mutyx_window_mouse_y"), NUMBER

        if qualified == "window.closed":
            return self._runtime_boolean("mutyx_window_closed"), BOOLEAN

        if qualified == "window.visible":
            return self._runtime_boolean("mutyx_window_visible"), BOOLEAN

        self._unsupported(node, f"'{qualified}' is not implemented.")

    def _graphics3d_call(self, node: ast.Call, qualified: str) -> tuple[str, Type]:
        def numeric(index: int) -> str:
            return f"{IR_NUMBER} {self._eval(node.args[index], NUMBER)}"

        names = {
            "graphics3d.open": ("mutyx_graphics3d_open", 0),
            "graphics3d.begin_model": ("mutyx_graphics3d_begin_model", 0),
            "graphics3d.end_model": ("mutyx_graphics3d_end_model", 0),
            "graphics3d.draw_model": ("mutyx_graphics3d_draw_model", 0),
            "graphics3d.present": ("mutyx_graphics3d_present", 0),
        }
        if qualified in names:
            function, _ = names[qualified]
            self._call_runtime(IR_VOID, function)
            return "", VOID

        if qualified == "graphics3d.cube":
            self._call_runtime(IR_VOID, "mutyx_graphics3d_cube",
                               *(numeric(index) for index in range(5)))
            return "", VOID
        if qualified == "graphics3d.begin_frame":
            self._call_runtime(IR_VOID, "mutyx_graphics3d_begin_frame", numeric(0))
            return "", VOID
        if qualified == "graphics3d.camera":
            self._call_runtime(IR_VOID, "mutyx_graphics3d_camera",
                               *(numeric(index) for index in range(6)))
            return "", VOID
        if qualified == "graphics3d.hud_box":
            self._call_runtime(IR_VOID, "mutyx_graphics3d_hud_box",
                               *(numeric(index) for index in range(5)))
            return "", VOID
        if qualified == "graphics3d.hud_text":
            value = self._eval(node.args[2], TEXT)
            self._call_runtime(IR_VOID, "mutyx_graphics3d_hud_text",
                               f"{IR_TEXT} {value}", numeric(0), numeric(1), numeric(3))
            return "", VOID
        self._unsupported(node, f"'{qualified}' is not implemented.")

    def _builtin_call(self, node: ast.Call) -> tuple[str, Type]:
        qualified = self.analysis.builtins[node.builtin_index]

        if qualified.startswith("window."):
            return self._window_call(node, qualified)
        if qualified.startswith("graphics3d."):
            return self._graphics3d_call(node, qualified)

        if qualified == "core.to_text":
            value, ty = self._expr(node.args[0])
            return self._to_text(value, ty), TEXT

        if qualified == "core.write":
            value, ty = self._expr(node.args[0])
            text = self._to_text(value, ty)
            self._call_runtime(IR_VOID, "mutyx_write_text", f"{IR_TEXT} {text}")
            return "", VOID

        if qualified == "core.write_error":
            value, ty = self._expr(node.args[0])
            text = self._to_text(value, ty)
            self._call_runtime(IR_VOID, "mutyx_write_error", f"{IR_TEXT} {text}")
            return "", VOID

        if qualified == "core.to_number":
            text, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    "i64", "mutyx_parse_i64", f"{IR_TEXT} {text}"
                ),
                NUMBER,
            )

        if qualified == "core.to_decimal":
            text, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    IR_DECIMAL, "mutyx_parse_f64", f"{IR_TEXT} {text}"
                ),
                DECIMAL,
            )

        if qualified == "core.assert":
            condition, _ = self._expr(node.args[0])
            message, _ = self._expr(node.args[1])
            fail = self.fn.new_block("assert.fail")
            ok = self.fn.new_block("assert.ok")
            self.fn.terminate(
                f"br i1 {condition}, label %{ok.label}, label %{fail.label}"
            )
            self.fn.start(fail)
            self._call_runtime(
                IR_VOID, "mutyx_assert_failed", f"{IR_TEXT} {message}"
            )
            self.fn.terminate("unreachable")
            self.fn.start(ok)
            return "", VOID

        if qualified == "core.read_line":
            return self._call_runtime(IR_TEXT, "mutyx_read_line"), TEXT

        if qualified == "core.gc":
            return "0", NUMBER

        if qualified == "text.length":
            text, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    "i64", "mutyx_text_len", f"{IR_TEXT} {text}"
                ),
                NUMBER,
            )

        if qualified == "text.trim":
            text, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    IR_TEXT, "mutyx_text_trim", f"{IR_TEXT} {text}"
                ),
                TEXT,
            )

        if qualified == "text.slice":
            text, _ = self._expr(node.args[0])
            start, _ = self._expr(node.args[1])
            end, _ = self._expr(node.args[2])
            return (
                self._call_runtime(
                    IR_TEXT,
                    "mutyx_text_slice",
                    f"{IR_TEXT} {text}",
                    f"{IR_NUMBER} {start}",
                    f"{IR_NUMBER} {end}",
                ),
                TEXT,
            )

        if qualified == "text.repeat":
            text = self._eval(node.args[0], TEXT)
            count = self._eval(node.args[1], NUMBER)
            return (
                self._call_runtime(
                    IR_TEXT,
                    "mutyx_text_repeat",
                    f"{IR_TEXT} {text}",
                    f"{IR_NUMBER} {count}",
                ),
                TEXT,
            )

        if qualified in ("text.lower", "text.upper"):
            text = self._eval(node.args[0], TEXT)
            function = "mutyx_text_lower" if qualified == "text.lower" else "mutyx_text_upper"
            return self._call_runtime(IR_TEXT, function, f"{IR_TEXT} {text}"), TEXT

        if qualified == "text.replace":
            value = self._eval(node.args[0], TEXT)
            old = self._eval(node.args[1], TEXT)
            new = self._eval(node.args[2], TEXT)
            return (
                self._call_runtime(
                    IR_TEXT,
                    "mutyx_text_replace",
                    f"{IR_TEXT} {value}",
                    f"{IR_TEXT} {old}",
                    f"{IR_TEXT} {new}",
                ),
                TEXT,
            )

        if qualified == "text.char_at":
            text, _ = self._expr(node.args[0])
            index, _ = self._expr(node.args[1])
            return (
                self._call_runtime(
                    IR_TEXT,
                    "mutyx_text_char_at",
                    f"{IR_TEXT} {text}",
                    f"{IR_NUMBER} {index}",
                ),
                TEXT,
            )

        if qualified in (
            "text.starts_with",
            "text.ends_with",
            "text.contains",
        ):
            text, _ = self._expr(node.args[0])
            other, _ = self._expr(node.args[1])
            name = {
                "text.starts_with": "mutyx_text_starts_with",
                "text.ends_with": "mutyx_text_ends_with",
                "text.contains": "mutyx_text_contains",
            }[qualified]
            return (
                self._runtime_boolean(
                    name, f"{IR_TEXT} {text}", f"{IR_TEXT} {other}"
                ),
                BOOLEAN,
            )

        if qualified == "text.index_of":
            text, _ = self._expr(node.args[0])
            other, _ = self._expr(node.args[1])
            return (
                self._call_runtime(
                    "i64",
                    "mutyx_text_index_of",
                    f"{IR_TEXT} {text}",
                    f"{IR_TEXT} {other}",
                ),
                NUMBER,
            )

        if qualified == "text.code_at":
            text, _ = self._expr(node.args[0])
            index, _ = self._expr(node.args[1])
            return (
                self._call_runtime(
                    "i64",
                    "mutyx_text_code_at",
                    f"{IR_TEXT} {text}",
                    f"{IR_NUMBER} {index}",
                ),
                NUMBER,
            )

        if qualified == "text.from_codes":
            values, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    IR_TEXT, "mutyx_text_from_codes", f"{IR_TEXT} {values}"
                ),
                TEXT,
            )

        if qualified == "core._text_from_codes":
            values, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    IR_TEXT, "mutyx_text_from_codes_utf8", f"{IR_TEXT} {values}"
                ),
                TEXT,
            )

        if qualified == "text.from_code":
            code, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    IR_TEXT, "mutyx_text_from_code", f"{IR_NUMBER} {code}"
                ),
                TEXT,
            )

        if qualified == "filesystem.exists":
            path, _ = self._expr(node.args[0])
            return (
                self._runtime_boolean(
                    "mutyx_file_exists", f"{IR_TEXT} {path}"
                ),
                BOOLEAN,
            )

        if qualified == "filesystem.is_directory":
            path, _ = self._expr(node.args[0])
            return (
                self._runtime_boolean("mutyx_is_directory", f"{IR_TEXT} {path}"),
                BOOLEAN,
            )

        if qualified == "filesystem.file_size":
            path, _ = self._expr(node.args[0])
            return self._call_runtime("i64", "mutyx_file_size", f"{IR_TEXT} {path}"), NUMBER

        if qualified == "filesystem.remove_file":
            path, _ = self._expr(node.args[0])
            self._call_runtime(IR_VOID, "mutyx_remove_file", f"{IR_TEXT} {path}")
            return "", VOID

        if qualified == "filesystem.basename":
            path, _ = self._expr(node.args[0])
            return self._call_runtime(IR_TEXT, "mutyx_basename", f"{IR_TEXT} {path}"), TEXT

        if qualified == "filesystem.join":
            left = self._eval(node.args[0], TEXT)
            right = self._eval(node.args[1], TEXT)
            return (
                self._call_runtime(
                    IR_TEXT, "mutyx_path_join", f"{IR_TEXT} {left}", f"{IR_TEXT} {right}"
                ),
                TEXT,
            )

        if qualified == "filesystem.read_bytes":
            path, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    IR_TEXT, "mutyx_read_bytes", f"{IR_TEXT} {path}"
                ),
                list_type(NUMBER),
            )

        if qualified == "filesystem.read_text":
            path, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    IR_TEXT, "mutyx_read_text", f"{IR_TEXT} {path}"
                ),
                TEXT,
            )

        if qualified == "filesystem.write_text":
            path = self._eval(node.args[0], TEXT)
            content = self._eval(node.args[1], TEXT)
            self._call_runtime(
                IR_VOID,
                "mutyx_write_text_file",
                f"{IR_TEXT} {path}",
                f"{IR_TEXT} {content}",
            )
            return "", VOID

        if qualified == "filesystem.write_bytes":
            path = self._eval(node.args[0], TEXT)
            values, _ = self._expr(node.args[1])
            self._call_runtime(
                IR_VOID,
                "mutyx_write_bytes",
                f"{IR_TEXT} {path}",
                f"{IR_TEXT} {values}",
            )
            return "", VOID

        if qualified == "system.blit":
            values, _ = self._expr(node.args[0])
            width, _ = self._expr(node.args[1])
            height, _ = self._expr(node.args[2])
            self._call_runtime(
                IR_VOID,
                "mutyx_blit",
                f"{IR_TEXT} {values}",
                f"{IR_NUMBER} {width}",
                f"{IR_NUMBER} {height}",
            )
            return "", VOID

        if qualified == "networking.listen" or qualified == "networking.listen_public":
            port, _ = self._expr(node.args[0])
            public = "1" if qualified.endswith("public") else "0"
            return (
                self._call_runtime(
                    "i64",
                    "mutyx_net_listen",
                    f"{IR_NUMBER} {port}",
                    f"{IR_NUMBER} {public}",
                ),
                NUMBER,
            )

        if qualified == "networking.port" or qualified == "networking.accept":
            handle, _ = self._expr(node.args[0])
            function = (
                "mutyx_net_port" if qualified.endswith("port") else "mutyx_net_accept"
            )
            return (
                self._call_runtime("i64", function, f"{IR_NUMBER} {handle}"),
                NUMBER,
            )

        if qualified == "networking.connect":
            host, _ = self._expr(node.args[0])
            port, _ = self._expr(node.args[1])
            return (
                self._call_runtime(
                    "i64",
                    "mutyx_net_connect",
                    f"{IR_TEXT} {host}",
                    f"{IR_NUMBER} {port}",
                ),
                NUMBER,
            )

        if qualified == "networking.send":
            handle, _ = self._expr(node.args[0])
            payload, _ = self._expr(node.args[1])
            return (
                self._call_runtime(
                    "i64",
                    "mutyx_net_send",
                    f"{IR_NUMBER} {handle}",
                    f"{IR_TEXT} {payload}",
                ),
                NUMBER,
            )

        if qualified == "networking.recv":
            handle, _ = self._expr(node.args[0])
            limit, _ = self._expr(node.args[1])
            return (
                self._call_runtime(
                    IR_TEXT,
                    "mutyx_net_recv",
                    f"{IR_NUMBER} {handle}",
                    f"{IR_NUMBER} {limit}",
                ),
                TEXT,
            )

        if qualified == "networking.address":
            handle, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    IR_TEXT, "mutyx_net_address", f"{IR_NUMBER} {handle}"
                ),
                TEXT,
            )

        if qualified == "networking.close":
            handle, _ = self._expr(node.args[0])
            self._call_runtime("void", "mutyx_net_close", f"{IR_NUMBER} {handle}")
            return "", VOID

        if qualified == "system.blit_cells":
            codes, _ = self._expr(node.args[0])
            styles, _ = self._expr(node.args[1])
            width, _ = self._expr(node.args[2])
            height, _ = self._expr(node.args[3])
            self._call_runtime(
                IR_VOID,
                "mutyx_blit_cells",
                f"{IR_TEXT} {codes}",
                f"{IR_TEXT} {styles}",
                f"{IR_NUMBER} {width}",
                f"{IR_NUMBER} {height}",
            )
            return "", VOID

        if qualified == "collections.length":
            values, _ = self._expr(node.args[0])
            return (
                self._call_runtime(
                    "i64", "mutyx_list_len", f"{IR_TEXT} {values}"
                ),
                NUMBER,
            )

        if qualified == "collections.clear":
            values, _ = self._expr(node.args[0])
            self._call_runtime(IR_VOID, "mutyx_list_clear", f"{IR_TEXT} {values}")
            return "", VOID

        if qualified == "collections.is_empty":
            values, _ = self._expr(node.args[0])
            return self._runtime_boolean(
                "mutyx_list_is_empty", f"{IR_TEXT} {values}"
            ), BOOLEAN

        if qualified in ("collections.contains", "collections.index_of"):
            values, values_type = self._expr(node.args[0])
            element_type = getattr(values_type, "element", None)
            if getattr(element_type, "kind", "") not in {
                "number", "decimal", "text", "boolean", "struct"
            }:
                self._unsupported(
                    node,
                    f"{qualified} on {element_type or 'Any'} elements is not implemented.",
                )
            value, value_type = self._expr(node.args[1])
            boxed = self._box_value(value, value_type)
            value_kind = _LIST_KINDS.get(getattr(value_type, "kind", ""), -1)
            if qualified == "collections.contains":
                return self._runtime_boolean(
                    "mutyx_list_contains", f"{IR_TEXT} {values}",
                    f"i64 {boxed}", f"i64 {value_kind}"
                ), BOOLEAN
            return self._call_runtime(
                "i64", "mutyx_list_index_of", f"{IR_TEXT} {values}",
                f"i64 {boxed}", f"i64 {value_kind}"
            ), NUMBER

        if qualified == "collections.sort_numbers":
            values, _ = self._expr(node.args[0])
            self._call_runtime(
                IR_VOID, "mutyx_list_sort_numbers", f"{IR_TEXT} {values}"
            )
            return "", VOID

        if qualified == "collections.push":
            values, _ = self._expr(node.args[0])
            value, value_type = self._expr(node.args[1])
            self._call_runtime(
                IR_VOID,
                "mutyx_list_push",
                f"{IR_TEXT} {values}",
                f"i64 {self._box_value(value, value_type)}",
            )
            return "", VOID

        if qualified == "collections.sort_text":
            values, _ = self._expr(node.args[0])
            self._call_runtime(IR_VOID, "mutyx_list_sort_text", f"{IR_TEXT} {values}")
            return "", VOID

        if qualified == "collections.remove_at":
            values, values_type = self._expr(node.args[0])
            index, _ = self._expr(node.args[1])
            element_type = getattr(values_type, "element", node.ty)
            raw = self._call_runtime(
                "i64",
                "mutyx_list_remove_at",
                f"{IR_TEXT} {values}",
                f"{IR_NUMBER} {index}",
            )
            return self._unbox_value(raw, element_type), element_type

        if qualified == "collections.insert":
            values, _ = self._expr(node.args[0])
            index, _ = self._expr(node.args[1])
            value, value_type = self._expr(node.args[2])
            self._call_runtime(
                IR_VOID,
                "mutyx_list_insert",
                f"{IR_TEXT} {values}",
                f"{IR_NUMBER} {index}",
                f"i64 {self._box_value(value, value_type)}",
            )
            return "", VOID

        if qualified == "collections.reverse":
            values, _ = self._expr(node.args[0])
            self._call_runtime(IR_VOID, "mutyx_list_reverse", f"{IR_TEXT} {values}")
            return "", VOID

        if qualified == "time.millis":
            return self._call_runtime("i64", "mutyx_millis"), NUMBER

        if qualified == "time.now":
            return self._call_runtime("i64", "mutyx_now"), NUMBER

        if qualified == "time.iso8601":
            timestamp = self._eval(node.args[0], NUMBER)
            return self._call_runtime(
                IR_TEXT, "mutyx_iso8601", f"{IR_NUMBER} {timestamp}"
            ), TEXT

        if qualified == "time.sleep":
            value = self._eval(node.args[0], NUMBER)
            self._call_runtime(IR_VOID, "mutyx_sleep", f"{IR_NUMBER} {value}")
            return "", VOID

        if qualified == "system.read_key":
            return self._call_runtime(IR_TEXT, "mutyx_read_key"), TEXT

        if qualified == "system.env":
            name = self._eval(node.args[0], TEXT)
            return self._call_runtime(
                IR_TEXT, "mutyx_env", f"{IR_TEXT} {name}"
            ), TEXT

        if qualified == "system.os":
            return self._call_runtime(IR_TEXT, "mutyx_os"), TEXT

        if qualified == "system.arch":
            return self._call_runtime(IR_TEXT, "mutyx_arch"), TEXT

        if qualified == "system.runtime":
            return self._call_runtime(IR_TEXT, "mutyx_runtime_version"), TEXT

        if qualified == "system.run":
            arguments = self._eval(node.args[0], list_type(TEXT))
            return self._call_runtime("i64", "mutyx_system_run", f"{IR_TEXT} {arguments}"), NUMBER

        if qualified == "system.run_until":
            arguments = self._eval(node.args[0], list_type(TEXT))
            marker = self._eval(node.args[1], TEXT)
            timeout = self._eval(node.args[2], NUMBER)
            return self._call_runtime(
                "i64", "mutyx_system_run_until",
                f"{IR_TEXT} {arguments}", f"{IR_TEXT} {marker}",
                f"{IR_NUMBER} {timeout}",
            ), NUMBER

        if qualified == "threads.cpu_count":
            return self._call_runtime("i64", "mutyx_cpu_count"), NUMBER

        if qualified == "threads.spawn":
            task_name = node.args[0]
            task_arguments = node.args[1]
            tasks = [task for task in self.analysis.tasks if task.name != "__script__"]
            if isinstance(task_name, ast.TextLiteral):
                info = next((task for task in tasks if task.name == task_name.value), None)
                possible = [info] if info is not None else []
            else:
                possible = tasks
            signature = possible[0].param_types if possible else []
            varying_arity = any(
                len(task.param_types) != len(signature) for task in possible[1:]
            )
            varying_types = any(
                task.param_types != signature for task in possible[1:]
            )
            typed_dispatch = varying_types and not varying_arity
            selector_name = None
            arity_name = None
            data_selector_name = None
            type_validator_name = None
            if varying_arity:
                signature = max(possible, key=lambda task: len(task.param_types)).param_types
                for task in possible:
                    if any(
                        parameter.name != signature[index].name
                        for index, parameter in enumerate(task.param_types)
                    ):
                        self._unsupported(
                            node,
                            "dynamic task names with different arities require a shared argument type",
                        )
                selector_index = len(self.module.functions)
                selector_name = f"mutyx_thread_select_{selector_index}"
                arity_name = f"mutyx_thread_arity_{selector_index}"
                self._lower_thread_selector(selector_name, possible)
                self._lower_thread_arity_selector(arity_name, possible)
            elif typed_dispatch:
                selector_index = len(self.module.functions)
                selector_name = f"mutyx_thread_select_{selector_index}"
                data_selector_name = f"mutyx_thread_data_{selector_index}"
                type_validator_name = f"mutyx_thread_types_{selector_index}"
                self._lower_thread_selector(selector_name, possible)
                self._lower_thread_data_selector(data_selector_name, possible)
            literal_arguments = isinstance(task_arguments, ast.ListLiteral)
            if literal_arguments:
                argument_nodes = task_arguments.items
                if possible and not varying_arity and len(argument_nodes) != len(signature):
                    self._unsupported(node, "native threads.spawn argument count must match the task declaration")
            else:
                argument_nodes = []
                argument_list_type = getattr(task_arguments, "ty", None)
                if possible and (
                    getattr(argument_list_type, "kind", "") != "list"
                    or any(
                        getattr(getattr(argument_list_type, "element", None), "name", None) != ty.name
                        for ty in signature
                    )
                ):
                    self._unsupported(node, "native threads.spawn argument-list element types must match the task parameters")
            for argument, ty in zip(argument_nodes, signature):
                kind = getattr(ty, "kind", "")
                if kind == "list" and getattr(getattr(ty, "element", None), "kind", "") not in _LIST_KINDS:
                    self._unsupported(node, "native threads.spawn cannot safely transfer this list element type")
            data = "null"
            argument_list = None
            values = []
            if typed_dispatch:
                source_types = []
                if literal_arguments:
                    if len(argument_nodes) != len(signature):
                        self._unsupported(node, "native threads.spawn argument count must match the candidate task declarations")
                    safe_nodes = (ast.NumberLiteral, ast.TextLiteral, ast.BooleanLiteral, ast.Identifier)
                    for argument in argument_nodes:
                        if not isinstance(argument, safe_nodes):
                            self._unsupported(node, "dynamic task names with different argument types require literal or variable arguments")
                        source_types.append(getattr(argument, "ty", None))
                else:
                    argument_list_type = getattr(task_arguments, "ty", None)
                    if getattr(argument_list_type, "kind", "") != "list":
                        self._unsupported(node, "native threads.spawn arguments must be a list")
                    source_types = [argument_list_type.element] * len(signature)
                    argument_list, _ = self._expr(task_arguments)
                mismatches = []
                for task in possible:
                    mismatch = next(
                        (
                            index for index, target_type in enumerate(task.param_types)
                            if source_types[index] is None
                            or source_types[index].name != target_type.name
                        ),
                        -1,
                    )
                    mismatches.append(mismatch)
                self._lower_thread_type_validator(
                    type_validator_name, possible, mismatches, source_types
                )
                name_value = self._eval(task_name, TEXT)
                if not literal_arguments:
                    self._call_runtime(
                        IR_VOID, "mutyx_thread_validate_arguments",
                        f"{IR_TEXT} {argument_list}", f"i64 {len(signature)}",
                        f"{IR_TEXT} {name_value}",
                    )
                self.fn.emit(f"call void @{type_validator_name}(ptr {name_value})")
                data_values = []
                for task, mismatch in zip(possible, mismatches):
                    if mismatch >= 0:
                        data_values.append("null")
                        continue
                    task_data = self._call_runtime("ptr", "mutyx_alloc", f"i64 {len(signature) * 8}")
                    for index, target_type in enumerate(task.param_types):
                        if literal_arguments:
                            value = self._eval(argument_nodes[index], target_type)
                        else:
                            boxed = self._call_runtime(
                                "i64", "mutyx_list_get",
                                f"{IR_TEXT} {argument_list}", f"i64 {index}",
                            )
                            source_type = source_types[index]
                            if source_type is DECIMAL:
                                value = self.fn.temp()
                                self.fn.emit(f"{value} = bitcast i64 {boxed} to double")
                            elif source_type is BOOLEAN:
                                value = self.fn.temp()
                                self.fn.emit(f"{value} = trunc i64 {boxed} to i1")
                            elif source_type.kind in ("text", "list", "struct"):
                                value = self.fn.temp()
                                self.fn.emit(f"{value} = inttoptr i64 {boxed} to ptr")
                            else:
                                value = boxed
                            value = self._coerce(value, source_type, target_type)
                        if target_type.kind in ("list", "struct"):
                            value = self._thread_clone_argument(value, target_type)
                        if target_type is DECIMAL:
                            raw = self.fn.temp()
                            self.fn.emit(f"{raw} = bitcast double {value} to i64")
                        elif target_type is BOOLEAN:
                            raw = self.fn.temp()
                            self.fn.emit(f"{raw} = zext i1 {value} to i64")
                        elif target_type.kind in ("text", "list", "struct"):
                            raw = self.fn.temp()
                            self.fn.emit(f"{raw} = ptrtoint ptr {value} to i64")
                        else:
                            raw = value
                        address = self.fn.temp()
                        self.fn.emit(f"{address} = getelementptr i64, ptr {task_data}, i64 {index}")
                        self.fn.emit(f"store i64 {raw}, ptr {address}, align 8")
                    data_values.append(task_data)
                data = self.fn.temp()
                data_args = ", ".join([f"ptr {name_value}"] + [f"ptr {value}" for value in data_values])
                self.fn.emit(f"{data} = call ptr @{data_selector_name}({data_args})")
            elif varying_arity:
                if literal_arguments:
                    if len(argument_nodes) > len(signature):
                        self._unsupported(node, "native threads.spawn arguments exceed every matching task declaration")
                    element_type = signature[0]
                    kind = _LIST_KINDS.get(getattr(element_type, "kind", ""))
                    if kind is None:
                        self._unsupported(node, "dynamic task argument lists require a supported shared argument type")
                    argument_list = self._call_runtime(
                        IR_TEXT, "mutyx_list_new",
                        f"i64 {len(argument_nodes)}", f"i64 {kind}",
                    )
                    for index, argument in enumerate(argument_nodes):
                        value = self._eval(argument, element_type)
                        self._call_runtime(
                            IR_VOID, "mutyx_list_set",
                            f"{IR_TEXT} {argument_list}", f"i64 {index}",
                            f"i64 {self._box_value(value, element_type)}",
                        )
                    argument_list_type = list_type(element_type)
                else:
                    argument_list, argument_list_type = self._expr(task_arguments)
                element = getattr(argument_list_type, "element", None)
                if getattr(argument_list_type, "kind", "") != "list" or any(
                    getattr(element, "name", None) != ty.name
                    for task in possible
                    for ty in task.param_types
                ):
                    self._unsupported(
                        node,
                        "dynamic task names with different arities require a list matching the shared argument type",
                    )
                name_value, _ = self._expr(task_name)
                expected = self.fn.temp()
                self.fn.emit(f"{expected} = call i64 @{arity_name}(ptr {name_value})")
                self._call_runtime(
                    IR_VOID, "mutyx_thread_validate_arguments",
                    f"{IR_TEXT} {argument_list}", f"i64 {expected}",
                    f"{IR_TEXT} {name_value}",
                )
                copied_arguments = self._thread_clone_argument(argument_list, argument_list_type)
                data = self._call_runtime(
                    IR_TEXT, "mutyx_list_data", f"{IR_TEXT} {copied_arguments}"
                )
            elif possible and not literal_arguments and not typed_dispatch:
                argument_list, _ = self._expr(task_arguments)
                self._call_runtime(
                    IR_VOID, "mutyx_thread_validate_arguments",
                    f"{IR_TEXT} {argument_list}", f"i64 {len(signature)}",
                    f"{IR_TEXT} {self.module.string_constant(possible[0].name)}",
                )
            elif possible and signature:
                values = [self._eval(argument, ty) for argument, ty in zip(argument_nodes, signature)]
            if possible and signature and not varying_arity and not typed_dispatch:
                data = self._call_runtime("ptr", "mutyx_alloc", f"i64 {len(signature) * 8}")
                for index, ty in enumerate(signature):
                    kind = getattr(ty, "kind", "")
                    if literal_arguments:
                        value = values[index]
                    else:
                        boxed = self._call_runtime(
                            "i64", "mutyx_list_get",
                            f"{IR_TEXT} {argument_list}", f"i64 {index}",
                        )
                        if kind == "decimal":
                            value = self.fn.temp()
                            self.fn.emit(f"{value} = bitcast i64 {boxed} to double")
                        elif kind == "boolean":
                            value = self.fn.temp()
                            self.fn.emit(f"{value} = trunc i64 {boxed} to i1")
                        elif kind in ("text", "list", "struct"):
                            value = self.fn.temp()
                            self.fn.emit(f"{value} = inttoptr i64 {boxed} to ptr")
                        else:
                            value = boxed
                    if kind in ("list", "struct"):
                        value = self._thread_clone_argument(value, ty)
                    if kind == "decimal":
                        raw = self.fn.temp()
                        self.fn.emit(f"{raw} = bitcast double {value} to i64")
                    elif kind == "boolean":
                        raw = self.fn.temp()
                        self.fn.emit(f"{raw} = zext i1 {value} to i64")
                    elif kind in ("text", "list", "struct"):
                        raw = self.fn.temp()
                        self.fn.emit(f"{raw} = ptrtoint ptr {value} to i64")
                    else:
                        raw = value
                    address = self.fn.temp()
                    self.fn.emit(f"{address} = getelementptr i64, ptr {data}, i64 {index}")
                    self.fn.emit(f"store i64 {raw}, ptr {address}, align 8")
            if isinstance(task_name, ast.TextLiteral):
                callback = f"ptr @mutyx_thread_entry_{possible[0].function_index}" if possible else "ptr null"
                name_value = self.module.string_constant(task_name.value)
            else:
                if varying_arity or typed_dispatch:
                    # The name was evaluated before argument marshalling so the
                    # selected task's arity could be checked synchronously.
                    pass
                else:
                    name_value = self._eval(task_name, TEXT)
                    selector_name = f"mutyx_thread_select_{len(self.module.functions)}"
                    self._lower_thread_selector(selector_name, possible)
                callback_value = self.fn.temp()
                self.fn.emit(f"{callback_value} = call ptr @{selector_name}(ptr {name_value})")
                callback = f"ptr {callback_value}"
            return self._call_runtime(
                "i64",
                "mutyx_thread_spawn",
                callback,
                f"ptr {data}",
                f"ptr {name_value}",
            ), NUMBER

        if qualified in ("threads.join_number", "threads.join_text", "threads.join_decimal", "threads.join_boolean"):
            handle = self._eval(node.args[0], NUMBER)
            if qualified == "threads.join_decimal":
                bits = self._call_runtime(
                    "i64", "mutyx_thread_join_decimal", f"i64 {handle}"
                )
                result = self.fn.temp()
                self.fn.emit(f"{result} = bitcast i64 {bits} to double")
                return result, DECIMAL
            expected = {
                "threads.join_number": 0,
                "threads.join_text": 2,
                "threads.join_boolean": 3,
            }[qualified]
            raw = self._call_runtime(
                "i64", "mutyx_thread_join_result",
                f"i64 {handle}", f"i64 {expected}",
            )
            if qualified == "threads.join_number":
                return raw, NUMBER
            if qualified == "threads.join_text":
                result = self.fn.temp()
                self.fn.emit(f"{result} = inttoptr i64 {raw} to ptr")
                return result, TEXT
            result = self.fn.temp()
            self.fn.emit(f"{result} = icmp ne i64 {raw}, 0")
            return result, BOOLEAN

        if qualified == "threads.wait":
            handle = self._eval(node.args[0], NUMBER)
            self._call_runtime("void", "mutyx_thread_wait", f"i64 {handle}")
            return "", VOID

        if qualified == "threads.done":
            handle = self._eval(node.args[0], NUMBER)
            raw = self._call_runtime("i64", "mutyx_thread_done", f"i64 {handle}")
            result = self.fn.temp()
            self.fn.emit(f"{result} = icmp ne i64 {raw}, 0")
            return result, BOOLEAN

        if qualified == "system.process_stdout":
            return self._call_runtime(IR_TEXT, "mutyx_process_stdout"), TEXT

        if qualified == "system.process_stderr":
            return self._call_runtime(IR_TEXT, "mutyx_process_stderr"), TEXT

        if qualified == "system.process_started":
            return self._runtime_boolean("mutyx_process_started"), BOOLEAN

        if qualified == "system.args":
            return self._call_runtime(IR_TEXT, "mutyx_args"), list_type(TEXT)

        if qualified == "system.exit":
            code = self._eval(node.args[0], NUMBER)
            self._call_runtime(IR_VOID, "mutyx_exit", f"{IR_NUMBER} {code}")
            return "", VOID

        if qualified == "system.is_console":
            raw = self._call_runtime("i32", "mutyx_is_console")
            flag = self.fn.temp()
            self.fn.emit(f"{flag} = icmp ne i32 {raw}, 0")
            return flag, BOOLEAN

        if qualified == "system.stdout_is_console":
            raw = self._call_runtime("i32", "mutyx_is_stdout_console")
            flag = self.fn.temp()
            self.fn.emit(f"{flag} = icmp ne i32 {raw}, 0")
            return flag, BOOLEAN

        if qualified in ("system.console_width", "system.console_height"):
            runtime = (
                "mutyx_console_width"
                if qualified == "system.console_width"
                else "mutyx_console_height"
            )
            raw = self._call_runtime("i32", runtime)
            widened = self.fn.temp()
            self.fn.emit(f"{widened} = sext i32 {raw} to i64")
            return widened, NUMBER

        if qualified in ("math.floor", "math.ceil", "math.round"):
            value, _ = self._expr(node.args[0])
            result = self._call_runtime(
                "i64", f"mutyx_{qualified.split('.')[1]}", f"{IR_DECIMAL} {value}"
            )
            return result, NUMBER

        if qualified == "math.float_bits":
            value = self._eval(node.args[0], DECIMAL)
            return self._call_runtime("i64", "mutyx_float_bits", f"{IR_DECIMAL} {value}"), NUMBER

        if qualified == "math.bits_float":
            value = self._eval(node.args[0], NUMBER)
            return self._call_runtime(IR_DECIMAL, "mutyx_bits_float", f"{IR_NUMBER} {value}"), DECIMAL

        if qualified == "math.sqrt":
            value, _ = self._expr(node.args[0])
            self._guard_negative_decimal(value)
            self.module.declare(IR_DECIMAL, "llvm.sqrt.f64", [IR_DECIMAL])
            result = self.fn.temp()
            self.fn.emit(
                f"{result} = call double @llvm.sqrt.f64(double {value})"
            )
            return result, DECIMAL

        if qualified == "math.pow":
            base = self._eval(node.args[0], DECIMAL)
            exponent = self._eval(node.args[1], DECIMAL)
            return (
                self._call_runtime(
                    IR_DECIMAL,
                    "mutyx_pow",
                    f"{IR_DECIMAL} {base}",
                    f"{IR_DECIMAL} {exponent}",
                ),
                DECIMAL,
            )

        if qualified == "random.seed":
            seed = self._eval(node.args[0], NUMBER)
            self._call_runtime(IR_VOID, "mutyx_random_seed", f"{IR_NUMBER} {seed}")
            return "", VOID

        if qualified == "random.int":
            low = self._eval(node.args[0], NUMBER)
            high = self._eval(node.args[1], NUMBER)
            return (
                self._call_runtime(
                    "i64", "mutyx_random_int", f"{IR_NUMBER} {low}", f"{IR_NUMBER} {high}"
                ),
                NUMBER,
            )

        if qualified == "random.decimal":
            return self._call_runtime(IR_DECIMAL, "mutyx_random_decimal"), DECIMAL

        if qualified == "random.bool":
            return self._runtime_boolean("mutyx_random_bool"), BOOLEAN

        if qualified == "text.split":
            text = self._eval(node.args[0], TEXT)
            separator = self._eval(node.args[1], TEXT)
            return (
                self._call_runtime(
                    IR_TEXT,
                    "mutyx_text_split",
                    f"{IR_TEXT} {text}",
                    f"{IR_TEXT} {separator}",
                ),
                list_type(TEXT),
            )

        if qualified == "collections.join":
            values, _ = self._expr(node.args[0])
            separator = self._eval(node.args[1], TEXT)
            return (
                self._call_runtime(
                    IR_TEXT,
                    "mutyx_list_join",
                    f"{IR_TEXT} {values}",
                    f"{IR_TEXT} {separator}",
                ),
                TEXT,
            )

        if qualified == "math.abs":
            value, _ = self._expr(node.args[0])
            self.module.declare("i64", "llvm.abs.i64", ["i64", "i1"])
            result = self.fn.temp()
            self.fn.emit(f"{result} = call i64 @llvm.abs.i64(i64 {value}, i1 false)")
            return result, NUMBER

        if qualified in ("math.min", "math.max"):
            left, _ = self._expr(node.args[0])
            right, _ = self._expr(node.args[1])
            intrinsic = "smin" if qualified == "math.min" else "smax"
            self.module.declare("i64", f"llvm.{intrinsic}.i64", ["i64", "i64"])
            result = self.fn.temp()
            self.fn.emit(
                f"{result} = call i64 @llvm.{intrinsic}.i64(i64 {left}, i64 {right})"
            )
            return result, NUMBER

        if qualified == "math.pi":
            return _f64_literal(3.141592653589793), DECIMAL

        raise UnsupportedFeature(
            MTX_NATIVE_UNSUPPORTED,
            f"'{qualified}' is not implemented in the LLVM back end yet.",
            line=node.line,
            column=node.column,
            suggestion=(
                "Supported builtins: " + ", ".join(SUPPORTED_BUILTINS) + ". "
                "Managed mode (`mutyx run`) supports the whole standard library."
            ),
        )

    # -- helpers -------------------------------------------------------
    def _lower_thread_selector(self, name: str, tasks) -> None:
        selector = self.module.function(name, "ptr", [(IR_TEXT, "%name")])
        selector.emit("%locals = alloca [1 x i64], align 8")
        selected = "null"
        for task in tasks:
            literal = self.module.string_constant(task.name)
            compared = selector.temp()
            matched = selector.temp()
            previous = selected
            selected = selector.temp()
            selector.emit(f"{compared} = call i64 @mutyx_text_cmp(ptr %name, ptr {literal})")
            selector.emit(f"{matched} = icmp eq i64 {compared}, 0")
            selector.emit(
                f"{selected} = select i1 {matched}, ptr @mutyx_thread_entry_{task.function_index}, ptr {previous}"
            )
        selector.terminate(f"ret ptr {selected}")

    def _lower_thread_arity_selector(self, name: str, tasks) -> None:
        selector = self.module.function(name, "i64", [(IR_TEXT, "%name")])
        selector.emit("%locals = alloca [1 x i64], align 8")
        selected = "-1"
        for task in tasks:
            literal = self.module.string_constant(task.name)
            compared = selector.temp()
            matched = selector.temp()
            previous = selected
            selected = selector.temp()
            selector.emit(f"{compared} = call i64 @mutyx_text_cmp(ptr %name, ptr {literal})")
            selector.emit(f"{matched} = icmp eq i64 {compared}, 0")
            selector.emit(
                f"{selected} = select i1 {matched}, i64 {len(task.param_types)}, i64 {previous}"
            )
        selector.terminate(f"ret i64 {selected}")

    def _lower_thread_data_selector(self, name: str, tasks) -> None:
        parameters = [(IR_TEXT, "%name")]
        parameters.extend((IR_TEXT, f"%data{index}") for index in range(len(tasks)))
        selector = self.module.function(name, IR_TEXT, parameters)
        selector.emit("%locals = alloca [1 x i64], align 8")
        selected = "null"
        for index, task in enumerate(tasks):
            literal = self.module.string_constant(task.name)
            compared = selector.temp()
            matched = selector.temp()
            previous = selected
            selected = selector.temp()
            selector.emit(f"{compared} = call i64 @mutyx_text_cmp(ptr %name, ptr {literal})")
            selector.emit(f"{matched} = icmp eq i64 {compared}, 0")
            selector.emit(f"{selected} = select i1 {matched}, ptr %data{index}, ptr {previous}")
        selector.terminate(f"ret ptr {selected}")

    def _lower_thread_type_validator(self, name: str, tasks, mismatches, source_types) -> None:
        validator = self.module.function(name, IR_VOID, [(IR_TEXT, "%name")])
        validator.emit("%locals = alloca [1 x i64], align 8")
        check_block = validator.entry
        for index, task in enumerate(tasks):
            validator.start(check_block)
            literal = self.module.string_constant(task.name)
            compared = validator.temp()
            matched = validator.temp()
            validator.emit(f"{compared} = call i64 @mutyx_text_cmp(ptr %name, ptr {literal})")
            validator.emit(f"{matched} = icmp eq i64 {compared}, 0")
            task_block = validator.new_block(f"task{index}")
            next_check = validator.new_block("check")
            validator.terminate(
                f"br i1 {matched}, label %{task_block.label}, label %{next_check.label}"
            )
            validator.start(task_block)
            mismatch = mismatches[index]
            if mismatch >= 0:
                expected = task.param_types[mismatch]
                actual = source_types[mismatch]
                validator.emit(
                    "call void @mutyx_thread_argument_type_fail("
                    f"ptr %name, i64 {mismatch}, "
                    f"ptr {self.module.string_constant(expected.name)}, "
                    f"ptr {self.module.string_constant(actual.name if actual is not None else 'Any')})"
                )
                validator.terminate("unreachable")
            else:
                validator.terminate("ret void")
            check_block = next_check
        validator.start(check_block)
        validator.terminate("ret void")

    def _to_text(self, value: str, ty: Type) -> str:
        if ty is TEXT:
            return value
        if ty is NUMBER:
            return self._call_runtime(
                IR_TEXT, "mutyx_i64_to_text", f"i64 {value}"
            )
        if ty is DECIMAL:
            return self._call_runtime(
                IR_TEXT, "mutyx_f64_to_text", f"double {value}"
            )
        if ty is BOOLEAN:
            widened = self.fn.temp()
            self.fn.emit(f"{widened} = zext i1 {value} to i32")
            return self._call_runtime(
                IR_TEXT, "mutyx_bool_to_text", f"i32 {widened}"
            )
        if getattr(ty, "kind", "") == "list":
            if getattr(getattr(ty, "element", None), "kind", "") == "struct":
                formatter = self._ensure_struct_formatter(ty.element.name)
                return self._call_runtime(
                    IR_TEXT, "mutyx_list_struct_to_text",
                    f"{IR_TEXT} {value}", f"{IR_TEXT} @{formatter}",
                )
            return self._call_runtime(
                IR_TEXT, "mutyx_list_to_text", f"{IR_TEXT} {value}"
            )
        if getattr(ty, "kind", "") == "struct":
            formatter = self._ensure_struct_formatter(ty.name)
            result = self.fn.temp()
            self.fn.emit(f"{result} = call ptr @{formatter}(ptr {value})")
            return result
        if ty is ERROR:  # pragma: no cover - poisoned expressions
            return self.module.string_constant("")
        raise UnsupportedFeature(
            MTX_NATIVE_UNSUPPORTED,
            f"Cannot convert {ty} to Text natively.",
        )

    def _ensure_struct_formatter(self, name: str) -> str:
        structures = self.analysis.structures
        names = list(structures)
        helper_name = f"mutyx_struct_format_{names.index(name)}"
        if name in self.struct_formatters:
            return helper_name
        self.struct_formatters.add(name)
        info = structures[name]
        helper = self.module.function(helper_name, IR_TEXT, [(IR_TEXT, "%source")])
        helper.emit("%locals = alloca [1 x i64], align 8")
        rendered = self.module.string_constant(info.name + "(")
        for index, (field_name, field_type) in enumerate(info.fields):
            if index:
                rendered = self._helper_concat(helper, rendered, self.module.string_constant(", "))
            label = self.module.string_constant(field_name + "=")
            rendered = self._helper_concat(helper, rendered, label)
            address = helper.temp()
            raw = helper.temp()
            helper.emit(f"{address} = getelementptr i64, ptr %source, i64 {index}")
            helper.emit(f"{raw} = load i64, ptr {address}, align 8")
            kind = getattr(field_type, "kind", "")
            if kind == "number":
                field_value = helper.temp()
                helper.emit(f"{field_value} = call ptr @mutyx_i64_to_text(i64 {raw})")
            elif kind == "decimal":
                decimal = helper.temp()
                field_value = helper.temp()
                helper.emit(f"{decimal} = bitcast i64 {raw} to double")
                helper.emit(f"{field_value} = call ptr @mutyx_f64_to_text(double {decimal})")
            elif kind == "boolean":
                boolean = helper.temp()
                widened = helper.temp()
                field_value = helper.temp()
                helper.emit(f"{boolean} = icmp ne i64 {raw}, 0")
                helper.emit(f"{widened} = zext i1 {boolean} to i32")
                helper.emit(f"{field_value} = call ptr @mutyx_bool_to_text(i32 {widened})")
            elif kind == "text":
                pointer = helper.temp()
                field_value = helper.temp()
                helper.emit(f"{pointer} = inttoptr i64 {raw} to ptr")
                helper.emit(f"{field_value} = call ptr @mutyx_text_quote(ptr {pointer})")
            elif kind == "list":
                pointer = helper.temp()
                field_value = helper.temp()
                helper.emit(f"{pointer} = inttoptr i64 {raw} to ptr")
                if getattr(getattr(field_type, "element", None), "kind", "") == "struct":
                    nested = self._ensure_struct_formatter(field_type.element.name)
                    helper.emit(f"{field_value} = call ptr @mutyx_list_struct_to_text(ptr {pointer}, ptr @{nested})")
                else:
                    helper.emit(f"{field_value} = call ptr @mutyx_list_to_text(ptr {pointer})")
            elif kind == "struct":
                pointer = helper.temp()
                field_value = helper.temp()
                nested = self._ensure_struct_formatter(field_type.name)
                helper.emit(f"{pointer} = inttoptr i64 {raw} to ptr")
                helper.emit(f"{field_value} = call ptr @{nested}(ptr {pointer})")
            else:
                field_value = self.module.string_constant("")
            # The field label was appended before loading so the generated
            # result preserves declaration order and the managed formatter.
            rendered = self._helper_concat(helper, rendered, field_value)
        rendered = self._helper_concat(helper, rendered, self.module.string_constant(")"))
        helper.terminate(f"ret ptr {rendered}")
        return helper_name

    @staticmethod
    def _helper_concat(helper, left: str, right: str) -> str:
        result = helper.temp()
        helper.emit(f"{result} = call ptr @mutyx_text_concat(ptr {left}, ptr {right})")
        return result

    def _print(self, value: str, ty: Type, newline: bool = True) -> None:
        if ty is NUMBER:
            self._call_runtime(IR_VOID, "mutyx_print_i64", f"i64 {value}")
            return
        if ty is DECIMAL:
            self._call_runtime(IR_VOID, "mutyx_print_f64", f"double {value}")
            return
        if ty is BOOLEAN:
            widened = self.fn.temp()
            self.fn.emit(f"{widened} = zext i1 {value} to i32")
            self._call_runtime(IR_VOID, "mutyx_print_bool", f"i32 {widened}")
            return
        if ty is TEXT:
            self._call_runtime(IR_VOID, "mutyx_print_text", f"{IR_TEXT} {value}")
            return
        if getattr(ty, "kind", "") == "list":
            if getattr(ty.element, "kind", "") == "struct":
                self._call_runtime(
                    IR_VOID, "mutyx_print_text",
                    f"{IR_TEXT} {self._to_text(value, ty)}",
                )
                return
            self._call_runtime(
                IR_VOID, "mutyx_print_list", f"{IR_TEXT} {value}"
            )
            return
        if getattr(ty, "kind", "") == "struct":
            self._call_runtime(
                IR_VOID, "mutyx_print_text",
                f"{IR_TEXT} {self._to_text(value, ty)}",
            )
            return
        self._unsupported(
            None,
            f"display of {ty} is not implemented in the LLVM back end.",
        )


def generate_module(
    analysis: AnalysisResult,
    file: str = "<source>",
    triple: str = "x86_64-unknown-linux-gnu",
) -> str:
    """Lower *analysis* to LLVM IR text for the given target triple."""
    module = Module(file, triple)
    return LLVMLowerer(analysis, module, file).lower().render()
