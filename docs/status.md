# MutyX Implementation Status

**Version: MutyX 0.3.0** — managed mode, bytecode format 1.1, runtime 1.1;
LLVM native back end (Windows, Linux, FreeBSD executables); Systems native
compiler (i386 and a true 64-bit x86_64 ABI) and native disassembly. **Systems
is paused** since Phase 16. Last updated: 2026-11-23 (LLVM back end). Test
suite: **410 automated tests, all passing**, 1 skipped (the optional `objdump`
cross-check runs only where objdump is installed); real native Windows builds
and QEMU boots of compiled i386 and 64-bit programs are included.

This file is deliberately blunt: it lists what is real, what is partial and
what does not exist.

## Delivered and tested (MutyX 0.3)

| Area | Status | Evidence |
| --- | --- | --- |
| Lexer | complete | `tests/test_lexer.py` (14 tests) |
| Parser + AST | complete, multi-error recovery | `tests/test_parser.py` (28 tests) |
| Static type system | primitives, lists, structures | `tests/test_semantic.py` (52 tests) |
| Diagnostics | codes `MTX1xxx`–`MTX4xxx`, block format, typo suggestions | semantic/loader/runtime tests |
| IR | labels, stack analysis, debug lines | `compiler/ir.py`, codegen tests |
| Bytecode `.mtyxc` | writer, reader, CRC, verifier, format 1.1 | `tests/test_bytecode.py` (24 tests) |
| Bytecode generator | functions, constants, widening, lists, structures | `tests/test_codegen.py` (16 tests) |
| Virtual machine | 35 opcodes, frames, calls, builtins, list/field ops | `tests/test_vm.py` (36 tests) |
| Managed memory | Text, lists and structures on the heap | `tests/test_structures.py` |
| Garbage collector | mark & sweep over object graphs, cycles, automatic + `core.gc()` | `tests/test_vm.py`, `tests/test_structures.py` |
| Arrays | typed lists, literals, indexing, assignment, `loop each` | `tests/test_arrays.py` (23 tests) |
| Structures | constructors, fields, nested values, structures in lists | `tests/test_structures.py` (16 tests) |
| Standard library | `core`, `math`, `text`, `time`, `random`, `filesystem`, `system`, `collections` | VM + `tests/test_collections.py` (11 tests) |
| CLI | `build`, `run`, `check`, `inspect`, `version`, `help` | `tests/test_cli.py` (25 tests) |
| Interactive input | `core.read_line`, `core.write` (flushing), `text.slice` | calculator tests |
| MutyX Calculator | interactive CLI calculator + Windows launchers | `tests/test_calculator.py` (26 tests) |
| Examples | 6 programs compiled and executed | `tests/test_examples.py` |
| Systems bootstrap | ELF32 multiboot image, x86 encoder, QEMU boot | `tests/test_native.py` (23 tests) |
| Systems compiler | `.mtyx` subset -> x86 instructions -> relocatable object -> ELF | `tests/test_native_compiler.py` (32 tests) |
| Systems language surface | `unsafe`, pointers, alloc/free, volatile, port I/O | same file, QEMU boot tests |
| Systems linker + kernel entry | kernel/runtime object linked with program, symbol/relocation resolution | `systems/backend/linker.py`, linker tests |
| Systems 64-bit ABI | REX.W values/pointers, 64-bit Numbers, 16-byte allocator headers, heap and stack in a 16 MiB high virtual window above 4 GiB | `tests/test_longmode.py` (21 tests) |
| Systems native tooling | `native disasm`: decoder for the emitted 32-bit and REX.W instruction subset, labels and `<symbol>` targets, complete coverage of compiled images | `tests/test_disasm.py` (19 tests) |
| LLVM native back end | shared front end -> LLVM IR -> clang/lld -> Windows PE32+, static Linux ELF, static FreeBSD ELF; checked 64-bit arithmetic, Text, tasks, recursion, control flow, 11 builtins | `tests/test_llvm.py` (41 tests, 7 native builds) |
| Local includes | `include "lib/file.mtyx"` resolved relative to the including file, expanded before semantic analysis so both backends agree; declarations only, include-once, cycle and redeclaration errors | `tests/test_includes.py` (17 tests) |
| Documentation | language, architecture, bytecode, VM, CLI, native, status, testing | this `docs/` tree |

Language features that genuinely work: variables with inference and explicit
types; `Number`, `Decimal`, `Text`, `Boolean`, `Void`; typed lists (`Number[]`,
`Text[]`, structure lists) with literals, indexing, element assignment and
`loop each`; structure declarations, construction (`Point(1, 2.5)`), field read
and write (including `point.x += 1` and `points[0].x = 9`); arithmetic,
comparison, Boolean logic with short-circuiting; `display` (including nested
list/structure formatting); `when`/`elsewhen`/`else`; counted and infinite
`loop` with `break`/`continue`; tasks with parameters, returns, forward
references and recursion; `include` for the standard library **and for local
`.mtyx` files** (an included file contributes its structures, tasks and stdlib
includes; include-once; cycles are `MTX1013` and redeclarations `MTX2007`);
line-based interactive input; comments and escapes.

A complete non-trivial program written in the language lives at
`examples/calculator.mtyx`: an interactive calculator with number validation,
left-to-right chaining, graceful error messages and no host-language help
(it still uses Text scanning rather than lists; lists become worthwhile when
operator precedence and history are added). It runs in managed mode and also
compiles to a native executable
(`mutyx llvm build examples/calculator.mtyx`).

## Partial / honest caveats

| Item | Caveat |
| --- | --- |
| Nested lists | `Number[][]` is rejected (`MTX2001`); one element level only. |
| List element compound assignment | `xs[i] += 1` is rejected with `MTX2010`; write `xs[i] = xs[i] + 1`. |
| Structure forward references | A structure can only use structures declared earlier in the file. |
| Maps / dictionaries | Not implemented; no stub API. `collections` covers lists only. |
| Systems mode | Native compilation works for a Number/Boolean/Pointer subset on **i386 and x86_64 long mode**. The 64-bit target uses 64-bit values/pointers and a 16 MiB high window for heap/stack; the image itself and the i386 path stay below 4 MiB. No Text values, structures, lists, imports, interrupts, paging API or kernel services. |
| LLVM native subset | Typed lists (literals, indexing, element assignment, `loop each`, `collections.length`/`push`, display) and structures (construction, fields, `+=`, lists of structures) work natively, as do the bitwise operators, `filesystem.read_bytes`/`exists`, `text.code_at`/`text.from_code`/`text.from_codes` (ASCII 1..127 in both modes), `system.blit`/`system.blit_cells` (raw pixels and character cells, both written without allocating a Text), all eighteen `window` calls (including borderless windows via `frameless`/`drag` and whole-window translucency via `opacity`) (a real Win32 window with a GDI back buffer, Segoe UI text, antialiased rounded shapes and per-monitor DPI scaling, Windows targets only - a Linux/FreeBSD native compiles and panics with `MTX4006` at `window.open` - with `--gui` linking the desktop subsystem), and the nine `networking` calls (blocking TCP over raw syscalls or `ws2_32`, a fixed 64-handle table, IPv4 literals only, `send` looping until every byte is written). Rejected with `MTX5002` (never lowered to something that behaves differently): `display` of a structure, lists of lists, `math.pow`, `collections.sort_*`, file writing, `random`, `time.now`. `core.read_line`, the `text` helpers (`trim`, `slice`, `char_at`, `starts_with`, `ends_with`, `contains`, `index_of`), `text.split`, `collections.join` and `math.floor`/`ceil`/`round`/`sqrt` (the `llvm.sqrt.f64` instruction, no libm) are native, so `examples/calculator.mtyx` builds for all three targets. Memory is a 64 MiB static arena with no `free` and no collector, so Text/list/structure temporaries accumulate; the `filesystem.read_bytes` limit is 5 MiB and both numbers come from `runtime/limits.py`, so managed mode fails at the same size with the same `MTX4006`. Panic messages are fixed strings (same `MTX4xxx` codes, shorter wording) and `display` writes LF where the VM emits CRLF on Windows. `Decimal` printing uses six fractional digits (managed mode prints host `repr(float64)`). Linux and FreeBSD binaries are built but were not executed in this environment. See `docs/llvm.md`. |
| Systems pointers | Unchecked inside `unsafe`; both allocators are first-fit without coalescing or double-free detection. The i386 allocator stops at `__heap_end` (its stack bottom); the 64-bit allocator stops at `0x100FF0000`. Both return a null `Pointer` when full, but the language has no null literal/test yet. |
| Native disassembly | `native disasm` compiles source and lists the code with symbols; a saved `.elf` cannot be disassembled with names because the image has no symbol table and no code/data boundary. The decoder covers the emitted 32-bit and REX.W forms only (no other REX prefixes, no RIP-relative addressing). |
| Standard library | `core`, `math`, `text`, `time`, `random`, `filesystem`, `system`, `collections`, `networking` (TCP, in both modes: the native runtime uses raw syscalls on Linux/FreeBSD and `ws2_32` on Windows) and `window` (a real desktop window: Tk managed, Win32 + GDI native; both record their drawing headlessly so the two can be compared). No stub functions and nothing registered as planned-but-missing. Native networking has a 64-socket table and, having no resolver, accepts IPv4 literals only; native windows are Windows-only and one per process. |
| Parser error recovery | Recovers at statement/block granularity, capped at 25 syntax errors; a missing `}` can be attributed to the wrong block. |
| Optimiser | None. The IR is designed to host one (0.5). |
| Debugger / formatter / `package` | Not implemented; the CLI rejects those commands. |
| `Number` | Signed 64-bit with overflow checks (`MTX4003`), not arbitrary precision. |
| `Decimal` | Host float64 (IEEE-754). |
| GC | Stop-the-world, threshold based; cycles through lists and structures are collected. Heap accounting charges list size at allocation, not on later growth. |
| Filesystem sandbox | Optional `MUTYX_FS_ROOT`; no capability system yet. |
| Concurrency | None. No threads, async or processes. |
| Program input | Line-based only (`core.read_line`). No command-line arguments, no raw stdin. |

## Milestone table (from the master plan)

| Milestone | Planned content | State |
| --- | --- | --- |
| **MutyX 0.1** | lexer, parser, AST, type checker, variables, types, display, arithmetic, conditions, loops, initial bytecode, VM, `.mtyxc` run | **Delivered** |
| **MutyX 0.2** | functions, returns, scopes, imports, better diagnostics, bytecode validation | **Delivered**: tasks, recursion, scopes, includes, verified bytecode, multi-error parsing, typo suggestions, `mutyx inspect` |
| **MutyX 0.3** | arrays, structures, automatic memory management, GC | **Delivered**: typed lists, structure values, `loop each`, `collections`, cyclic GC, bytecode format 1.1 |
| **MutyX 0.4** | stdlib, filesystem, networking, time, math | `math`, `text`, `time`, `random`, `filesystem`, `system`, `core`, `collections` and `networking` (TCP) delivered; `window` (desktop windows) and the `gui/` toolkit are delivered |
| **MutyX 0.5** | optimisation, debugging, formatter, tooling | Not started; IR and debug line tables are the foundation |
| **MutyX 1.0** | stable spec, reliable compiler/VM, package manager, cross-platform runtime, docs | Not started; documentation describes 0.3 only |
| **MutyX LLVM back end** | native output through LLVM, multi-platform, documented dependency | **Delivered (Phase 16-20, subset):** IR lowering for scalars, Text, lists, structures, bitwise operators, tasks, control flow, standard input, binary files and a terminal framebuffer; Windows/Linux/FreeBSD targets; managed front end reused; the calculator and `lists` examples build natively; structures and most stdlib rejected with `MTX5002`. Phase 20 made `text.from_code`/`code_at` ASCII-only in both modes and gave `filesystem.read_bytes` a real 5 MiB limit shared with the arena budget; the DOOM port started with the WAD palette and picture decoder (Phase 20), continued with the map lumps - `VERTEXES`/`THINGS`/`LINEDEFS`/`SECTORS` read into structures (Phase 21) - and now translates the real C source under `doom/`: `tables.c`'s 16 385 fine-table entries with `SlopeDiv`/`R_PointToAngle`/`R_PointToDist`, and `m_fixed.c`'s 16.16 arithmetic (Phase 22). `math.floor`/`ceil`/`round` lower natively (the `Decimal -> Number` conversion fixed point needs), a launchable game runs on real map data with two-sided walls and per-band texture names from `SIDEDEFS` (Phases 23-25) |
| **MutyX Systems 0.x** | native x86_64 backend, freestanding mode, explicit memory, hardware, linker, bootable output | **Paused (Phase 16):** i386 and true 64-bit ABI delivered, with `unsafe`, allocators, relocatable linker, kernel-entry objects and QEMU boots; all of it still tested. **Interrupts/exceptions, paging API, drivers and kernel services not implemented** |
| **Vareon 0.x** | x86_64 OS, kernel, drivers, userspace, desktop | **Not started**, by design — the master prompt forbids pretending it exists before Systems mode works |

## Next three concrete steps

1. **Grow the native surface:** `math.pow` and `collections.sort_*`, then a
   real native allocator/GC to replace the 64 MiB
   arena (`docs/llvm.md`). The DOOM port decides the order: the fine tables and
   fixed point are translated (`Phases/phase22.md`), a launchable game runs on
   real map data (`Phases/phase23.md`) with two-sided walls and texture bands
   from `SIDEDEFS` (`Phases/phase24.md`), so real texture columns are
   wired in (`TEXTURE1`/`PNAMES` composed once per texture, sampled through
   `PLAYPAL` and masked, `Phases/phase26.md` and `phase27.md`), followed by
   flats, texture offsets/pegging and a terminal-aware 96x30 viewport
   (`Phases/phase28.md`); a BSP walk order and a radius-based collision pass
   are next.
2. **Execute the cross builds:** run the Linux and FreeBSD binaries on those
   systems (or under a user-mode emulator) before claiming execution there.
3. **Resume Systems when asked:** the next milestone is still the IDT, CPU
   exceptions and a panic path, then guard pages; after that maps/nested lists
   and the 0.4 networking module on the managed side.

## Rules this project keeps

1. MutyX is original: own grammar, AST, type system, IR, bytecode and VM.
2. `.mtyx` source, `.mtyxc` managed output — never `.exe`/`.dll`/`.so`.
3. No Python runtime for compiled programs; Python hosts the compiler and VM.
4. Managed and Systems modes are separate; kernel code will never need this VM
   or its collector.
5. No fake modules or claimed-but-unimplemented features; unfinished work is
   marked planned here and rejected with a diagnostic.
