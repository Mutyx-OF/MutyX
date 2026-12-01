# MutyX Bytecode Format (`.mtyxc`) — version 1.1

This is the binary contract between `mutyx build` and the MutyX runtime. It is
defined by `compiler/bytecode.py` and enforced by `BytecodeProgram.validate()`,
which the loader runs on every file before execution.

## File layout

All integers are little endian.

```
┌──────────────────────────────────────────────────────────┐
│ Header (40 bytes)                                        │
├──────────────────────────────────────────────────────────┤
│ Constant pool        (constant_count entries)            │
│ Function table       (function_count entries)            │
│ Code section         (code_size bytes)                   │
│ Metadata section     (metadata_size bytes, JSON)         │
│ Debug section        (debug_size bytes, JSON)            │
│ CRC-32               (u32 over everything above)         │
│ Trailer              "MTXE"                              │
└──────────────────────────────────────────────────────────┘
```

### Header

| Offset | Size | Field | Value |
| --- | --- | --- | --- |
| 0 | 4 | magic | `MTXC` |
| 4 | 2 | format major | `1` |
| 6 | 2 | format minor | `1` |
| 8 | 2 | runtime major | `1` |
| 10 | 2 | runtime minor | `1` |
| 12 | 4 | flags | `0` (reserved) |
| 16 | 4 | constant count | |
| 20 | 4 | function count | |
| 24 | 4 | entry function index | `0` for compiler output |
| 28 | 4 | code size in bytes | |
| 32 | 4 | metadata size in bytes | |
| 36 | 4 | debug size in bytes | |

`format` changes when the *encoding* changes; `runtime` changes when the
*required runtime semantics* change. A loader rejects unknown majors with
`MTX3003` and asks for a rebuild.

### Constant pool

| Tag | Type | Payload |
| --- | --- | --- |
| `1` | Number | `i64` |
| `2` | Decimal | `f64` |
| `3` | Text | `u32` byte length + UTF-8 bytes |
| `4` | Boolean | `u8` (`0`/`1`) |

Numbers outside signed 64-bit range cannot be encoded (`MTX3004`). The code
generator de-duplicates identical constants by `(type, value)`.

### Function table

```
u16 name_length
u8[] name (UTF-8)
u8  kind           0 = script, 1 = task
u16 arity          number of parameters
u8  param_types[arity]   type codes
u8  return_type          type code
u32 code_offset          absolute offset into the code section
u32 code_length          byte length of this function's code
u16 max_locals           highest usable local slot + 1
u16 max_stack            required operand stack depth
```

Function index `0` is the implicit `__script__` function (top-level code);
tasks follow in declaration order. `CALL` operands refer to these indices.

Type codes: `1` Number, `2` Decimal, `3` Text, `4` Boolean, `5` Void,
`6` Any (signature-only; never a stored value), `7` list, `8` structure.
Codes 7 and 8 are lossy placeholders; the metadata `functions` table stores the
exact names (`Number[]`, `Point`) so `mutyx inspect` and the loader keep them.

### Metadata (JSON)

Canonical JSON (`sort_keys=True`, compact separators). Keys written by the
0.3 compiler:

```json
{
  "language": "MutyX",
  "compiler": "MutyX Compiler 0.5.0",
  "compiled_at": "2026-11-22T00:00:00+00:00",
  "format": "1.1",
  "source": "hello.mtyx",
  "modules": ["math"],
  "builtins": ["math.sqrt"],
  "structs": [
    {"name": "Point", "fields": [["x", "Decimal"], ["y", "Decimal"]]}
  ],
  "functions": [
    {"name": "__script__", "params": [], "returns": "Void"}
  ]
}
```

`builtins` is the index space for `CALL_BUILTIN`. A runtime that does not know
a listed function rejects the file (`MTX3013`) instead of failing mid-run.

### Debug section (JSON)

```json
{"lines": [[0, 1], [5, 2], [12, 3]]}
```

Each pair is `[absolute code offset, source line]`, sorted by offset. The VM
uses the greatest offset ≤ the faulting instruction to report `Line:` in runtime
diagnostics. A file compiled without debug information is still valid.

## Instruction encoding

One opcode byte, then fixed-width operands defined by
`runtime/instructions.py:OPERAND_FORMATS` (`B` = u8, `H` = u16, `I` = u32).
Jumps store **absolute offsets into the code section**.

| Opcode | Hex | Operands | Stack (pops → pushes) | Meaning |
| --- | --- | --- | --- | --- |
| `NOP` | 00 | — | 0 → 0 | no operation |
| `CONST` | 01 | `u16 k` | 0 → 1 | push constant `k` |
| `LOAD` | 02 | `u16 slot` | 0 → 1 | push local |
| `STORE` | 03 | `u16 slot` | 1 → 0 | pop into local |
| `POP` | 04 | — | 1 → 0 | discard |
| `DUP` | 05 | — | 1 → 2 | duplicate top |
| `ADD` | 10 | — | 2 → 1 | number addition, decimal addition, Text concatenation |
| `SUB` | 11 | — | 2 → 1 | numeric |
| `MUL` | 12 | — | 2 → 1 | numeric |
| `DIV` | 13 | — | 2 → 1 | numeric → Decimal; zero divisor `MTX4001` |
| `MOD` | 14 | — | 2 → 1 | numeric; floored modulo for Numbers |
| `NEG` | 15 | — | 1 → 1 | numeric negation (overflow checked) |
| `NOT` | 20 | — | 1 → 1 | Boolean negation |
| `EQ` | 30 | — | 2 → 1 | value equality → Boolean |
| `NE` | 31 | — | 2 → 1 | inequality |
| `LT` | 32 | — | 2 → 1 | ordering |
| `LE` | 33 | — | 2 → 1 | ordering |
| `GT` | 34 | — | 2 → 1 | ordering |
| `GE` | 35 | — | 2 → 1 | ordering |
| `JUMP` | 40 | `u32 target` | 0 → 0 | unconditional |
| `JUMP_IF_FALSE` | 41 | `u32 target` | 1 → 0 | branch when false |
| `JUMP_IF_TRUE` | 42 | `u32 target` | 1 → 0 | branch when true |
| `CALL` | 50 | `u16 fn, u8 argc` | argc → 0/1 | call task; pushes result unless Void |
| `CALL_BUILTIN` | 51 | `u16 builtin, u8 argc` | argc → 0/1 | call standard library |
| `RET` | 52 | — | 0/1 → 0 | return (pops a value in non-Void tasks) |
| `HALT` | 53 | — | 0 → 0 | stop the program |
| `DISPLAY` | 60 | `u8 typecode` | 1 → 0 | print the value and a newline |
| `CONVERT` | 61 | `u8 typecode` | 1 → 1 | numeric widening (`Number → Decimal`) |
| `NEW_LIST` | 70 | `u16 count` | count → 1 | pop `count` values, push a list |
| `NEW_STRUCT` | 71 | `u16 struct` | fields → 1 | pop the fields of metadata structure `struct` |
| `GETFIELD` | 72 | `u8 field` | 1 → 1 | read a field of a structure value |
| `SETFIELD` | 73 | `u8 field` | 2 → 0 | write a field of a structure value |
| `INDEX_GET` | 74 | — | 2 → 1 | `list[index]`; out of range `MTX4013` |
| `INDEX_SET` | 75 | — | 3 → 0 | `list[index] = value`; out of range `MTX4013` |
| `LEN` | 76 | — | 1 → 1 | number of list elements |
| `BAND` | 22 | — | 2 → 1 | bitwise and, 64-bit wrap |
| `BOR` | 23 | — | 2 → 1 | bitwise or |
| `BXOR` | 24 | — | 2 → 1 | bitwise exclusive or |
| `SHL` | 25 | — | 2 → 1 | shift left; count outside 0..63 is `MTX4011` |
| `SHR` | 26 | — | 2 → 1 | arithmetic shift right |
| `BNOT` | 27 | — | 1 → 1 | bitwise not |

Opcode values outside this table are rejected (`MTX3005`).

## Verification performed on load

`BytecodeProgram.validate()` runs before the VM is built:

1. Header: magic (`MTX3002`), length/trailer (`MTX3011`), CRC-32 (`MTX3010`),
   format and runtime majors (`MTX3003`).
2. Constant tags and payloads (`MTX3004`).
3. Function table: names, kinds, code ranges inside the code section, no
   overlapping ranges, valid return type (`MTX3005`, `MTX3009`, `MTX3013`).
4. Every instruction decodes to the exact declared length (`MTX3005`,
   `MTX3011`); `DISPLAY` type codes (including `6` Any, `7` list, `8` structure)
   and `CONVERT` codes are known.
5. `CONST` index < constant count (`MTX3007`).
6. `LOAD`/`STORE` slot < `max_locals` (`MTX3008`).
7. `CALL` function index and arity (`MTX3009`); `CALL_BUILTIN` index and arity
   against the runtime's signatures.
8. Structure layouts in metadata are well formed; `NEW_STRUCT` references an
   existing layout, and `GETFIELD`/`SETFIELD` indices exist in at least one
   layout (`MTX3005`, `MTX3013`). The VM checks the index against the actual
   structure at runtime (`MTX4014`).
9. Jump targets are instruction boundaries inside the same function
   (`MTX3006`).
10. The last instruction of each function is `RET` or `HALT` (`MTX3005`).
11. Operand-stack simulation over all reachable paths: no underflow, no depth
    above `max_stack`, identical depth at every join point (`MTX3005`,
    `MTX3006`). `NEW_LIST` pops its count and `NEW_STRUCT` pops its layout's
    field count.
12. Entry index in range (`MTX3012`); metadata JSON valid (`MTX3013`).

The compiler validates its own output too, so a code-generation bug is reported
at build time instead of producing a file that fails later.

## Versioning and compatibility

* A new operand, opcode or metadata requirement bumps `format`.
* A change in runtime behaviour (e.g. arithmetic semantics) bumps `runtime`.
* Minor versions may add metadata keys that older loaders ignore.
* `.mtyxc` files never embed source code; executing one does not require the
  `.mtyx` file.

## Inspecting a file

`BytecodeProgram.disassemble()` renders a readable listing:

```
function #0 __script__ (script, arity=0, returns=Void, locals=1, stack=1)
  0000  CONST          const[0] = 'Welcome to MutyX!'  ; line 3
  0003  DISPLAY        type Text                        ; line 3
  ...
```

`mutyx inspect <file> [-f N]` exposes this listing (source or `.mtyxc`).
