# MutyX Architecture

## Pipeline

```
.mtyx source
   │  compiler/lexer.py            (tokens + source locations)
   ▼
token stream
   │  compiler/parser.py           (recursive descent)
   ▼
AST (compiler/ast_nodes.py)
   │  compiler/semantic.py         (two-pass declarations, scopes, type checks,
   ▼                               slot allocation, AST annotations)
annotated AST + AnalysisResult
   │  compiler/codegen.py          (typed AST → IR)
   ▼
IR (compiler/ir.py)                (labels, stack effects, max_stack, lines)
   │  assembler in ir.py           (labels → absolute bytecode offsets)
   ▼
BytecodeProgram (compiler/bytecode.py)
   │  writer / verifier
   ▼
.mtyxc file
   │  runtime/loader.py            (decode + full verification)
   ▼
BytecodeProgram (validated)
   │  runtime/vm.py                (stack machine, heap, builtins)
   ▼
program output / runtime diagnostics
```

`compiler/pipeline.py` is the single entry point (`compile_source`,
`compile_file`) used by the CLI, the tests and any embedding tool. It never
prints: diagnostics are returned in a `DiagnosticBag`.

## Component responsibilities

| Module | Responsibility | Must not |
| --- | --- | --- |
| `compiler/tokens.py` | token kinds, keywords, token dataclass | know about AST |
| `compiler/lexer.py` | text → tokens, lexical diagnostics | parse |
| `compiler/ast_nodes.py` | pure data nodes (keyword-only dataclasses) | contain logic |
| `compiler/parser.py` | tokens → AST, syntax diagnostics | type-check |
| `compiler/typesystem.py` | `Type`, widening/assignability rules | know about AST |
| `compiler/semantic.py` | scopes, slots, types, module resolution, annotations | emit code |
| `compiler/ir.py` | linear IR, label assembly, stack-depth analysis | know about AST |
| `compiler/bytecode.py` | format model, writer, reader, verifier | know about AST |
| `compiler/codegen.py` | AST → IR → bytecode, constant pool, metadata | know about files |
| `compiler/diagnostics.py` | codes, severity, locations, rendering | know about the language |
| `runtime/instructions.py` | opcodes, operand formats, stack effects | know about AST |
| `runtime/loader.py` | file I/O + verification entry point | execute |
| `runtime/memory.py` | heap accounting, Text objects | interpret bytecode |
| `runtime/garbage_collector.py` | mark & sweep | allocate |
| `runtime/vm.py` | dispatch loop, frames, arithmetic, builtins | compile |
| `stdlib/registry.py` | signatures + implementations, formatting | know about AST |
| `cli.py` | argument handling, status/exit codes, branding | contain language logic |

The compiler depends on `runtime/instructions.py` (the shared ISA definition)
and on the stdlib **signature registry**; the runtime never imports the
compiler's front end (only `compiler.diagnostics` for error codes and
`compiler.bytecode` for the format model).

## Design decisions

### Managed and Systems execution are separate

Two execution models exist, with separate front ends and back ends:

* **Managed**: `.mtyx → .mtyxc → MutyX VM`. No `.exe`, `.dll` or `.so` output,
  and Python is never the runtime of a compiled program.
* **Systems**: `.mtyx subset → Systems checker → i386 code → relocatable object
  → linker (+ kernel/runtime) → ELF32 multiboot image`. This lives under
  `systems/` and never loads the VM or its collector.

Systems targets 32-bit protected mode and, via a real GDT/PAE/page-table/far
jump, 64-bit long mode. The transition is emitted once in
`systems/runtime/longmode_entry.py` and shared by the demo and the kernel
object. The 64-bit target has a true 64-bit ABI: REX.W values, 8-byte
pointers/frames and 64-bit Numbers, with its heap and stack mapped in a 16 MiB
high window above 4 GiB. The image and the i386 path stay in the low identity
map, where the i386 heap is bounded by `__heap_end` (below its stack) and the
page tables sit above it. Interrupts/exceptions, a general paging API and a
custom bootloader are not implemented. Managed code cannot use `unsafe`; it is
rejected with `MTX2010`.

```
source
  -> compiler.lexer / parser          (shared syntax)
  -> systems.compiler.checker         (Systems rules, unsafe enforcement)
  -> systems.compiler.codegen         (x86 instructions, ABI frames)
  -> systems.backend.assembler        (two-pass encoder, relocations)
  -> systems.backend.linker           (program + kernel/runtime objects)
  -> systems.backend.elf              (ELF32 multiboot image)
  -> QEMU debug console
```

### Native output through LLVM (Systems paused)

Systems mode is paused, so native output now comes from an LLVM back end that
reuses the managed front end and swaps only the code generator:

```
source
  -> compiler.lexer / parser / semantic   (the managed front end, unchanged)
  -> compiler.llvm.backend                (annotated AST -> LLVM IR text)
  -> compiler.llvm.toolchain              (clang + lld, target triple)
  -> Windows PE32+ / static Linux ELF / static FreeBSD ELF
```

`compiler/llvm/runtime_c.py` is a freestanding C runtime (no includes, no
libc) that clang compiles *for the selected target*: kernel32 `WriteFile` on
Windows, raw `syscall` on Linux and FreeBSD. It supplies printing, Text
helpers, number formatting/parsing, checked-arithmetic panics and a 2 GiB
OS-reserved virtual arena (Windows commits on demand; POSIX uses demand paging).

| Module | Responsibility | Must not |
| --- | --- | --- |
| `compiler/llvm/builder.py` | IR text model: module, globals, functions, blocks, SSA temporaries | know about the AST |
| `compiler/llvm/backend.py` | AST -> IR, type boxing, control flow, calls, builtins | invoke tools |
| `compiler/llvm/runtime_c.py` | freestanding native runtime source | know about the AST |
| `compiler/llvm/toolchain.py` | clang discovery, triples, link command, errors | lower the AST |

The two code generators share the semantic analyser, so a program either
lowers natively or is rejected with `MTX5002` - it never silently changes
meaning. Managed bytecode generation is untouched; `.mtyxc` remains canonical,
and the LLVM dependency is documented in `docs/llvm.md`.

### Stack machine

The VM is stack based. Compared with a register machine it gives:

* smaller, simpler instructions and a much smaller encoder;
* straightforward bytecode verification (simulate one integer per path);
* trivial call frames (operand stack + locals array);
* easy GC roots (the stack *is* the root set).

The cost is more dispatch traffic. `docs/vm.md` records the comparison and the
future plan (an IR-level optimiser in 0.5, possibly a register backend later).

### Annotate the AST instead of a separate typed tree

The semantic analyser writes `ty`, `slot`, `callee_kind`, `function_index`,
`builtin_index`, `param_types`, `max_locals` and loop counter slots onto the
existing nodes. This keeps one representation of the program, makes the tests
easy to read, and keeps code generation a pure lowering step.

### Two-pass declaration collection

Task signatures and structure types are registered before any body is checked.
Consequences: order-independent calls, recursion, and precise "unknown task"
errors instead of cascading parse-order failures.

### Slot allocation with scope reuse

Slots are allocated per function. When a block ends the slot cursor is restored,
so sibling blocks reuse slots and `max_locals` stays minimal. Loop counters use
hidden slots allocated by the analyser, which keeps the VM free of loop state.

### Errors as data

* Lexer/parser/analyser/codegen: `DiagnosticBag` → `Diagnostic` objects with
  `MTX` codes, location, problem and suggestion. `CompilerError` is only raised
  at API boundaries.
* Loader: `BytecodeFormatError` (format) wrapped as `BytecodeLoadError`
  (loading), both carrying MutyX codes.
* Runtime: `MutyxRuntimeError` with code, line (from the debug section) and
  function name.

Nothing in the compiler prints; the CLI decides where diagnostics go and
whether colour is used (`NO_COLOR`/`MUTYX_NO_COLOR`/`MUTYX_FORCE_COLOR`).

### Determinism

Bytecode generation is deterministic for a given source *except* the
`compiled_at` metadata timestamp, which can be pinned through
`compile_source(..., compiled_at=...)`. Constant de-duplication and canonical
JSON (`sort_keys`, compact separators) keep images stable for tests.

## Security posture

* Every `.mtyxc` is verified before execution: CRC-32, version, constant/local/
  function references, jump boundaries, stack underflow/overflow, terminator.
  A malformed file cannot corrupt the stack or jump outside a function.
* Runtime errors are explicit MutyX codes; host Python exceptions inside
  builtins are converted (`StdlibError`).
* Filesystem access is host-user level by default; setting `MUTYX_FS_ROOT`
  restricts it to one tree. A capability model is planned.
* `Number` arithmetic is range checked; text operations bound their allocation
  (`text.repeat` limit, file read limit).
* No `eval`, no `exec`, no dynamic code loading beyond the verified bytecode
  format.

## Extension points

| Planned feature | Where it lands |
| --- | --- |
| Optimiser (0.5) | between `ir.py` and assembly (`IRFunction.instructions`) |
| Formatter (0.5) | new `compiler/formatter.py`; AST + token stream already carry locations |
| Debugger (0.5) | debug section (offset → line) + breakpoint opcode |
| Arrays/structures (0.3) | delivered: `ListObject`/`StructObject` heap kinds with `children()`, `NEW_LIST`/`NEW_STRUCT`/`GETFIELD`/`INDEX_*` opcodes |
| Systems bootstrap (Phase 9) | delivered: hand-encoded banner image, ELF32 multiboot writer, QEMU harness |
| Systems compiler (Phase 10) | delivered: separate checker + i386 code generator + ABI + assembler |
| Systems memory (Phase 11) | delivered: `unsafe`, pointers, first-fit allocator, volatile/port I/O |
| Systems linker (Phase 12) | delivered: relocatable objects, symbol/relocation resolution, kernel/runtime object; custom bootloader and kernel services planned |
| Systems long mode (Phase 13) | delivered: shared GDT/PAE/page-table/far-jump entry, bounded heap and a 64-bit kernel path; full 64-bit ABI/high memory planned |
| Generics | `typesystem.Type` parameters + monomorphisation pass |
| Full 64-bit Systems backend | 64-bit pointers/arithmetic, high-memory addressing, REX-aware encoder (Systems paused) |
| Native language coverage | `compiler/llvm/backend.py`: `math.pow`/`collections.sort_*`, a native allocator with a mark-sweep collector in `runtime_c.py`, then a DOOM-scale port |
