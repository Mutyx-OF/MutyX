# Plan: the CLI and file-output port

Status: **Phases 0-6 complete** for the managed CLI (`build`, `check`, `inspect`, `run`, `version`, `help`). The MutyX CLI also implements all LLVM actions (`ir`, `build`, `run`, `info`) and all Systems native actions. Bounded QEMU boot capture uses the `system.run_until` host builtin. QEMU itself is absent from this machine, so live boot behavior is not verified here. The VM and CLI live in `bootstrap/run.mtyx` and `bootstrap/cli.mtyx`.

The front end, IR, code generator, bytecode writer and diagnostics renderer
are already ported and held to Python by differential tests; the pipeline
already builds an image in memory and returns Python's failure report. The managed command and file-output plan is landed; follow-on native-backend work is tracked below.

## What the Python side does

`cli.py` has one dispatcher and a set of managed and backend commands:

| Command | Managed work it needs | Backend it needs |
| --- | --- | --- |
| `build <file.mtyx> [-o <path>]` | compile, write image, print summary | ported |
| `check <file.mtyx>` | front end only, print report | ported |
| `run <file>` | load image or compile in memory, execute | complete managed VM (`bootstrap/run.mtyx`), including thread-task behavior and runtime error parity |
| `inspect <file> [-f N]` | compile or load, print the listing | ported |
| `version` | static text | none |
| `help` | static text | none |
| `native build/build64/demo/demo64/info` | i386/64-bit image generation and image inspection | ported in MutyX; source builds compare byte-for-byte for i386 and x86_64; demo outputs and image info compare with Python |
| `native disasm` | compile and format an x86 instruction listing | ported in MutyX; i386 and x86_64 listings and output files compare byte-for-byte with Python over control flow, tasks, strings, memory and I/O |
| `native run/run64` | find QEMU, boot an image, capture until marker/timeout | ported in MutyX using marker-bounded `system.run_until`; QEMU was unavailable for a live boot comparison |
| `llvm ir` | lower source and emit a textual LLVM module | MutyX AST lowerer; ported for the Python backend supported surface |
| `llvm build/run` | compile LLVM IR to a native executable and optionally execute it | ported in MutyX; managed mode supplies `system.run`, `filesystem.file_size`, and `filesystem.remove_file`, with native equivalents for the LLVM runtime |
| `llvm info` | native toolchain diagnostics and target table | ported; output compared byte for byte with Python |

Every command shares: `-o/--output` and `--no-color` parsing, a banner, a
summary block on stdout, diagnostics on **stderr**, and exit codes `0`
success, `1` compile/load/runtime failure, `2` usage error (with the program's
own exit code propagated by `run`).  `build`/`check`/`inspect` take
`.mtyx`; `build` rejects a `.mtyxc` input with a usage error.

The file-output code itself is small: `output_path_for` replaces the source
extension with `.mtyxc`, `write_bytecode` refuses a missing output directory
and otherwise calls `BytecodeProgram.write`, and `read_source` reads UTF-8
(with an optional BOM) and rejects a source larger than 8 MiB.

## Gaps in the MutyX runtime

These are the reasons the port cannot start with `bootstrap/cli.mtyx` today.
Each one is a language-surface change and needs its own differential test.

| Gap | Why it blocks | Proposed fix |
| --- | --- | --- |
| No `filesystem.write_bytes` | `write_text` encodes UTF-8; a `.mtyxc` image is arbitrary bytes (NUL, invalid UTF-8), so writing it as text corrupts it | new builtin `write_bytes(Text, Number[]) -> Void`, `open(..., "wb")`, same `MUTYX_FS_ROOT` resolution as `write_text` |
| No stderr stream | diagnostics and CLI errors must not go to stdout; the VM only has `core.write` | new builtin `core.write_error(Text) -> Void`, plus a separate VM buffer the driver can flush |
| No command line | a MutyX program cannot see `build hello.mtyx -o out` | `system.args() -> Text[]` from the host, or (harness-only) env-driven arguments like the existing `MUTYX_COMPILE_FILES` drivers |
| No stdout tty detection | `color_enabled` checks `NO_COLOR`, `MUTYX_NO_COLOR`, `MUTYX_FORCE_COLOR`, then `isatty(stdout)`; `system.is_console` checks **stdin** | add a separate `system.stdout_is_console()` builtin and use it after the environment overrides |
| No ISO timestamp | `BytecodeGenerator` stamps `datetime.now(timezone.utc).isoformat()` by default; `time` only has `now`/`millis`/`sleep` | keep `compile_file(..., compiled_at)` explicit for the harness; add `time.iso8601(Number)` before a real `build` is claimed reproducible |
| No path helpers | no `dirname`, `basename`+extension split, `abspath`, `isdir` | pure `bootstrap/paths.mtyx` helpers over `/`-separated paths, matching `os.path` on POSIX spellings |
| Encoding | the CLI reconfigures stdout/stderr to UTF-8 | the Python host already does this; the MutyX CLI inherits it. Document, do not port |

All runtime gaps listed here are closed; `system.stdout_is_console()` keeps
stdout detection separate from `system.is_console()`'s stdin contract.

Adding builtins must update all three tables in the same change: the Python
`@builtin` registration, `bootstrap/builtins.mtyx`, and the VM dispatch.  The
port's module suggestion text is generated from `BuiltinSpec`, so a builtin
added on only one side silently changes semantic diagnostics.

### Phase 0 - landed

`filesystem.write_bytes`, `core.write_error`, `system.args` and
`time.iso8601` are in the runtime; `tools/dump_builtins.py` regenerated
`bootstrap/builtins.mtyx` (112 signatures, including stdout terminal detection)
and `tests/test_builtins_port.py`
holds each one to Python's behaviour, including one program analysed by
`bootstrap/analyzedump.mtyx` so the port's own table accepts the calls.  The
VM takes `error_output` and `arguments`; `time.iso8601` formats from the epoch
because Windows refuses negative `fromtimestamp` values.

`mutyx run` now forwards the arguments after the file (nothing after the file
is parsed as an option, so a program can receive its own `-o`), and
`tests/test_cli_run_args.py` checks order, spaces, an empty string and
option-shaped tokens through the real CLI. Colour follows Python's environment
overrides and stdout terminal detection; `system.is_console()` continues to
report stdin because `read_key` depends on that behavior.

### Phase 1 - landed

`bootstrap/paths.mtyx` implements `path_dir`, `path_base`, `path_stem`,
`path_extension`, `path_with_extension` and `path_join` with POSIX semantics
(`posixpath`), and `tests/test_paths_port.py` drives them through
`bootstrap/pathsdump.mtyx` over 33 edge spellings.  On Windows a backslash is
an ordinary character, as the includes resolver already assumes; the CLI will
convert host paths at its boundary.  `bootstrap/includes.mtyx` now includes
`paths.mtyx` instead of keeping its own three copies (which also fixes
`path_dir` for doubled separators).

### Phase 2 - landed

`bootstrap/cli.mtyx` ports `build`: `-o/--output` parsing, the `.mtyx` check,
compilation through `bootstrap/pipeline.mtyx` with Python's metadata basename,
diagnostics on stderr, the directory check `write_bytecode` performs,
`filesystem.write_bytes`, the `MUTYX BUILD OK` summary (function and constant
counts read from the image header) and exit codes 0/1/2.  Colour honours
`NO_COLOR`/`MUTYX_NO_COLOR`/`MUTYX_FORCE_COLOR`.

`tests/test_cli_build_port.py` runs both CLIs in one directory and compares
exit code, stdout, stderr and the image bytes; Python's clock timestamp is
read back out of its image and handed to the port, so the bytes are really
the same. At this stage, check/version/help/inspect/run had not yet landed;
they are covered in the later phase sections below. The missing-source,
relative-include and coloured-failure cases have since been closed and are
differentially covered.

### Phase 3 - landed

`bootstrap/cli.mtyx` ports `check`: the same `split_arguments` helper as
`build` (ported from `cli.py`'s `_split_arguments`, including the "-o is
accepted and ignored" case), the `.mtyx` check with Python's own message (it
does not repeat the path), the `MUTYX CHECK OK` block with `  <path>: no
problems found.`, diagnostics on stderr and exit codes 0/1/2.

`mutyx check` must not emit bytecode, so `bootstrap/pipeline.mtyx` now has a
shared `front_end` (`Front` = rows, files, work) behind both `compile_text`
and the new `check_text`, which returns a `Build` with no image and never
reaches code generation - a source that only fails in codegen is OK for both
CLIs.  `tests/test_cli_check_port.py` compares exit code, stdout and stderr
against `cli.py`, colour on and off, and asserts no `.mtyxc` is written.

### Phase 4 - landed

`bootstrap/cli.mtyx` ports `help` and `version` with cli.py's text exactly:
the `MUTYX 0.3.0` banner (bold purple + bold cyan), the dim taglines, the
purple `Usage`/`Commands`/`Build options`/`Global options`/`Examples`
headings, the eight-row command table padded to the `{command:<48}` field
width, and the 22 example lines.  No arguments now prints help and exits 0
(it used to be a usage error), `-h`/`--help`/`-v`/`--version` are accepted,
`--no-color` is stripped from the argument list before dispatch (as Python's
`main` does), and an unknown command prints Python's error block, a blank
line and the whole help text on stderr before exiting 2.

`tests/test_cli_version_help_port.py` compares exit code, stdout and stderr
byte for byte with colour off, forced on and disabled from the environment.

### Phase 5 - landed

`bootstrap/listing.mtyx` ports the listing formatter
(`BytecodeProgram.disassemble`, `_render_operands` and `line_for_offset`)
over the image the bytecode reader already builds: the function header
(kind, arity, returns, locals, stack), the zero-padded four-digit offset,
the opcode name padded to 14 and the operands to 28 (padding only, with the
trailing spaces Python leaves on a row with no operands), `; line N` from
the debug table, and the operand forms - `const[0] = 'text'`,
`to 0032`, `fn#2 argc=1`, a metadata builtin name, `type Text`,
`structure Point`, `field 0`, `list length`.  Constant `repr` is Python's,
including the quote it picks when a text contains both `'` and `"` and the
`\t`/`\n`/`\xNN` escapes; a Decimal constant is the stored IEEE-754 pattern
turned back with `math.bits_float`, so it prints as Python's `repr` does.
`bootstrap/unicode.mtyx` reproduces Python's `str.isprintable` rule from the
Unicode 15.1.0 database so printable non-ASCII code points remain literal and
non-printable values use Python's width-specific escape form.

`bootstrap/cli.mtyx` ports `inspect`: the `-f/--function` loop with Python's
`int` parsing and its two argument errors, the `.mtyx`/`.mtyxc` check, the
compile-then-load path (so the model and the verifier are the ones Python
uses), the range error after the file loads, the `MUTYX INSPECT` header
block with its optional `source`/`modules`/`builtins` lines, and the
listing.  A rejected image renders a `MUTYX LOADER ERROR` block; the four
errors a file actually hits - too short, bad magic, missing trailer and
checksum mismatch - carry Python's own wording, and a reader/verifier fault
keeps Python's code with a generic problem line, because the port's reader
records the code and not the offset or function name Python's message
carries.

`tests/test_cli_inspect_port.py` compares exit code, stdout and stderr byte
for byte with colour off and forced on: five sources (one constant of each
pool tag, a structure with lists and both call kinds, an escaped-text case,
and printable/non-printable Unicode), a Python-built image, the `-f` filter, seven usage errors and four
rejected images. Documented differences: a source that compiles here but fails
Python's image validation is a LOADER error in the port and a COMPILER
diagnostic in Python; Python's `int` accepts arbitrary-precision values, while
the port's function index is a signed 64-bit Number. Unicode decimal digits
and valid underscore placement match Python for indices within that range.

## Phases

Each phase ends with a differential test; none is "done" because it compiles.

### Phase 0 — runtime surface (prerequisite)

1. `filesystem.write_bytes`: Python implementation, `BuiltinSpec`, VM, test
   writing the 256 byte values and a real `.mtyxc` image and reading it back
   with `read_bytes`.  Confirm the `MUTYX_FS_ROOT` sandbox rejects outside
   paths and that Windows opens the file in binary mode.
2. `core.write_error`: VM buffer, driver flush to the host's stderr, test that
   stdout and stderr are separate and ordered within each stream.
3. `system.args`: pass the host's arguments through the loader; test empty
   and non-empty lists, and that spaces/quotes survive.
4. `time.iso8601` (or a documented fixed epoch): compare against
   `datetime.now(timezone.utc).isoformat()` formatting for whole seconds.

### Phase 1 — paths (pure, no I/O)

`bootstrap/paths.mtyx`: `path_dir`, `path_base`, `path_with_extension`,
`path_join`, `path_has_suffix`.  Differential test against `os.path` over
`a.mtyx`, `dir/a.mtyx`, `a.b.mtyx`, no extension, trailing separators and
`.`/`..` spellings.  `/`-separated only; the driver converts host paths at the
boundary, as `bootstrap/includes.mtyx` already does.

### Phase 2 — `build`

`bootstrap/cli.mtyx` with argument splitting (`-o/--output`, `--no-color`,
missing value), source-extension validation, the 8 MiB check, `compile_file`,
the diagnostics block on stderr, `write_bytes` on success, and the summary
block (`MUTYX BUILD OK`, source, bytecode path and size, functions,
constants — the last two come from the image model the reader already builds).

Test: for every source in the tree, run Python's `cli build` and the port in
separate temporary directories with the same `MUTYX_COMPILED_AT`, and compare
stdout, stderr, exit code and the produced file byte for byte.  Also cover:
a failing source, a missing source, a source with an include cycle, `-o` to a
missing directory, `-o` overriding the default, a `.mtyxc` input (usage error,
exit 2), and `--no-color` versus `MUTYX_FORCE_COLOR`.

### Phase 3 — `check`

Front end only; no image written.  Same diagnostics path, `MUTYX CHECK OK`
block.  Test the success and failure cases with the failure fixtures the
pipeline test already uses.

### Phase 4 — `version` and `help`

Static strings and the alignment rules (`{command:<48}`), the ANSI styles the
renderer already has, and `--no-color`.  Compare text exactly, colour on and
off.  These two commands have no other dependency and can land before
`build` if a smaller first step is wanted.

### Phase 5 — `inspect`

Needs the listing formatter from `systems/backend/disassemble.py` ported over
the bytecode reader/verifier the port already has.  `-f/--function` filtering
and the invalid-index usage error.  Plan the formatter separately; the CLI
part is argument parsing plus printing.

### Phase 6 — `run` (managed runtime port complete)

`bootstrap/run.mtyx` now has a compiling indirect-handle interpreter for the
verified bytecode format. It executes scalar opcodes, branches, function calls,
lists, structures, displays, explicit and periodic mark/sweep collection, and
the core, collections, filesystem, math, networking, random, system, text,
time and window builtins. `bootstrap/cli.mtyx` dispatches source and image
execution through it, forwards arguments, and renders loader/runtime errors.
Differential tests cover source and image runs, calls, containers, arguments,
exit codes, runtime errors and explicit collection.

Thread builtins now run guest tasks on isolated VM heaps, support typed joins,
wait/done, propagate worker failures, and preserve the host thread registry's
by-value argument behavior. Differential coverage includes invalid task,
arity, argument type, join type and handle errors, plus overlapping blocking
tasks. Signed modulo and ordinary bitwise/shift behavior also have differential
coverage. Exact signed overflow reporting is tested for addition, subtraction,
multiplication and negation, including minimum/maximum boundaries. The signed
minimum literal is folded directly to its encodable i64 constant so source and
image execution agree. The managed
heap accounts Text/list/structure allocations and collects before the next
allocating guest instruction; churn tests compare freed counts and live values.
Text concatenation uses rope nodes with constant-time length and lazy flattening;
differential coverage compares explicit GC before and after flattening.
The internal bytecode Text decoder accepts every Unicode scalar, including
NUL, while the public ASCII-only `text.from_codes` contract remains unchanged.
Swept heap slots are reused through a free-slot stack, so repeated allocations
do not rescan the heap from its first slot each time.
Builtin failure cases now preserve the guest call's source location and match
Python's messages for conversions, text ranges, repeats/splits/replacements,
collection index errors, and missing file reads. `run` also renders the
compiler/loader diagnostic blocks for missing source and image files. The
pipeline accepts an explicit colour setting so build/check/inspect/run compile
failures use the same ANSI diagnostic rendering as Python; non-CLI callers
keep the plain-rendering helper.
Phase 6 is complete for the managed `run` surface. The full codegen corpus
and runtime differential suites pass: `tests.test_codegen_port` compares every
eligible repository source in fresh batches, and the 70 tests in
`tests.test_cli_run_port`, `tests.test_text_runtime`, `tests.test_threads`,
`tests.test_list_text_storage` and `tests.test_builtins_port` pass. The benchmark
and forwarded-argument suites pass as well. CLI colour uses Python's
stdout-terminal detection after applying the same environment overrides.
`llvm ir` now emits textual LLVM modules from the MutyX AST lowerer. LLVM
`build`/`run`/`info` and the Systems `native` family use MutyX dispatch and
toolchain logic, with explicit host builtins at process and filesystem edges.

### Out of scope

The MutyX CLI supports all LLVM and Systems actions. The Python host still
provides shell-free process execution, bounded marker capture, and file-size/
removal primitives. The CLI implementations and generated artifacts are
ported; host process execution remains an explicit boundary.

## Harness

`tests/test_cli_*_port.py`, split by command family:

* run both CLIs as subprocesses in fresh temporary directories
  (`cwd` differs, so paths printed in summaries must be absolute or relative
  to the same directory);
* compare `(stdout, stderr, exit_code)` after normalising the temporary
  directory name and the timestamp (both sides get the same
  `MUTYX_COMPILED_AT`);
* compare every file the command wrote, byte for byte;
* run each case twice, once with `--no-color` and once with
  `MUTYX_FORCE_COLOR=1`, because the banner and diagnostics change shape.

Usage errors are fixtures too: no argument, unknown command, `-o` without a
value, too many arguments, and `build` on a `.mtyxc`.

## Order and size

Phase 0 is the gate: it landed as ~70 lines of Python (four builtins plus VM
plumbing) and four generated rows in `bootstrap/builtins.mtyx`.  Phases 1-3 are the substance: paths
~80 lines, `build`/`check`/dispatch ~350 lines including the summary blocks,
against `cli.py`'s managed subset (the 1,162 lines include ~250 lines of
`native`/`llvm` dispatch and ~200 lines of static help/version text).
Phases 4-5 are small but depend on the formatter.  Phase 6 is the VM
milestone, not a CLI milestone.

## Risks

* **Language surface.** Every new builtin changes what a program can call and
  what the module suggestions list; the three tables must move together and
  the semantic fixtures will catch a mismatch, but only if they are run.
* **Binary writes.** A single newline translation or UTF-8 round trip breaks
  the image; the byte-for-byte comparison is the only acceptable evidence.
* **Timestamps.** Without an ISO formatter, a `build` is reproducible only
  through `MUTYX_COMPILED_AT`; that is honest for the harness but must be
  documented in the CLI help rather than hidden.
* **Path separators.** The includes port is `/`-only by design; a CLI that
  echoes Windows `\` paths back into the compiler will fail to find includes.
  Normalise at the boundary and test both spellings of the same file.
