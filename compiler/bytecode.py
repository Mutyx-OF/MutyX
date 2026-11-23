"""The MutyX bytecode format (``.mtyxc``).

Layout
------
::

    Header (40 bytes, little endian)
      magic            4 bytes  b"MTXC"
      format major     u16      1
      format minor     u16      1
      runtime major    u16      1
      runtime minor    u16      1
      flags            u32      0
      constant count   u32
      function count   u32
      entry function   u32
      code size        u32
      metadata size    u32
      debug size       u32
    Constant pool     constant count entries
      tag u8: 1=i64, 2=f64, 3=Text (u32 length + UTF-8), 4=Boolean (u8)
    Function table    function count entries
      name u16 length + UTF-8, kind u8 (0 script, 1 task), arity u16,
      arity × type code u8, return type code u8, code offset u32,
      code length u32, max locals u16, max stack u16
    Code              code size bytes
    Metadata          metadata size bytes (canonical JSON)
    Debug lines       debug size bytes (canonical JSON: {"lines": [[off,line]]})
    Checksum          u32 CRC-32 of every preceding byte
    Trailer           4 bytes b"MTXE"

Type codes: 1 Number, 2 Decimal, 3 Text, 4 Boolean, 5 Void, 6 Any.

The format is versioned twice: ``format`` changes when the encoding changes,
``runtime`` changes when the semantics/required runtime changes.  The loader
rejects unknown majors, truncation, bad checksums, unknown opcodes, bad
constant/local/function references, invalid jump targets, stack underflow and
functions that do not terminate.
"""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass, field

from stdlib import registry as stdlib_registry

from .diagnostics import (
    MTX_BAD_CONSTANT,
    MTX_BAD_CONSTANT_REF,
    MTX_BAD_ENTRY,
    MTX_BAD_FUNCTION_REF,
    MTX_BAD_INSTRUCTION,
    MTX_BAD_JUMP,
    MTX_BAD_LOCAL,
    MTX_BAD_MAGIC,
    MTX_BAD_METADATA,
    MTX_CHECKSUM_MISMATCH,
    MTX_TRUNCATED_BYTECODE,
    MTX_UNSUPPORTED_VERSION,
)
from runtime.instructions import (
    OPERAND_FORMATS,
    STACK_EFFECTS,
    Op,
    operand_size,
)

MAGIC = b"MTXC"
TRAILER = b"MTXE"
FORMAT_VERSION = (1, 1)
RUNTIME_VERSION = (1, 1)
FLAGS = 0

HEADER = struct.Struct("<4sHHHHIIIIIII")
HEADER_SIZE = HEADER.size  # 40
TRAILER_SIZE = 8  # u32 checksum + 4-byte trailer magic

TYPE_CODES: dict[str, int] = {
    "Number": 1,
    "Decimal": 2,
    "Text": 3,
    "Boolean": 4,
    "Void": 5,
    "Any": 6,
}

#: Compound types use dedicated codes in the function table; their detailed
#: names are stored in the metadata ``functions`` list so tools keep fidelity.
COMPOUND_LIST_CODE = 7
COMPOUND_STRUCT_CODE = 8
CODE_TYPE_NAMES: dict[int, str] = {
    **{v: k for k, v in TYPE_CODES.items()},
    COMPOUND_LIST_CODE: "List",
    COMPOUND_STRUCT_CODE: "Struct",
}

FUNCTION_KIND_SCRIPT = 0
FUNCTION_KIND_TASK = 1

_JUMP_OPS = (Op.JUMP, Op.JUMP_IF_FALSE, Op.JUMP_IF_TRUE)


class BytecodeFormatError(Exception):
    """A structurally invalid or unverifiable ``.mtyxc`` image."""

    def __init__(self, code: str, message: str, suggestion: str | None = None) -> None:
        self.code = code
        self.message = message
        self.suggestion = suggestion
        super().__init__(f"{code}: {message}")


# --------------------------------------------------------------------------
# Encoding helpers
# --------------------------------------------------------------------------


def _encode_constant(value: object) -> bytes:
    if isinstance(value, bool):
        return b"\x04" + (b"\x01" if value else b"\x00")
    if isinstance(value, int):
        if not (-(2**63) <= value < 2**63):
            raise BytecodeFormatError(
                MTX_BAD_CONSTANT,
                "Number constant does not fit in a signed 64-bit integer.",
                suggestion="MutyX Numbers are 64-bit; split the value or use a Decimal.",
            )
        return b"\x01" + struct.pack("<q", value)
    if isinstance(value, float):
        return b"\x02" + struct.pack("<d", value)
    if isinstance(value, str):
        data = value.encode("utf-8")
        return b"\x03" + struct.pack("<I", len(data)) + data
    raise BytecodeFormatError(
        MTX_BAD_CONSTANT,
        f"Unsupported constant type '{type(value).__name__}'.",
    )


def _encode_type(name: str) -> int:
    if name in TYPE_CODES:
        return TYPE_CODES[name]
    if name.endswith("[]"):
        return COMPOUND_LIST_CODE
    if name:
        return COMPOUND_STRUCT_CODE
    raise BytecodeFormatError(
        MTX_BAD_METADATA,
        "Empty type name cannot be stored in bytecode.",
    )


class _Reader:
    def __init__(self, data: bytes, start: int = 0, end: int | None = None) -> None:
        self.data = data
        self.pos = start
        self.end = len(data) if end is None else end

    def take(self, size: int, what: str = "data") -> bytes:
        if size < 0 or self.pos + size > self.end:
            raise BytecodeFormatError(
                MTX_TRUNCATED_BYTECODE,
                f"Unexpected end of file while reading {what}.",
                suggestion="The .mtyxc file is truncated or not a MutyX image.",
            )
        chunk = self.data[self.pos : self.pos + size]
        self.pos += size
        return chunk

    def u8(self, what: str = "byte") -> int:
        return self.take(1, what)[0]

    def u16(self, what: str = "u16") -> int:
        return struct.unpack("<H", self.take(2, what))[0]

    def u32(self, what: str = "u32") -> int:
        return struct.unpack("<I", self.take(4, what))[0]

    def text(self, what: str = "text") -> str:
        length = self.u32(what + " length")
        raw = self.take(length, what)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise BytecodeFormatError(
                MTX_BAD_METADATA,
                f"Invalid UTF-8 in {what}.",
            ) from None

    def constant(self) -> object:
        tag = self.u8("constant tag")
        if tag == 1:
            return struct.unpack("<q", self.take(8, "Number constant"))[0]
        if tag == 2:
            return struct.unpack("<d", self.take(8, "Decimal constant"))[0]
        if tag == 3:
            return self.text("Text constant")
        if tag == 4:
            flag = self.u8("Boolean constant")
            if flag not in (0, 1):
                raise BytecodeFormatError(
                    MTX_BAD_CONSTANT, "Boolean constant must be 0 or 1."
                )
            return bool(flag)
        raise BytecodeFormatError(
            MTX_BAD_CONSTANT, f"Unknown constant tag {tag}."
        )

    def function(self) -> "FunctionInfo":
        name_length = self.u16("function name length")
        raw_name = self.take(name_length, "function name")
        try:
            name = raw_name.decode("utf-8")
        except UnicodeDecodeError:
            raise BytecodeFormatError(
                MTX_BAD_FUNCTION_REF, "Invalid UTF-8 in a function name."
            ) from None
        kind = self.u8("function kind")
        arity = self.u16("function arity")
        params = []
        for _ in range(arity):
            code = self.u8("parameter type")
            if code not in CODE_TYPE_NAMES:
                raise BytecodeFormatError(
                    MTX_BAD_METADATA,
                    f"Unknown parameter type code {code} in function '{name}'.",
                )
            params.append(CODE_TYPE_NAMES[code])
        return_code = self.u8("return type")
        if return_code not in CODE_TYPE_NAMES:
            raise BytecodeFormatError(
                MTX_BAD_METADATA,
                f"Unknown return type code {return_code} in function '{name}'.",
            )
        return FunctionInfo(
            name=name,
            kind=kind,
            param_types=params,
            return_type=CODE_TYPE_NAMES[return_code],
            code_offset=self.u32("code offset"),
            code_length=self.u32("code length"),
            max_locals=self.u16("max locals"),
            max_stack=self.u16("max stack"),
        )


def _encode_function(function: "FunctionInfo") -> bytes:
    name = function.name.encode("utf-8")
    if len(name) > 0xFFFF:
        raise BytecodeFormatError(MTX_BAD_FUNCTION_REF, "Function name is too long.")
    params = bytes(_encode_type(t) for t in function.param_types)
    return (
        struct.pack("<H", len(name))
        + name
        + struct.pack(
            "<BH",
            function.kind,
            len(function.param_types),
        )
        + params
        + struct.pack(
            "<BIIHH",
            _encode_type(function.return_type),
            function.code_offset,
            function.code_length,
            function.max_locals,
            function.max_stack,
        )
    )


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass
class FunctionInfo:
    name: str
    kind: int
    param_types: list[str]
    return_type: str
    code_offset: int
    code_length: int
    max_locals: int
    max_stack: int

    @property
    def arity(self) -> int:
        return len(self.param_types)

    @property
    def code_end(self) -> int:
        return self.code_offset + self.code_length


@dataclass
class BytecodeProgram:
    constants: list = field(default_factory=list)
    functions: list[FunctionInfo] = field(default_factory=list)
    code: bytes = b""
    entry: int = 0
    metadata: dict = field(default_factory=dict)
    debug_lines: list[tuple[int, int]] = field(default_factory=list)
    format_version: tuple[int, int] = FORMAT_VERSION
    runtime_version: tuple[int, int] = RUNTIME_VERSION
    flags: int = FLAGS

    # -- serialization -------------------------------------------------
    def to_bytes(self) -> bytes:
        constants_blob = b"".join(_encode_constant(value) for value in self.constants)
        functions_blob = b"".join(_encode_function(function) for function in self.functions)
        metadata_blob = json.dumps(
            self.metadata, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        debug_blob = json.dumps(
            {"lines": [[offset, line] for offset, line in self.debug_lines]},
            separators=(",", ":"),
        ).encode("utf-8")
        header = HEADER.pack(
            MAGIC,
            self.format_version[0],
            self.format_version[1],
            self.runtime_version[0],
            self.runtime_version[1],
            self.flags,
            len(self.constants),
            len(self.functions),
            self.entry,
            len(self.code),
            len(metadata_blob),
            len(debug_blob),
        )
        body = header + constants_blob + functions_blob + self.code + metadata_blob + debug_blob
        checksum = zlib.crc32(body) & 0xFFFFFFFF
        return body + struct.pack("<I", checksum) + TRAILER

    @classmethod
    def from_bytes(cls, data: bytes) -> "BytecodeProgram":
        if len(data) < HEADER_SIZE + TRAILER_SIZE:
            raise BytecodeFormatError(
                MTX_TRUNCATED_BYTECODE,
                "File is too short to be a MutyX bytecode image.",
                suggestion="Rebuild the program with 'mutyx build'.",
            )
        if data[:4] != MAGIC:
            raise BytecodeFormatError(
                MTX_BAD_MAGIC,
                "Not a MutyX bytecode file (bad magic signature).",
                suggestion="MutyX executes .mtyxc files produced by 'mutyx build'.",
            )
        if data[-4:] != TRAILER:
            raise BytecodeFormatError(
                MTX_TRUNCATED_BYTECODE,
                "Missing MutyX bytecode trailer.",
                suggestion="The file is incomplete; rebuild it.",
            )
        body = data[:-TRAILER_SIZE]
        stored_checksum = struct.unpack_from("<I", data, len(data) - TRAILER_SIZE)[0]
        if zlib.crc32(body) & 0xFFFFFFFF != stored_checksum:
            raise BytecodeFormatError(
                MTX_CHECKSUM_MISMATCH,
                "Bytecode checksum mismatch: the file is corrupted.",
                suggestion="Rebuild the program from source.",
            )

        (
            magic,
            format_major,
            format_minor,
            runtime_major,
            runtime_minor,
            flags,
            constant_count,
            function_count,
            entry,
            code_size,
            metadata_size,
            debug_size,
        ) = HEADER.unpack_from(data, 0)
        del magic

        if format_major != FORMAT_VERSION[0]:
            raise BytecodeFormatError(
                MTX_UNSUPPORTED_VERSION,
                f"Unsupported bytecode format version {format_major}.{format_minor}; "
                f"this runtime supports {FORMAT_VERSION[0]}.x.",
                suggestion="Rebuild the program with the current compiler.",
            )
        if runtime_major != RUNTIME_VERSION[0]:
            raise BytecodeFormatError(
                MTX_UNSUPPORTED_VERSION,
                f"Program requires MutyX runtime {runtime_major}.{runtime_minor}; "
                f"this runtime is {RUNTIME_VERSION[0]}.{RUNTIME_VERSION[1]}.",
                suggestion="Upgrade the MutyX runtime, or rebuild the program.",
            )

        reader = _Reader(data, HEADER_SIZE, len(body))
        constants = [reader.constant() for _ in range(constant_count)]
        functions = [reader.function() for _ in range(function_count)]
        code = reader.take(code_size, "code section")
        metadata_raw = reader.take(metadata_size, "metadata section")
        debug_raw = reader.take(debug_size, "debug section")
        if reader.pos != len(body):
            raise BytecodeFormatError(
                MTX_BAD_METADATA,
                "Unexpected trailing bytes after the debug section.",
            )

        try:
            metadata = json.loads(metadata_raw.decode("utf-8")) if metadata_raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BytecodeFormatError(
                MTX_BAD_METADATA, "Metadata section is not valid JSON."
            ) from None
        if not isinstance(metadata, dict):
            raise BytecodeFormatError(MTX_BAD_METADATA, "Metadata must be an object.")

        try:
            debug = json.loads(debug_raw.decode("utf-8")) if debug_raw else {"lines": []}
            raw_lines = debug.get("lines", []) if isinstance(debug, dict) else []
            debug_lines = [(int(offset), int(line)) for offset, line in raw_lines]
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
            raise BytecodeFormatError(
                MTX_BAD_METADATA, "Debug section is not valid JSON."
            ) from None

        _restore_function_types(functions, metadata)

        return cls(
            constants=constants,
            functions=functions,
            code=code,
            entry=entry,
            metadata=metadata,
            debug_lines=debug_lines,
            format_version=(format_major, format_minor),
            runtime_version=(runtime_major, runtime_minor),
            flags=flags,
        )

    @classmethod
    def read(cls, path: str) -> "BytecodeProgram":
        with open(path, "rb") as handle:
            return cls.from_bytes(handle.read())

    def write(self, path: str) -> None:
        with open(path, "wb") as handle:
            handle.write(self.to_bytes())

    # -- inspection ----------------------------------------------------
    def instructions(self, function_index: int):
        function = self.functions[function_index]
        return decode_instructions(self.code, function.code_offset, function.code_end)

    def line_for_offset(self, offset: int) -> int:
        line = 0
        for debug_offset, debug_line in self.debug_lines:
            if debug_offset <= offset:
                line = debug_line
            else:
                break
        return line

    def disassemble(self, function_index: int | None = None) -> str:
        builtins = self.metadata.get("builtins", [])
        rows: list[str] = []
        for index, function in enumerate(self.functions):
            if function_index is not None and index != function_index:
                continue
            kind = "script" if function.kind == FUNCTION_KIND_SCRIPT else "task"
            rows.append(
                f"function #{index} {function.name} "
                f"({kind}, arity={function.arity}, returns={function.return_type}, "
                f"locals={function.max_locals}, stack={function.max_stack})"
            )
            for offset, op, operands in self.instructions(index):
                rows.append(
                    f"  {offset:04d}  {op.name:<14} "
                    f"{self._render_operands(op, operands, builtins):<28} "
                    f"; line {self.line_for_offset(offset)}"
                )
        return "\n".join(rows)

    def _render_operands(self, op: Op, operands: tuple, builtins: list) -> str:
        if op is Op.CONST:
            index = operands[0]
            value = self.constants[index] if index < len(self.constants) else "<bad>"
            return f"const[{index}] = {value!r}"
        if op in (Op.LOAD, Op.STORE):
            return f"slot {operands[0]}"
        if op in _JUMP_OPS:
            return f"to {operands[0]:04d}"
        if op is Op.CALL:
            return f"fn#{operands[0]} argc={operands[1]}"
        if op is Op.CALL_BUILTIN:
            index = operands[0]
            name = builtins[index] if index < len(builtins) else "<bad>"
            return f"{name} argc={operands[1]}"
        if op is Op.DISPLAY:
            return f"type {CODE_TYPE_NAMES.get(operands[0], '?')}"
        if op is Op.CONVERT:
            return f"to {CODE_TYPE_NAMES.get(operands[0], '?')}"
        if op is Op.NEW_LIST:
            return f"count {operands[0]}"
        if op is Op.NEW_STRUCT:
            structs = self.metadata.get("structs", [])
            index = operands[0]
            name = (
                structs[index].get("name", "?")
                if isinstance(structs, list) and index < len(structs)
                else "?"
            )
            return f"structure {name}"
        if op in (Op.GETFIELD, Op.SETFIELD):
            return f"field {operands[0]}"
        if op is Op.LEN:
            return "list length"
        return ", ".join(str(operand) for operand in operands)

    # -- verification --------------------------------------------------
    def validate(self) -> None:
        """Verify the image; raise :class:`BytecodeFormatError` on the first fault."""
        if not self.functions:
            raise BytecodeFormatError(
                MTX_BAD_ENTRY, "Program contains no functions."
            )
        if not (0 <= self.entry < len(self.functions)):
            raise BytecodeFormatError(
                MTX_BAD_ENTRY,
                f"Entry function index {self.entry} is out of range.",
            )

        builtins = self.metadata.get("builtins", [])
        if not isinstance(builtins, list):
            raise BytecodeFormatError(
                MTX_BAD_METADATA, "Metadata field 'builtins' must be a list."
            )
        for name in builtins:
            if not isinstance(name, str) or stdlib_registry.get_builtin(name) is None:
                raise BytecodeFormatError(
                    MTX_BAD_METADATA,
                    f"Program requires unknown standard library function {name!r}.",
                    suggestion="Rebuild with a matching MutyX runtime.",
                )

        structs = self.metadata.get("structs", [])
        if not isinstance(structs, list):
            raise BytecodeFormatError(
                MTX_BAD_METADATA, "Metadata field 'structs' must be a list."
            )
        for entry in structs:
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get("name"), str)
                or not isinstance(entry.get("fields"), list)
            ):
                raise BytecodeFormatError(
                    MTX_BAD_METADATA, "Invalid structure layout in metadata."
                )
            for field_entry in entry["fields"]:
                if (
                    not isinstance(field_entry, list)
                    or len(field_entry) != 2
                    or not all(isinstance(item, str) for item in field_entry)
                ):
                    raise BytecodeFormatError(
                        MTX_BAD_METADATA, "Invalid field layout in metadata."
                    )

        ranges: list[tuple[int, int, int]] = []
        for index, function in enumerate(self.functions):
            if not function.name:
                raise BytecodeFormatError(
                    MTX_BAD_FUNCTION_REF, f"Function #{index} has an empty name."
                )
            if function.kind not in (FUNCTION_KIND_SCRIPT, FUNCTION_KIND_TASK):
                raise BytecodeFormatError(
                    MTX_BAD_FUNCTION_REF,
                    f"Function '{function.name}' has unknown kind {function.kind}.",
                )
            if function.code_length <= 0:
                raise BytecodeFormatError(
                    MTX_BAD_INSTRUCTION,
                    f"Function '{function.name}' has no code.",
                )
            if function.code_offset < 0 or function.code_end > len(self.code):
                raise BytecodeFormatError(
                    MTX_BAD_INSTRUCTION,
                    f"Function '{function.name}' points outside the code section.",
                )
            ranges.append((function.code_offset, function.code_end, index))
            if not _valid_type_name(function.return_type, structs):
                raise BytecodeFormatError(
                    MTX_BAD_METADATA,
                    f"Function '{function.name}' has an invalid return type.",
                )

        ranges.sort()
        for (_, end, first), (start, _, second) in zip(ranges, ranges[1:]):
            if start < end:
                raise BytecodeFormatError(
                    MTX_BAD_INSTRUCTION,
                    f"Functions #{first} and #{second} overlap in the code section.",
                )

        for index, function in enumerate(self.functions):
            self._validate_function(index, function, builtins, structs)

    def _validate_function(
        self, index: int, function: FunctionInfo, builtins: list, structs: list
    ) -> None:
        instructions: dict[int, tuple[Op, tuple]] = {}
        for offset, op, operands in self.instructions(index):
            instructions[offset] = (op, operands)
        if not instructions:
            raise BytecodeFormatError(
                MTX_BAD_INSTRUCTION, f"Function '{function.name}' has no instructions."
            )

        jump_targets: list[int] = []
        for offset, (op, operands) in instructions.items():
            if op is Op.CONST:
                if operands[0] >= len(self.constants):
                    raise BytecodeFormatError(
                        MTX_BAD_CONSTANT_REF,
                        f"Invalid constant reference {operands[0]} at offset {offset} "
                        f"in '{function.name}'.",
                    )
            elif op in (Op.LOAD, Op.STORE):
                if operands[0] >= function.max_locals:
                    raise BytecodeFormatError(
                        MTX_BAD_LOCAL,
                        f"Local slot {operands[0]} is outside max_locals "
                        f"({function.max_locals}) at offset {offset} in '{function.name}'.",
                    )
            elif op is Op.CALL:
                callee_index, argc = operands
                if callee_index >= len(self.functions):
                    raise BytecodeFormatError(
                        MTX_BAD_FUNCTION_REF,
                        f"Invalid function reference {callee_index} at offset {offset}.",
                    )
                callee = self.functions[callee_index]
                if argc != callee.arity:
                    raise BytecodeFormatError(
                        MTX_BAD_FUNCTION_REF,
                        f"Call to '{callee.name}' passes {argc} argument(s) "
                        f"but it declares {callee.arity}.",
                    )
            elif op is Op.CALL_BUILTIN:
                builtin_index, argc = operands
                if builtin_index >= len(builtins):
                    raise BytecodeFormatError(
                        MTX_BAD_FUNCTION_REF,
                        f"Invalid builtin reference {builtin_index} at offset {offset}.",
                    )
                signature = stdlib_registry.get_builtin(builtins[builtin_index])
                if signature is None:
                    raise BytecodeFormatError(
                        MTX_BAD_METADATA,
                        f"Unknown standard library function {builtins[builtin_index]!r}.",
                    )
                if argc != len(signature.params):
                    raise BytecodeFormatError(
                        MTX_BAD_FUNCTION_REF,
                        f"Call to '{signature.qualified_name}' passes {argc} "
                        f"argument(s) but it declares {len(signature.params)}.",
                    )
            elif op is Op.DISPLAY:
                if operands[0] not in (1, 2, 3, 4, 6, 7, 8):
                    raise BytecodeFormatError(
                        MTX_BAD_INSTRUCTION,
                        f"Invalid display type code {operands[0]} at offset {offset}.",
                    )
            elif op is Op.CONVERT:
                if operands[0] not in (1, 2, 3, 4):
                    raise BytecodeFormatError(
                        MTX_BAD_INSTRUCTION,
                        f"Invalid conversion type code {operands[0]} at offset {offset}.",
                    )
            elif op is Op.NEW_STRUCT:
                if operands[0] >= len(structs):
                    raise BytecodeFormatError(
                        MTX_BAD_INSTRUCTION,
                        f"Invalid structure reference {operands[0]} at offset {offset}.",
                    )
            elif op in (Op.GETFIELD, Op.SETFIELD):
                max_fields = max(
                    (len(entry["fields"]) for entry in structs), default=0
                )
                if operands[0] >= max_fields:
                    raise BytecodeFormatError(
                        MTX_BAD_INSTRUCTION,
                        f"Invalid field index {operands[0]} at offset {offset}.",
                    )
            elif op in _JUMP_OPS:
                jump_targets.append(operands[0])

            if op not in STACK_EFFECTS and op not in (
                Op.CALL,
                Op.CALL_BUILTIN,
                Op.RET,
            ):
                raise BytecodeFormatError(
                    MTX_BAD_INSTRUCTION,
                    f"Unsupported opcode {op.name} at offset {offset}.",
                )

        for target in jump_targets:
            if target not in instructions:
                raise BytecodeFormatError(
                    MTX_BAD_JUMP,
                    f"Jump target {target} is not an instruction boundary "
                    f"in '{function.name}'.",
                )

        last_offset = max(instructions)
        if instructions[last_offset][0] not in (Op.RET, Op.HALT):
            raise BytecodeFormatError(
                MTX_BAD_INSTRUCTION,
                f"Function '{function.name}' does not end with RET or HALT.",
            )

        self._verify_stack(index, function, instructions, builtins, structs)

    def _effect(
        self,
        op: Op,
        operands: tuple,
        function: FunctionInfo,
        builtins: list,
        structs: list,
    ) -> tuple[int, int]:
        if op is Op.CALL:
            callee_index, argc = operands
            returns = self.functions[callee_index].return_type != "Void"
            return argc, 1 if returns else 0
        if op is Op.CALL_BUILTIN:
            builtin_index, argc = operands
            signature = stdlib_registry.get_builtin(builtins[builtin_index])
            assert signature is not None
            return argc, 0 if signature.returns == "Void" else 1
        if op is Op.RET:
            return (0 if function.return_type == "Void" else 1), 0
        if op is Op.NEW_LIST:
            return operands[0], 1
        if op is Op.NEW_STRUCT:
            entry = structs[operands[0]]
            return len(entry["fields"]), 1
        return STACK_EFFECTS[op]

    def _verify_stack(
        self,
        index: int,
        function: FunctionInfo,
        instructions: dict[int, tuple[Op, tuple]],
        builtins: list,
        structs: list,
    ) -> None:
        offsets = sorted(instructions)

        def next_offset(offset: int) -> int | None:
            position = offsets.index(offset)
            return offsets[position + 1] if position + 1 < len(offsets) else None

        depths: dict[int, int] = {function.code_offset: 0}
        worklist = [function.code_offset]
        while worklist:
            offset = worklist.pop()
            depth = depths[offset]
            op, operands = instructions[offset]
            pops, pushes = self._effect(op, operands, function, builtins, structs)
            if depth < pops:
                raise BytecodeFormatError(
                    MTX_BAD_INSTRUCTION,
                    f"Operand stack underflow at offset {offset} in "
                    f"'{function.name}' ({op.name} needs {pops}, {depth} available).",
                )
            new_depth = depth - pops + pushes
            if new_depth > function.max_stack:
                raise BytecodeFormatError(
                    MTX_BAD_INSTRUCTION,
                    f"Stack depth {new_depth} exceeds max_stack "
                    f"{function.max_stack} at offset {offset} in '{function.name}'.",
                )

            successors: list[int | None]
            if op is Op.JUMP:
                successors = [operands[0]]
            elif op in (Op.JUMP_IF_FALSE, Op.JUMP_IF_TRUE):
                successors = [operands[0], next_offset(offset)]
            elif op in (Op.RET, Op.HALT):
                successors = []
            else:
                successors = [next_offset(offset)]

            for successor in successors:
                if successor is None:
                    raise BytecodeFormatError(
                        MTX_BAD_JUMP,
                        f"Control flow falls off the end of '{function.name}' "
                        f"at offset {offset}.",
                    )
                if successor not in instructions:
                    raise BytecodeFormatError(
                        MTX_BAD_JUMP,
                        f"Jump target {successor} is not an instruction boundary "
                        f"in '{function.name}'.",
                    )
                if successor in depths:
                    if depths[successor] != new_depth:
                        raise BytecodeFormatError(
                            MTX_BAD_JUMP,
                            f"Inconsistent operand stack depth at offset {successor} "
                            f"in '{function.name}'.",
                        )
                else:
                    depths[successor] = new_depth
                    worklist.append(successor)


# --------------------------------------------------------------------------
# Decoding
# --------------------------------------------------------------------------


def _valid_type_name(name: str, structs: list) -> bool:
    """A return type is valid if primitive, a list, or a declared structure."""
    if name in CODE_TYPE_NAMES.values():
        return True
    if name.endswith("[]"):
        return True
    return any(entry.get("name") == name for entry in structs)


def _restore_function_types(functions: list[FunctionInfo], metadata: dict) -> None:
    """Restore exact compound type names from the metadata function table."""
    signatures = metadata.get("functions")
    if not isinstance(signatures, list) or len(signatures) != len(functions):
        return
    for function, signature in zip(functions, signatures):
        if not isinstance(signature, dict):
            continue
        params = signature.get("params")
        if (
            isinstance(params, list)
            and len(params) == function.arity
            and all(isinstance(item, str) for item in params)
        ):
            function.param_types = list(params)
        returns = signature.get("returns")
        if isinstance(returns, str) and returns:
            function.return_type = returns


def decode_instructions(code: bytes, start: int, end: int):
    """Yield ``(offset, Op, operands)`` for ``code[start:end]``.

    Raises :class:`BytecodeFormatError` for unknown opcodes and truncation.
    """
    if start < 0 or end > len(code) or start > end:
        raise BytecodeFormatError(
            MTX_BAD_INSTRUCTION, "Instruction range lies outside the code section."
        )
    position = start
    while position < end:
        offset = position
        opcode = code[position]
        position += 1
        try:
            op = Op(opcode)
        except ValueError:
            raise BytecodeFormatError(
                MTX_BAD_INSTRUCTION,
                f"Unknown opcode 0x{opcode:02x} at offset {offset}.",
            ) from None
        formats = OPERAND_FORMATS.get(op, "")
        operands: list[int] = []
        for fmt in formats:
            size = operand_size(fmt)
            if position + size > end:
                raise BytecodeFormatError(
                    MTX_TRUNCATED_BYTECODE,
                    f"Truncated operands for {op.name} at offset {offset}.",
                )
            operands.append(struct.unpack_from("<" + fmt, code, position)[0])
            position += size
        yield offset, op, tuple(operands)
