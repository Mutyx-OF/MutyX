# MutyX Implementation Status

**Version: MutyX 0.3.0** â€” managed compiler and CLI, LLVM native backend, and
Systems x86 backend. Last updated: 2026-12-01. Test counts and verified scope
for this checkout are listed below and in [testing.md](testing.md).

This file is deliberately blunt: it lists what is real, what is partial and
what does not exist.

## Current status

| Area | Current state | Evidence |
| --- | --- | --- |
| Managed compiler | Lexer through bytecode writer/verifier and source pipeline have MutyX implementations under `bootstrap/`; differential suites compare compiler products with Python. The native AST-to-LLVM lowerer also implements the advertised non-thread surface and a tested subset of native thread-task operations. | `tests/test_*_port.py` |
| Managed CLI and VM | The managed CLI and LLVM actions are ported. All eight Systems native commands (`build`, `build64`, `demo`, `demo64`, `disasm`, `info`, `run`, `run64`) now dispatch through MutyX. QEMU discovery, bounded boot capture and output checks are wired, but live boot could not be exercised because QEMU is not installed here. | `tests/test_cli_*_port.py`, `tests/test_cli_native_port.py`, `tests/test_cli_llvm_build_port.py`, `tests/test_system_run.py`, `tests/test_threads.py`, `tests/test_text_runtime.py` |
| GUI and 3D | The MutyX pagoda app renders 2,408 depth-tested cubes through Windows OpenGL 1.1. It includes mouse-drag orbit, wheel zoom, keyboard controls, clickable day/sunset/night modes, and amber lantern emission at night. The runtime pumps Win32 mouse and paint events while drawing. | `gui/pagoda.mtyx`, `stdlib/graphics3d.py`, `compiler/llvm/runtime_c.py`, `docs/graphics3d.md` |
| Standard library | 129 APIs have managed signatures and dispatch. Their bodies still execute through Python host implementations in `stdlib/`; `system.run`, marker-bounded `system.run_until`, `filesystem.file_size`, and `filesystem.remove_file` provide process and temporary-file primitives used by the toolchain. A pure-MutyX implementation is outstanding. | `stdlib/`, `bootstrap/builtins.mtyx`, `bootstrap/run.mtyx` |
| LLVM native backend | Windows executables run locally; Linux and FreeBSD targets cross-build. The LLVM lowerer recognizes all 129 registered builtins, including native thread-task paths for scalar, primitive-list and structure arguments, dynamic task names across differing arities with a common parameter-type prefix, and same-arity signatures with differing parameter types when arguments are literals or homogeneous list variables. Mismatches are checked synchronously and reported with `MTX4011`. It also supports copied arguments, typed joins, worker-error propagation, wait/done and invalid-handle diagnostics. Structure and list-of-structure display and `core.to_text` now recursively format fields. `system.run` launches argv and captures stdout, stderr and exit status; `system.run_until` merges child output, detects a marker and stops the child on marker or timeout. Native memory uses a 2 GiB OS-reserved, demand-committed arena without collection. MutyX ports include the textual IR builder, typed frame slots, checked arithmetic, AST lowering for tasks/expressions/control flow/lists/structures and all 129 registered builtins, the runtime declarations, the exact C runtime payload, target construction/discovery and all four `llvm` CLI actions. Complete modules compare byte for byte with Python; generated IR compiles, a MutyX-lowered fixture runs natively, and process capture matches managed behavior on the host. Verified self-hosting progress: a native CLI checked its complete source and built a second-generation native CLI. | `tests/test_cli_llvm_build_port.py`, `tests/test_llvm_args_port.py`, `tests/test_llvm_builder_port.py`, `tests/test_llvm_codegen_port.py`, `tests/test_llvm_ast_codegen_port.py`, `tests/test_llvm_filesystem_toolchain_port.py`, `tests/test_llvm_system_run_port.py`, `tests/test_llvm_runtime_c_port.py`, `tests/test_llvm_toolchain_port.py`, `tests/test_llvm_discovery_port.py`, `tests/test_llvm_standalone_port.py`, `docs/llvm.md` |
| Standalone compilation | A native executable built from `bootstrap/standalone.mtyx` compiles that source itself to an image byte-identical to Python's output. This proves standalone source-to-bytecode compilation, not Python-free execution of arbitrary bytecode. | `tests/test_llvm_standalone_port.py` |
| Systems backend | The documented native subset, disassembler, and QEMU run orchestration now have MutyX ports. The QEMU runner uses the host marker-capture process primitive; its discovery/missing-tool path is tested, but actual boot output remains unverified on this machine because QEMU is absent. | `systems/`, `bootstrap/systems_encoder.mtyx`, `bootstrap/systems_elf.mtyx`, `bootstrap/systems_assembler.mtyx`, `bootstrap/systems_linker.mtyx`, `bootstrap/systems_kernel.mtyx`, `bootstrap/systems_longmode.mtyx`, `bootstrap/systems_kernel64.mtyx`, `bootstrap/systems_checker.mtyx`, `bootstrap/systems_codegen.mtyx`, `bootstrap/systems_driver.mtyx`, `bootstrap/systems_disasm.mtyx`, `tests/test_systems_*.py`, `tests/test_cli_native_port.py` |

The current test tree has 54 `test_*.py` files and 274 test methods by source
inspection. The latest full run, before the new LLVM port suites, completed
194 methods with seven failures;
the identified causes have been fixed and relevant targeted rechecks are
passing, including the include-expansion, image metadata/debug, and bytecode
writer corpora. All seven failure-causing cases have passed targeted reruns;
the complete suite has not yet been repeated as one run.
See [testing.md](testing.md) for the verification record and limits.

## Remaining gaps

* Replace the native LLVM runtime's fixed 2 GiB bump arena with a collector;
  `core.gc` is currently a no-op in native output.
* Add nested-list and map types; both remain language gaps.
* Expand LLVM lowering/runtime parity for unsupported language and builtin edge
  cases. Native structure display and `core.to_text` are now supported,
  including nested structures and lists of structures.
* Expand the Systems backend beyond its documented x86 subset; it cannot yet
  compile the managed compiler.
* Move managed builtin behavior out of the Python host where MutyX implementations
  are still missing. Keep only explicit OS primitives at the host boundary.
* Run the complete test suite in one pass and verify a live QEMU boot when QEMU
  is available; current native checks are targeted and cross-target builds.

## Next steps toward the full port

1. Remove the native fixed-arena limit by adding a safe collector or an
   equivalent bounded-memory strategy, with stress and live-value tests.
2. Implement nested-list and map types through parsing, analysis, bytecode,
   managed execution and native lowering.
3. Close the remaining native LLVM and Systems gaps and move remaining
   host-implemented library behavior behind MutyX code or explicit OS calls.
4. Keep differential tests green, repeat the full test suite, and verify QEMU
   boot behavior on a machine with QEMU installed.

## Self-hosting progress (MutyX port)

The compiler is being rewritten in MutyX, one stage at a time, and every stage
is held to the Python implementation by a differential harness
(`tests/test_*_port.py`) rather than being declared done. The port lives in
`bootstrap/`.

| Stage | Python | Lines | MutyX port | Evidence |
| --- | --- | --- | --- | --- |
| Tokens | `compiler/tokens.py` | 173 | `bootstrap/tokens.mtyx` | all 59 token kinds |
| Lexer | `compiler/lexer.py` | 375 | `bootstrap/lexer.mtyx` | every repository source token for token, plus 36 adversarial sources |
| AST arena | `compiler/ast_nodes.py` | 257 | `bootstrap/ast.mtyx` | parser dump identity |
| Parser | `compiler/parser.py` | 946 | `bootstrap/parser.mtyx` | every repository source node for node, in breadth-first arena order |
| Includes | `compiler/includes.py` | 190 | `bootstrap/includes.mtyx` | every repository source's expanded tree, node for node |
| Type model | `compiler/typesystem.py` | 147 | `bootstrap/types.mtyx` | used by the two below |
| Semantic pass 1 | `compiler/semantic.py` | ~430 | `bootstrap/semantic.mtyx` | every repository source's signatures and module resolutions |
| Operator type rules | `compiler/semantic.py` | ~150 | `bootstrap/typecheck.mtyx` | 2,211 operator/type combinations |
| Semantic pass 2 | `compiler/semantic.py` | ~816 | `bootstrap/analyze.mtyx` | every repository source plus 74 cases; every node's type, slot, callee, field index and the full diagnostic stream |
| Diagnostics formatting | `compiler/diagnostics.py` | 330 | `bootstrap/diagnostics.mtyx` | ten diagnostics compared block for block: header phases and severities, code/file/line/column, note and suggestion blocks, clamped line/column, the quoted source line and its caret (empty lines quoted, over-long and out-of-range lines not, a foreign file not), the error filter, first-error lookup, and the ANSI colors the CLI enables; the pipeline's failure reports (first code plus every rendered block) match on lexical, syntax, include and semantic failures, including an included file's own error labelled with that file's name; the semantic port carries the suggestion text too - `mismatch_suggestion`, the did-you-mean fallbacks, the module lists and the fix-it hints - with difflib's nearest-match ranking left unported (a close miss gets Python's own fallback text). Operator errors now carry Python's per-operator wording as well: boolean, bitwise, arithmetic, equality, ordering and both unary forms each report their own problem line and suggestion (six dedicated fixtures) |
| IR | `compiler/ir.py` | 178 | `bootstrap/ir.mtyx` | every source's functions: max stack, assembled bytes, debug lines, and five malformed-IR errors |
| Code generator | `compiler/codegen.py` | 578 | `bootstrap/codegen.mtyx` | every source: function table, code bytes, debug lines, constant pool, metadata |
| JSON reader | Ã¢â‚¬â€ (new, unblocks `bytecode.py`) | Ã¢â‚¬â€ | `bootstrap/json.mtyx` | the metadata/debug sections of every image plus hand-written documents, identical to Python's `json` |
| Bytecode format (reader, CRC, verifier, writer) | `compiler/bytecode.py` | 892 | `bootstrap/bytecode.mtyx` | reader: every source's image identical row for row (header, constant pool, function table, debug lines, every decoded instruction), 21 truncations, broken magic/trailer/checksum and 25 CRC-fixed structural corruptions compared by diagnostic code; writer: the same images written back **byte for byte** (`to_bytes`), plus crafted constants (i64 edges, `-0.0`, subnormal, infinities, NUL and 2/3/4-byte UTF-8), every type code, a non-default header (entry 1, flags `0x10`, format 1.3, runtime 1.7) and canonical metadata (sorting, duplicate keys, escapes, empty sections) |
| Bytecode listing (`inspect`) | `compiler/bytecode.py` (`disassemble`) | Ã¢â‚¬â€ | `bootstrap/listing.mtyx` | every function and instruction row byte for byte against Python on four sources, a Python-built image and the `-f` filter: the function header, the zero-padded offset, the 14/28-column padding and its trailing spaces, `; line N` from the debug table, and `repr` for Number, Decimal, Text and Boolean constants including quote selection and the `\t`/`\n`/`\xNN` escapes |
| Pipeline (source Ã¢â€ â€™ image) | `compiler/pipeline.py` | 168 | `bootstrap/pipeline.mtyx` | every source in the tree (the pipeline compiles itself too) is compiled end to end - lexer, parser, includes, both semantic passes, IR, code generation, `to_bytes` - and the image is byte-identical to `compile_source`'s with the same `compiled_at`; compiler file reads strip the optional UTF-8 BOM like `read_source`; failing sources return Python's first code and every rendered diagnostic block |
| Path helpers (managed, `/`-separated) | `posixpath` (reference, not ported Python) | Ã¢â‚¬â€ | `bootstrap/paths.mtyx` | 33 spellings against six helpers - `dirname`, `basename`, splitext stem and extension, the output path and `join` - covering root, separator-only, trailing and doubled separators, dotfiles, multi-dot names, `..`/`.`, a drive letter, backslashes, spaces, unicode and a 200-character name |
| CLI and file output | `cli.py` | 1,172 | `bootstrap/cli.mtyx` | The managed CLI and LLVM actions are ported; all eight Systems native actions are wired through MutyX. The 129-entry builtin table includes shell-free `system.run` and marker-bounded `system.run_until`, plus file-size and file-removal operations. LLVM build/run use temporary runtime and IR files, invoke clang with ported target arguments, and propagate native output/status. |
| VM, heap, GC | `runtime/` | 1,609 | `bootstrap/run.mtyx` | Complete: indirect handles model runtime values and container references; scalar/control-flow opcodes, functions, containers, formatting and builtins run through the managed CLI. Text concatenation uses lazy rope nodes, constant-time length and flattening on read, including GC link release. Swept slots are reused through a free-slot stack. Guest tasks have isolated VM heaps, typed joins, wait/done, error propagation and overlap. Allocation accounting triggers mark/sweep before the next allocating guest instruction; differential tests cover churn, live values, rope flattening and freed counts. Exact signed arithmetic overflow and signed-minimum literal behavior are covered. The runtime suites cover VM, Text/GC, threads, list/Text and builtin behavior; benchmark and argument-forwarding suites are present. Phase 6 is complete for the managed `run` surface. |
| Standard library | `stdlib/` | 3,350 | `bootstrap/builtins.mtyx`, `bootstrap/run.mtyx` | All 129 registered APIs have managed signatures and VM dispatch; builtin bodies still run through the Python host. LLVM lowering recognizes all 129 APIs, with edge-case limitations documented in `docs/llvm.md`. `system.run_until` has native marker/timeout process support. A full pure-MutyX rewrite of `stdlib/` remains future work. |
| LLVM back end | `compiler/llvm/` | Python implementation exists | `bootstrap/llvm_builder.mtyx`, `bootstrap/llvm_codegen.mtyx`, `bootstrap/llvm_signatures.mtyx`, `bootstrap/llvm_ast_codegen.mtyx`, `bootstrap/llvm_runtime_c.mtyx`, `bootstrap/llvm_toolchain.mtyx`, `bootstrap/llvm_discovery.mtyx` | IR builder, codegen primitives, AST lowering, runtime payload, target arguments, clang/lld discovery, and all LLVM CLI actions are ported. Complete-module tests match Python byte for byte, generated modules compile, and process capture matches managed behavior on the host. All 129 registered builtin names have LLVM lowering paths; dynamic native threads support differing arities and same-arity differing parameter types for literal or homogeneous-list arguments. |
| Systems back end | `systems/` | 3,736 | `bootstrap/systems_encoder.mtyx`, `bootstrap/systems_elf.mtyx`, `bootstrap/systems_assembler.mtyx`, `bootstrap/systems_checker.mtyx`, `bootstrap/systems_codegen.mtyx`, `bootstrap/systems_driver.mtyx`, `bootstrap/systems_disasm.mtyx`, and linked runtime modules | bootstrap and source-generated ELF images match Python byte for byte for i386 and x86_64; the Multiboot parser matches image fields and malformed-image errors; assembler, linker, checker, code generator, runtimes, source-to-image driver, disassembler, and all native CLI actions have MutyX implementations for the documented subset |

Latest tracked self-hosting coverage is **58.2% of the managed reference
scope (6,469 of 11,120 Python lines)** and **31.9% across the repository**.
These are line-weighted progress estimates, not a claim that MutyX no longer
uses Python: standard-library bodies and native host integrations remain. The
3D renderer is a host integration and does not count as pure-MutyX coverage. The managed compiler path has a MutyX counterpart from source
through execution. **The front end is complete** (lexer, parser, includes, type
system, both semantic passes), the **IR layer and code generator are complete**,
**the bytecode format is complete in both directions** (reader, CRC32, verifier,
writer), the **pipeline compiles source to byte-identical images**, and managed
CLI commands are ported. Phase 6 added the managed VM, heap and collector;
differential runtime and codegen suites pass. The standalone compiler
self-compiles, and the native CLI builds a second-generation CLI. All 129
registered builtin names have native LLVM lowering paths, with documented
behavioral limits. Native thread dispatch supports differing arities and
same-arity parameter types for literal or homogeneous-list arguments. The
Systems CLI actions have MutyX implementations, though actual QEMU boot output
has not been checked on this machine. Full self-hosting is still incomplete:
the native arena has no collector, some language/backend surfaces are missing,
and managed builtin behavior still uses Python implementations.

Three separate things have to be true before "fully self-hosted". The compiler
stages now exist in MutyX, and the native CLI has verified self-build plus
source and bytecode execution paths. The Python implementation remains the
reference host for development and differential tests:

1. **Every stage exists in MutyX.** Front end, IR, code generator, the bytecode
   reader/CRC/verifier/writer, the sourceÃ¢â€ â€™image pipeline and diagnostics
   rendering, managed CLI commands, bytecode file output, and LLVM IR module generation for the native backend supported subset are done.
2. **A MutyX program can be executed without Python.** A native LLVM executable
   runs the compiler CLI, checks its complete source, builds a second-generation
   native CLI, and executes both source and compiled `.mtyxc` programs. The
   native VM path is the MutyX `bootstrap/run.mtyx` implementation compiled to
   machine code; `mutyx.py run` remains the managed reference. Separately,
   `bootstrap/standalone.mtyx` has a verified standalone self-compilation path
   and produces bytecode matching Python byte for byte. The LLVM lowerer
   recognizes all 129 registered builtin names, with edge limitations recorded
   in `docs/llvm.md`.
   The Systems backend lacks Text, structures and lists, so it
   cannot compile the compiler.
3. **The standard library the compiler itself uses exists in MutyX**: text
   handling, file reading/writing, and enough collections. Gaps that the port
   has already had to work around: no maps, no `pop`, no `dirname`/`abspath`/
   `cwd`, `structure.field[i] = value` rejected (`MTX1012`), nested list types
   rejected (`MTX2001`). The bytecode format needed two primitives, both now
   provided: `bootstrap/json.mtyx` reads the metadata and debug JSON (verified
   against Python on every source's real sections), and
   `math.float_bits`/`math.bits_float` expose a Decimal's IEEE-754 bits, which
   the code generator also uses to deduplicate Decimal constants by the same
   value Python's pool hashes. The reader, verifier, CRC32 and writer are
   therefore not blocked on the language. `filesystem.write_bytes` is now
   available and the managed CLI writes bytecode images to disk.

   Text constants are no longer limited to ASCII: the model carries a constant
   as code points (`Constant.codes`) decoded from UTF-8 exactly as Python
   decodes it, including U+0000 and characters above ASCII, and the writer
   encodes those code points again, so `gui/scientific.mtyx` (`Ãâ‚¬`, `xÃ‚Â²`, `Ã¢Ë†Å¡`)
   is compared like every other image. Function names and the metadata/debug
   sections are still ASCII because they are built as MutyX Text; every image
   the compiler produces has ASCII names and sections. One case is refused
   rather than approximated: a fractional number inside the metadata, which
   Python re-renders with `repr(float)`; the compiler only emits strings,
   arrays, objects and integers there.


