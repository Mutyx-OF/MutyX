# Testing MutyX

## Running the suite

```bash
python -m unittest discover -s tests -v
```

Requirements: Python 3.10+ (developed and verified on CPython 3.13.14,
Windows). No third-party packages, no test framework beyond `unittest`.

Result at the Phase 35 release: **528 tests, all passing** (this repository
ships the language, Phases, docs and GUI framework without the DOOM port, so
the 26 DOOM tests described below are not included), including real
native Windows executables built through LLVM, QEMU boots of compiled i386 and
64-bit programs, and cross-compiled Linux/FreeBSD ELF checks. One test is
skipped on machines without `objdump`: the optional instruction-boundary
cross-check. The LLVM native-build tests are skipped when no clang/lld
toolchain is installed; the IR/rejection/toolchain tests always run.

## Test inventory

| File | Tests | What it protects |
| --- | --- | --- |
| `tests/test_doom_port.py` | 20 | the DOOM translation under `doom/`: all 16 385 entries of `finesine`/`finetangent`/`tantoangle` against `tables.c`, `SlopeDiv`/`R_PointToAngle`/`R_PointToDist` against Python transcriptions of the C algorithms, `FixedMul`/`FixedDiv` against the C expressions including saturation and 32-bit wrap, `math.floor`/`ceil`/`round` against Python's own, the game reporting a missing `doom1.wad` instead of a bare `MTX4006`, flats and texture offsets read from a generated demo map (its bottom row must not be one colour), the viewport that the console size produces (39x21 when stdout is a pipe), and native builds of both programs compared byte-for-byte with managed output; `TEXTURE1`/`PNAMES` parsing and per-column patch composition compared with the expected columns of a synthesised WAD |
| `tests/test_includes.py` | 17 | local file includes: structures and tasks spliced into the includer, an included file's own script *not* running, nested includes, a library's `include collections` hoisted into the includer, diamond graphs expanding once, two files sharing one base file, stdlib modules still resolving; `MTX1013` for cycles and self-includes, `MTX3001` for a missing file, `MTX2007` naming both files for a duplicate, an included file's syntax error reported under its own name; paths resolved relative to the including file rather than the cwd; and that `doom/play.mtyx` really imports the shared texture code instead of duplicating it |
| `tests/test_gui.py` | 62 | the desktop GUI toolkit, asserted through recorded frames rather than screenshots: tab and arrows move the focus (progress bars are skipped), `enter` on a button yields `press:<label>`, typing adds letters/digits/spaces, backspace deletes, `escape` is `quit`, list selection wraps and opens, layout stacks without overlap, widget heights are pixels, `form_height` agrees with `layout`, `pick` finds the control under the pointer (and not a field's label row), `press_at` presses a button, selects a list row or does nothing on the page, the demo frame is a rounded card on the page with the three window dots, a centred title, an accent primary button, a plain secondary, an accent ring and caret on the focused field, an accent selection band and a green `SAVED NAME` status, the progress bar fills by percentage, the demo saves a typed name and warns when it is empty, `escape` stops the loop, the calculator multiplies, rounds `1/3`, handles decimals and left-to-right operators, reports division by zero in amber, presses the highlighted key with space, has a full-width accent `=`, and measures text in pixels; plus, with clang on a Windows host, the native build is a PE with the GUI subsystem, its recorded frames are byte-identical to managed mode's, a snapshot writes a 720x516 bitmap, a forced 144-DPI snapshot is 1080x774 pixels (drawn at device resolution instead of stretched), and the card's corner mixes more than eight colours (antialiased edges), the borderless calculator builds natively and snapshots as 288x452, the desktop shell draws its bar, dock and window titles (with a clock matched by shape, not by time), typing lands in NOTES while `Tab` moves the focus, `Escape` closes it, a scripted `release` is an event rather than a key, its model blends colours, formats `01:02`, hit-tests the top window, skips closed windows on `Tab`, clamps a drag to the desk, and the desktop builds natively and snapshots as 960x600, and with a scripted pointer (`MUTYX_WINDOW_MOUSE`) a click focuses a window, a title-bar drag moves it to the exact pixel, the red dot closes it, the amber dot zooms it to the desk area and a dock tile opens its app; the shell asks for 92% window alpha by default and follows `MUTYX_DESK_ALPHA` (ignoring a value outside 10..100) |
| `tests/test_networking.py` | 12 | TCP in managed mode: a MutyX server answering a Python client, a MutyX client talking to a Python server, `listen(0)`/`port` giving a real ephemeral port, `address` naming the peer, `MTX4006` for a closed handle, a negative port and a non-positive `recv` limit, and socket cleanup when a program fails before `close` or forgets it entirely. In native mode (skipped without clang): a compiled client against a Python server, a compiled server against a Python client, a host name refused with `MTX4006`, and a 300 000-byte payload that must arrive byte-for-byte, which is what proves `send` loops on short writes |
| `tests/test_lexer.py` | 14 | token kinds, Number/Decimal literals, escapes, comments, source locations, six lexical error codes |
| `tests/test_parser.py` | 28 | declarations, tasks, `when`/`elsewhen`/`else`, loops, `loop each`, includes, structures, list literals/indexing/field assignment, precedence, syntax errors, multi-error recovery |
| `tests/test_semantic.py` | 52 | inference, widening, every operator rule, scopes/slots, duplicates, control-flow placement, task calls/returns, missing return, modules, structures, list typing, typo suggestions |
| `tests/test_bytecode.py` | 24 | compile → serialize → parse round trip, debug lines, bad magic, truncation, missing trailer, CRC, version rejection, and the verifier cases including structure layouts |
| `tests/test_codegen.py` | 16 | function tables, call operands, metadata, disassembly, loop lowering, widening, Void builtins, error paths |
| `tests/test_vm.py` | 36 | required hello example, in-memory and on-disk bytecode, arithmetic, overflow, text, Boolean short-circuit, all control flow, tasks/recursion, stdlib, GC, runtime errors |
| `tests/test_arrays.py` | 23 | list literals/inference, indexing, element assignment, `loop each` with break/continue, list task signatures, bytecode round-trip, bounds and type errors |
| `tests/test_structures.py` | 16 | construction, field read/write/compound, nested and chained access, structures in lists, argument/type errors, bytecode layouts, cyclic GC |
| `tests/test_collections.py` | 14 | every `collections` function, `text.split`, bounds errors, argument type checks, `text.from_codes` (a whole list in one Text, the empty list, and `MTX4011` for codes outside 1..127) |
| `tests/test_cli.py` | 25 | real subprocess runs of `version`, `help`, `build`, `run`, `check`, `inspect`, exit codes, colour suppression, corrupt images, interactive calculator through the CLI |
| `tests/test_calculator.py` | 26 | `core.read_line`/`core.write`/`text.slice`, 16 calculator behaviours, launcher contents, real `cmd` execution of both `.cmd` files (Windows-only) |
| `tests/test_examples.py` | 3 | every shipped example compiles and runs without error (EOF fed to interactive examples) |
| `tests/test_native.py` | 23 | x86 encoder bytes, ELF32/multiboot layout and validation, native CLI errors, real QEMU boot (skipped when QEMU is absent) |
| `tests/test_native_compiler.py` | 32 | assembler/relocation bytes, linker success and error paths, Systems checker diagnostics, native compilation and QEMU boots (arithmetic, recursion, control flow, pointers, allocator reuse, volatile, port I/O), native CLI build/run |
| `tests/test_longmode.py` | 21 | long-mode GDT/entry symbols and shared entry bytes, image validation, bounded i386 heap map, 64-bit heap/stack constants above 4 GiB, qword allocator state, allocator guards, oversized-image rejection, standalone and compiled 64-bit QEMU boots (including >4 GiB pointers and values beyond 32 bits), per-target Number ranges, `demo64`/`build64`/`run64`, missing QEMU |
| `tests/test_disasm.py` | 19 | 91 assembler encodings (including 34 REX.W forms) decoded back to the expected text and exact length, `db` fallback for unknown/truncated bytes, absolute branch targets, complete decoding of compiled i386 and 64-bit images, high-memory/REX.W listing content, assembler labels landing on instruction boundaries, optional `objdump` boundary cross-check, `native disasm` CLI paths |
| `tests/test_llvm.py` | 71 | LLVM IR text (module header and triples, UTF-8/deduplicated string globals, checked-arithmetic intrinsics, Decimal division and zero guard, integer remainder minus-one guard, Text concat/compare/trim/slice/char_at/predicates, `core.read_line`, list literals/indexing/element sets/`loop each`/`collections.length`/`collections.push`/`collections.join`/`text.split`/`math.sqrt` lowered through the runtime and `llvm.sqrt.f64`, list display, short-circuit `phi`, `when`, both loop forms, task definitions/calls, widening, builtins, determinism), `MTX5002` rejections for structures and unsupported builtins, link-command and target configuration, `llvm info`, and - when clang is installed - real native Windows builds whose output matches managed mode, panic exit codes, Linux/FreeBSD ELF structure, `--keep-ir`, and the calculator example built and fed a scripted session, plus arena/read-limit consistency, `text.from_code`/`code_at` ASCII parity in both modes, a reachable `MTX4006` on a 5 MiB + 1 byte file, and the DOOM picture decoder (synthesised PLAYPAL + patch rendered through `system.blit`), the DOOM map reader (synthesised VERTEXES/THINGS/LINEDEFS/SECTORS printed identically in both modes) a WAD whose lump name contains a byte above 127, and the launchable game (`doom/play.mtyx`) run headlessly in both modes |

## What is verified versus not

Verified by execution:

* The exact output required by the master prompt for `examples/hello.mtyx`.
* Bytecode produced in memory and written to disk, then loaded, verified and
  executed, including list/structure signatures restored from metadata.
* Corruption handling (CRC, magic, truncation, invalid version, invalid
  opcodes/constants/jumps/locals/functions, stack underflow/overflow,
  overlapping functions, missing terminators, bad structure layouts).
* Runtime diagnostics include the correct source line.
* GC actually frees objects and preserves live values, including a
  `structure → list → structure` cycle (freed when unreachable, kept when
  reachable).
* Lists: bounds errors (`MTX4013`), element typing, `loop each`, lists as task
  parameters and returns.
* Structures: constructor arity/types, field access and assignment, nested and
  indexed targets, unknown fields with suggestions.
* The MutyX Calculator produces correct results, reports invalid input and
  division by zero without exiting, and terminates cleanly at end of input.
* On Windows the real `calculator.cmd` and `run-mtyx.cmd` launchers are
  executed through `cmd /c` with `MUTYX_NO_PAUSE=1`.
* The Systems bootstrap image boots in QEMU and prints its full banner; the
test stops the emulator as soon as the banner appears.
* Compiled `.mtyx` programs boot in QEMU and produce the expected output:
  arithmetic, recursion, control flow, text/Boolean display, pointer
  load/store, allocator reuse after `free`, volatile access, byte access and
  port output.
* The 64-bit path enters long mode through a GDT/PAE/page-table/far-jump
  sequence, installs a high window above 4 GiB, and runs a compiled program
  with 64-bit `rax`/`rsp` and REX.W operations.
* A booted 64-bit program allocates through a pointer above 4 GiB, stores and
  reloads `5000000000`, prints `-3000000000`, and computes `9000000000 / 3`;
  `3000000000` is accepted as a literal only for `x86_64`.
* The i386 heap is bounded by `__heap_end` (stack bottom): the linker defines
  the limit, the allocator refuses to pass it, and an oversized image is
  rejected. The 64-bit allocator stops at `0x100FF0000`; a 32 MiB request in a
  booted program leaves the high heap usable.
* The linker resolves program+runtime objects, rejects unresolved/duplicate
  symbols and rejects an entry symbol that is not at code offset 0.
* The disassembler decodes every byte of a compiled image (only linker zero
  padding is `db`), every label the assembler emits lands on a decoded
  instruction boundary, and `native disasm` prints/writes a listing with
  `<symbol>` targets for both targets.
* LLVM native Windows executables run and produce the same output as managed
  mode for `hello.mtyx` and for a mixed program covering recursion, Text
  concatenation, `Decimal` arithmetic, comparisons, `text.length` and Boolean
  display.
* Native arithmetic panics match managed error codes: division by zero exits 1
  with `MTX4001`, signed overflow exits 1 with `MTX4003`.
* The calculator example builds natively and, fed a scripted session through a
  pipe, prints the same results and error messages as managed mode - this also
  exercises `core.read_line` and the seven Text helpers end to end.
* `2.5 + 0.0` and `2.5 * 0.0` lower without a division guard (the VM's rule),
  while `/` keeps one - the Phase 17 regression fix.
* Native lists produce the same output as managed mode for literals, element
  assignment, `loop each`, `collections.push`/`length` and list display across
  all four element kinds; an out-of-range index exits 1 with `MTX4013`.
* `build/calculator.exe` was driven interactively (typed input at a console
  prompt, not a pipe) and returned `5` for `2 + 3` and `2.5` for `10 / 4`;
  this is a manual check, not a test, because a desktop console session cannot
  be scripted portably.
* Native bitwise operators produce the managed results (`8 14 6 96 6 -13 -4`),
  and native structures match managed mode for construction, a field `+=`, a
  structure parameter/return and a list of structures.
* `examples/wad_info.mtyx` parses a synthesised PWAD natively - header,
  lump count, both 16-byte directory entries - proving binary file reading,
  `text.code_at`/`from_code` and byte arithmetic on 64-bit Numbers.
* `examples/framebuffer.mtyx` emits identical ANSI truecolour bytes natively
  and in managed mode (diffed, ignoring CRLF).
* `examples/doom_picture.mtyx` renders a synthesised WAD's palette and picture
  lump identically in both modes (diffed), and the automated case asserts the
  decoded colours and the `3x3` picture size.
* `examples/doom_map.mtyx` prints a map's sectors, linedefs (with vertex
  coordinates) and things from a synthesised WAD, byte-identical in both modes.
* A WAD with a lump named `BAD\xc8NAME` runs to completion in both modes: the
  name reader substitutes `?` instead of raising `MTX4011`.
* `doom/tables.mtyx` mounts the real `tables.c` data: `finesine` reads back
  `65535` at `FINEANGLES/4`, `tantoangle[2048]` is `536870912`, and
  `point_to_dist east` is `65537` - the value DOOM's own cosine produces.
* `doom/play.mtyx` is built and run headlessly (`MUTYX_DOOM_FRAMES=2`) against a
  synthesised one-sector room: the map loads, the spawn is the map's player
  start, the HUD reports the sector's own heights, two frames are painted, and
  the native build matches managed mode byte for byte.
* `doom/fixed.mtyx` matches `m_fixed.c`: `FixedMul(98304,98304) = 147456`,
  `FixedDiv(65536,0) = 2147483647` (saturated, not a crash), and
  `math.round(2.5) = 2` natively as in the VM.
* `text.from_code(200)` and a 5 MiB + 1 byte `filesystem.read_bytes` fail with
  `MTX4011`/`MTX4006` natively *and* in managed mode, so the two documented
  errors are reachable and identical in both.
* `mutyx llvm build --target linux` and `--target freebsd` produce static
  ELF64 executables with machine `x86-64` and type `ET_EXEC`.
* IR generation is deterministic for a given source (same module text twice),
  and the emitted module is accepted by clang/lld in all three targets
  (compiler verification, which is stronger than text comparison).

Not verified by automated tests:

* Cross-platform differences beyond Windows/CPython (Linux/macOS are expected
  to work but are not part of this run).
* Concurrency, networking, interrupts/exceptions, a general paging API,
  drivers and kernel execution beyond the entry contract. Native compilation
  itself is tested for the documented subset, both 32-bit and 64-bit.
* The `objdump` instruction-boundary cross-check did not run on this machine:
  objdump is not installed, so that test reports as skipped rather than
  passing. The label-boundary check runs everywhere and covers the same risk
  wherever a label follows an instruction.
* **Linux and FreeBSD executables are not executed**: this machine has neither
  host, and no user-mode emulator for them. Only ELF structure was checked.
* Native lists, structures, native GC and the remaining stdlib have no tests
  because they are not implemented (`MTX5002`).
* Performance characteristics: no benchmarks, no claimed speedups.
* Maps and nested list types do not exist yet, so they have no tests.

## Test conventions

* Tests use only `unittest`, `tempfile` and `subprocess` from the standard
  library.
* Compiler tests build a `DiagnosticBag` with a source string so the rendered
  diagnostic includes the offending line; assertions check exact `MTX` codes.
* VM tests compile through `compiler.pipeline.compile_source` (never hand-written
  ASTs) and collect output as lines.
* Bytecode verifier tests construct deliberately malformed images from real
  opcodes (`runtime/instructions.py`) so they exercise the same decoder as
  production files.
* CLI tests invoke `python mutyx.py` through a subprocess with UTF-8 encoding,
  and assert both exit codes and rendered error blocks.
* Example tests iterate `examples/*.mtyx`, so an example may never rot into a
  non-compiling state; interactive examples receive end-of-input so the suite
  never blocks on a terminal.
* GC cycle tests use `runtime.memory.Heap` and `TracingCollector` directly so
  reachability is controlled explicitly.
* Native tests validate image bytes structurally and boot the image in QEMU;
  the boot class is skipped with a clear reason when QEMU is not installed.
* Native compiler tests use the real lexer/parser/checker/codegen/linker and
  never hand-assemble a test program's machine code.

## Adding a language feature

1. Token(s) — `compiler/tokens.py`, `compiler/lexer.py`, lexer tests.
2. AST node(s) — `compiler/ast_nodes.py`.
3. Parsing — `compiler/parser.py`, parser tests.
4. Types/semantics — `compiler/typesystem.py` / `compiler/semantic.py`,
   semantic tests (positive and negative).
5. Instruction(s) — `runtime/instructions.py` (opcode, operands, stack effect)
   with the verifier's checks in `compiler/bytecode.py`.
6. Lowering — `compiler/codegen.py`; update `docs/bytecode.md`.
7. Execution — `runtime/vm.py` and `runtime/memory.py` (heap object +
   `children()` if the value is a container); runtime error codes if needed.
8. End-to-end tests in a dedicated suite plus `tests/test_vm.py` (and
   CLI/example tests if exposed).
9. Documentation — `docs/language.md`, `docs/status.md`, `docs/vm.md`.
