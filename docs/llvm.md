# The MutyX LLVM back end

MutyX Systems (the hand-written x86 encoder, linker and kernel entry) is
**paused**. The language still needs real native output, so MutyX now has a
second, independent native path built on LLVM:

```
.mtyx source
   │  compiler/lexer.py, compiler/parser.py       (unchanged front end)
   ▼
annotated AST  (compiler/semantic.py, full type checking)
   │  compiler/llvm/backend.py                    LLVM lowering
   ▼
LLVM IR text  (.ll)
   │  compiler/llvm/toolchain.py + clang + lld
   ▼
native executable:  Windows PE32+  ·  Linux ELF  ·  FreeBSD ELF
```

Managed mode is untouched: `mutyx build` still produces `.mtyxc` and `mutyx run`
still executes the MutyX VM. Native output is a separate command family and
never changes the managed formats.

This is the "temporary LLVM native back end" the master prompt allows, and it
is documented as a dependency: **building a native executable requires an
installed LLVM toolchain (clang + lld)**. The long-term goal of an independent
MutyX toolchain remains; nothing managed depends on LLVM.

## Commands

```bash
mutyx llvm info                                     # toolchain and targets
mutyx llvm ir hello.mtyx                            # print the LLVM IR
mutyx llvm ir hello.mtyx -o hello.ll                # write it to a file
mutyx llvm build hello.mtyx                         # hello.exe (on Windows)
mutyx llvm build hello.mtyx --target linux -o hello
mutyx llvm build hello.mtyx --target freebsd -o hello
mutyx llvm build hello.mtyx --keep-ir               # also save hello.ll
mutyx llvm run hello.mtyx                           # build + run (host target)
```

Options:

| Option | Meaning |
| --- | --- |
| `-o`, `--output <path>` | Output path (default: source name + target suffix) |
| `--target windows\|linux\|freebsd` | Target operating system (default: host) |
| `-t <name>` | Short form of `--target` |
| `--keep-ir` | Keep the generated `.ll` next to the binary |
| `--gui` | Windows only: link the desktop subsystem (no console window) for a `window.open` program |

`llvm run` refuses to run a binary built for a different operating system; use
`llvm build` and copy the file to that system.

## Targets

| `--target` | Triple | Output | Runtime I/O |
| --- | --- | --- | --- |
| `windows` | `x86_64-w64-windows-gnu` | PE32+ `.exe` | `GetStdHandle` + `WriteFile` (kernel32) |
| `linux` | `x86_64-unknown-linux-gnu` | static ELF | raw `syscall` (`write`=1, `exit`=60) |
| `freebsd` | `x86_64-unknown-freebsd` | static ELF | raw `syscall` (`write`=4, `exit`=1) |

The Linux and FreeBSD binaries are freestanding and fully static: they link
with `lld` alone, need no target sysroot and no libc. The Windows target links
against `kernel32` with the mingw-w64 import libraries that ship with clang
(MSYS2 clang64/ucrt64/mingw64 or an LLVM install).

## Toolchain discovery

`mutyx` looks for clang in this order:

1. `MUTYX_CLANG` (full path to the compiler).
2. `clang` on `PATH`.
3. `%ProgramFiles%\LLVM\bin\clang.exe`, `%ProgramFiles(x86)%\LLVM\bin\clang.exe`.
4. `C:\msys64\clang64\bin\clang.exe`, `ucrt64`, `mingw64`.
5. `/usr/bin/clang`, `/usr/local/bin/clang`.

`lld` is found next to clang and passed with `-fuse-ld=lld`. When nothing is
installed, `llvm build` fails with `MTX5003` and prints installation
instructions instead of pretending to build.

Install examples:

```powershell
winget install LLVM.LLVM
```

```bash
pacman -S mingw-w64-clang-x86_64-clang mingw-w64-clang-x86_64-lld
```

## Language surface

Implemented natively, with the same type rules as managed mode:

| Area | Native support |
| --- | --- |
| Types | `Number` (signed 64-bit), `Decimal` (IEEE-754 double), `Text`, `Boolean`, `Void` |
| Variables | `entity`, explicit types, inference, assignment, compound assignment |
| Operators | `+ - * / %`, comparisons, `and`/`or` (short-circuit), `not`, unary `-`, bitwise `& \| ^ << >> ~` |
| Control flow | `when`/`elsewhen`/`else`, counted and infinite `loop`, `break`, `continue` |
| Tasks | parameters, return values, forward references, recursion |
| Text | `+` concatenation, `==`/`!=`/`<`/`<=`/`>`/`>=`, `length`, `trim`, `slice`, `char_at`, `code_at`, `from_code`, `from_codes`, `starts_with`, `ends_with`, `contains`, `index_of`, printing |
| Input | `core.read_line` - one line, CRLF stripped, `""` at end of input |
| Lists | literals, indexing, element assignment, `loop each`, `collections.length`, `collections.push`, `display`/`core.to_text`; element types `Number`, `Decimal`, `Text`, `Boolean`, structures |
| Structures | construction, field read, field assignment (including `+=`), nested access, parameters, returns, lists of structures. `display` of a structure is `MTX5002`. |
| Files | `filesystem.exists`, `filesystem.read_bytes` (bytes as `Number[]`, `MTX4006` on failure, 5 MiB limit taken from `runtime/limits.py` so managed mode fails at the same size) |
| Video | `system.blit(frame, width, height)`: ANSI truecolour cells, `0xRRGGBB` per pixel |
| Cell frames | `system.blit_cells(codes, styles, width, height)`: 256-colour character cells written straight to stdout with no Text allocated. Every code point 1..0x10FFFF is encoded as UTF-8 in both modes |
| Desktop windows | The eighteen `window` calls (`open`, `close`, `frameless`/`drag` for a borderless window,
`opacity` for a translucent one, `fill`, `round`, `ring`, `line`, `text`, `text_width`, `text_height`, `present`, `event`, `mouse_x`, `mouse_y`, `closed`, `visible`) create a real Win32 window with a GDI back buffer, drawn with Segoe UI at the monitor's DPI, with antialiased rounded shapes. Windows targets only: Linux/FreeBSD binaries compile and panic with `MTX4006` at `window.open`. `--gui` links the desktop subsystem. The runtime is freestanding, so the Win32 and GDI entry points, `WNDCLASSA`/`MSG`/`BITMAPINFO` layouts and the window procedure are declared by hand, exactly like the console and socket layers |
| Output | `display` for every supported type, `core.write` without a newline |
| Builtins | `core.to_text`, `core.write`, `core.read_line`, `core.to_number`, `core.to_decimal`, `core.assert`, `core.gc`, `text.length`, `text.trim`, `text.slice`, `text.char_at`, `text.code_at`, `text.from_code`, `text.from_codes`, `text.starts_with`, `text.ends_with`, `text.contains`, `text.index_of`, `text.split`, `collections.length`, `collections.push`, `collections.join`, `math.abs`, `math.min`, `math.max`, `math.pi`, `math.floor`, `math.ceil`, `math.round`, `math.sqrt`, `time.millis`, `time.sleep`, `system.read_key`, `system.is_console`, `system.console_width`, `system.console_height`, `system.env`, `system.blit_cells`, `window.open`/`close`/`fill`/`round`/`ring`/`line`/`text`/`text_width`/`text_height`/`present`/`event`/`mouse_x`/`mouse_y`/`closed`/`visible`, `networking.listen`, `networking.listen_public`, `networking.port`, `networking.accept`, `networking.connect`, `networking.send`, `networking.recv`, `networking.address`, `networking.close` |

Rejected with `MTX5002` (never silently mismatched with managed mode):

* lists of lists;
* `display` of a structure or of a list of structures (print the fields
  instead - the native runtime carries no field names);
* every standard-library function not listed above (`math.pow`,
  `collections.sort_numbers`, `filesystem.write_text`, `random.*`,
  `time.now`, `system.os`, ...).

The message names the construct and lists the supported builtins. Managed mode
(`mutyx run`) still supports the whole language.

## Semantics that matter

* **Integer overflow is checked.** `+`, `-`, `*` and unary `-` use
  `llvm.s{add,sub,mul}.with.overflow.i64`; an overflow prints
  `MTX4003: Number overflow` and exits 1, like the VM.
* **Division always produces `Decimal`** (MutyX rule), and a zero divisor of
  `/` or `%` prints `MTX4001` and exits 1. Only those two operators check for
  zero: `2.5 + 0.0` and `2.5 * 0.0` are ordinary arithmetic, exactly as in the
  VM. (Phase 16 lowered a zero guard in front of *every* `Decimal` operation,
  so `x + 0.0` panicked; fixed in Phase 17.)
* **`%` on `Number`** is `srem` with an explicit `-1` case, because
  `INT64_MIN % -1` faults on x86-64. MutyX (like Python) says the result is
  `0`, so the back end branches there instead of letting the CPU trap.
* **Lists are reference values.** A literal allocates a header (`length`,
  `capacity`, element kind) plus an element block of `i64` slots, so
  `entity ys = xs` aliases and a task receives the same list. Growth replaces
  the element block, never the header, so aliases stay valid.
* **List indices are checked** (`MTX4013`), like the VM; the native message is
  fixed text, so it omits the index and length the VM interpolates.
* **List display matches the VM's shape**: `[1, 20, 30]`, with Text elements
  quoted and escaped (`["alpha", "beta"]`), Decimals through the native
  formatter, and `true`/`false` for Booleans.
* **Text ranges are checked**: an out-of-range `text.char_at` or `text.slice`
  prints `MTX4009` and exits 1, like the VM. The native message is a fixed
  string (no formatted index/length) but carries the same code.
* **Newlines are LF.** `display` writes `\n` directly; the VM's output goes
  through Python's text layer, which turns `\n` into CRLF on Windows. A
  terminal looks the same either way, but a redirected file on Windows differs
  in its line endings.
* **`Number` widens to `Decimal`** in assignments, arguments and returns
  exactly where the managed checker allows it.
* **Booleans short-circuit** through real branches and a `phi`, not by
  evaluating both sides.
* **Text is immutable** and NUL-terminated; concatenation allocates.
* **Structures are one arena block** of `i64` field slots in declaration
  order. The analyser already knows each field index, so access is a
  `getelementptr inbounds i64` plus `load`/`store` - no runtime call. A list of
  structures stores the pointer in each element.
* **Bitwise operators wrap** into the signed 64-bit range (`&`, `|`, `^`, `~`,
  `<<`); `>>` is arithmetic. A shift count outside 0..63 branches to
  `MTX4011`, because LLVM treats an out-of-range shift as poison rather than an
  error.
* **`text.from_code` takes 1..127 only** and `text.code_at` returns one of
  those, in both modes. Native Text is UTF-8 bytes and managed Text counts code
  points, so a code   above 127 would be a different value on each side (and code
  0 would truncate the native string). Both raise `MTX4011` instead.
* **A game loop can be written natively**: `time.millis`/`time.sleep`
  (`QueryPerformanceCounter` anchored once to `GetSystemTimeAsFileTime`, so
  the value is Unix epoch milliseconds with sub-millisecond resolution, not
  the 15.6 ms `GetTickCount` tick; `Sleep`, or the `clock_gettime`/
  `nanosleep` syscalls),
  `system.is_console` (`GetConsoleMode`), `system.console_width`/`console_height`
  (`GetConsoleScreenBufferInfo` on Windows, `TIOCGWINSZ` on the ELF targets,
  80x24 whenever stdout is a pipe so both modes agree), `system.read_key` (polling
  `ReadConsoleInputA`, never blocking, `""` when stdin is not a console) and
  `system.env` (`GetEnvironmentVariableA`). Keys are lower-case names -
  `"w"`, `"left"`, `"escape"` - so a program never sees raw scan codes.
  On the ELF targets `read_key` returns `""` and `env` returns `""`:
  there is no console layer and no environment plumbed through `_start` yet.
* **`Decimal` to `Number` is explicit**: `math.floor`, `math.ceil` and
  `math.round` now lower natively (`mutyx_floor`/`mutyx_ceil`/`mutyx_round`).
  `round` follows the VM, which is Python - halves go to the even neighbour,
  not away from zero - and a non-finite operand is `MTX4010` in both modes.
* **Memory** comes from a static 64 MiB arena in the runtime. There is no
  `free` and no collector, so Text, list and structure temporaries accumulate;
  exhausting the arena prints `native arena exhausted` and exits 70. Both
  numbers live in `runtime/limits.py`: 64 MiB of arena and a 5 MiB
  `filesystem.read_bytes` limit, because 5 MiB of bytes still owns ~40 MiB of
  `Number[]` elements plus ~16 MiB of growth buffers. The limit is checked, so
  a larger file fails with `MTX4006` instead of dying on the arena. A native
  allocator/GC is future work and is *not* claimed.
* **Decimal printing** uses six fractional digits with trailing zeros trimmed
  (`2.5`, `4.0`), and switches to exponential form outside `1e-4 … 1e18`. The
  VM prints host `repr(float64)`; results agree for ordinary values and can
  differ in the last digits for long fractions, so
  `core.to_text(math.sqrt(2.0))` prints `1.414214` here and
  `1.4142135623730951` under `mutyx run`. The *value* is bit-identical (see
  below); only its rendering is shorter.
* **`math.sqrt` is `llvm.sqrt.f64`**, not a libm call, so a native binary needs
  no math library. IEEE-754 square root is correctly rounded, which means it
  produces exactly the bits the VM's `math.sqrt` produces. Negative operands
  branch to `mutyx_panic_sqrt` before the instruction (`MTX4010`, as in the
  VM) instead of returning a NaN.
* **`core.gc()`** returns `0` natively: there is nothing to collect.
* **Runtime failures** use the managed codes (`MTX4001`, `MTX4003`, `MTX4005`,
  `MTX4007`) on stderr with exit status 1.

## Generated code

`mutyx llvm ir` shows the module. A slice of `examples/functions.mtyx`:

```llvm
define i64 @mutyx_task_1_multiply(i64 %p0, i64 %p1) {
entry:
  %locals = alloca [2 x i64], align 8
  %t1 = getelementptr inbounds [2 x i64], ptr %locals, i64 0, i64 0
  store i64 %p0, ptr %t1
  ...
  %t8 = call { i64, i1 } @llvm.smul.with.overflow.i64(i64 %t4, i64 %t6)
  %t9 = extractvalue { i64, i1 } %t8, 0
  %t10 = extractvalue { i64, i1 } %t8, 1
  br i1 %t10, label %overflow.fail7, label %arith.ok11
overflow.fail7:
  call void @mutyx_panic_overflow()
  unreachable
arith.ok11:
  ret i64 %t9
}
```

Design notes:

* **Slots, not SSA variables.** The semantic analyser already assigns frame
  slots, so the back end keeps one `[N x i64]` alloca per function and boxes
  every type through `i64` (`bitcast` for Decimal, `ptrtoint`/`inttoptr` for
  Text and lists, `zext`/`trunc` for Boolean). The same `_box_value` /
  `_unbox_value` pair feeds slots *and* list elements, so there is one boxing
  rule in the whole back end. Sibling scopes reuse slots safely, and no type is
  lost.
* **Opaque pointers.** String literals are `private unnamed_addr constant`;
  the module uses `ptr` throughout, so no `getelementptr` gymnastics are needed
  for literal addresses.
* **One module, three targets.** Only the target triple changes; the runtime C
  file compiles per target and contains the only `#if` in the system.
* **The front end is shared.** Lexer, parser, semantic analyser, diagnostics
  and type checker are the managed ones. Only lowering differs, so a program
  that type-checks for the VM lowers natively or is rejected with `MTX5002`.

## The calculator, natively

`examples/calculator.mtyx` is the project's non-trivial program: Text scanning,
`when`/`elsewhen` chains, two nested loops, tasks with parameters and returns,
Decimal arithmetic and error recovery. It needs the whole Text and input
surface, so it is the practical proof that the subset is usable:

```bash
python mutyx.py llvm build examples/calculator.mtyx -o build/calculator.exe
python mutyx.py llvm build examples/calculator.mtyx --target linux   -o build/calculator-linux
python mutyx.py llvm build examples/calculator.mtyx --target freebsd -o build/calculator-freebsd
```

```
==================================
       MUTYX CALCULATOR
==================================
calc> 2 + 3
5
calc> 10 / 4
2.5
calc> 2 + 3 * 4
20
calc> 1 + 0.0
1
calc> 1 / 0
Error: division by zero.
calc> abc + 1
Error: 'abc' is not a number.
calc> quit
Goodbye.
```

The native executable prints the same bytes as `mutyx run` for the same input,
except for the LF/CRLF difference above. `tests/test_llvm.py` builds it and
feeds it a scripted session on every Windows run of the suite.

## Review pass (Phase 17)

A fresh read of the Phase 16 back end found and fixed:

| Bug | Symptom | Fix |
| --- | --- | --- |
| Zero guard on every `Decimal` op | `2.5 + 0.0` and `2.5 * 0.0` panicked with `MTX4001`; the VM does not | guard only `/` (and `%`, where the runtime guards) |
| `INT64_MIN % -1` | `srem` traps (SIGFPE) where MutyX says `0` | branch on a `-1` divisor |
| Hardcoded panic lengths | `MTX4005` printed `assertion fail`, arena exhaustion lost its newline | measure with `strlen` instead of a literal byte count |
| Ordered `Decimal` `%` | one subtraction per quotient bit, `1e9 % 0.5` spun for billions of iterations | binary long division: log2(quotient) steps |

Simplifications: the unused `_type_name`/`_STATUS_NAMES` map and the unused
`TERMINATORS` tuple are gone, and `_coerce` no longer checks identity as well
as equality.

## Error codes

| Code | Meaning |
| --- | --- |
| `MTX5002` | Construct or builtin not implemented in the LLVM back end |
| `MTX5003` | Toolchain missing or clang/lld failed |

## Verification status

Verified on this machine (Windows, clang 22.1.7 + lld):

* Windows executables build and run; output matches managed mode for
  `hello.mtyx`, recursion, Text concatenation, `Decimal` arithmetic,
  comparisons, `text.length`, and Boolean display.
* `MTX4001` (division by zero) and `MTX4003` (overflow) panic with exit code 1.
* The **calculator example** builds natively and reproduces the managed output
  for a scripted session (`2 + 3`, `10 / 4`, `7 % 4`, `abc`, `quit`), including
  prompts, error messages and `Goodbye.`
* `text.trim`, `text.slice`, `text.char_at`, `text.starts_with`,
  `text.ends_with`, `text.contains` and `text.index_of` are exercised by that
  executable, and `core.read_line` reads a pipe to end of input.
* `build/calculator.exe` was also driven **interactively** in a real console
  session (not a pipe): typing `2 + 3` returned `5` and `10 / 4` returned
  `2.5` at the `calc> ` prompt, with the console echoing the typed line.
* `examples/lists.mtyx` (literals, `xs[0] = 1`, `loop each`, `collections.push`,
  `collections.length`, Text/Decimal/Boolean element kinds, list display and
  `core.to_text`) produces byte-identical output natively and in managed mode.
* Linux and FreeBSD cross builds produce valid static ELF64 x86-64 executables
  (magic, class, `ET_EXEC`, machine `0x3E`), for the calculator too.
* Bitwise operators, structures (including a field `+=`, a structure
  parameter/return and a list of structures) and `examples/framebuffer.mtyx`
  build and run natively with the expected output.
* `examples/wad_info.mtyx` parses a synthesised PWAD in both modes and prints
  the header identifier, lump count and every lump entry from the 16-byte
  directory - the first real binary format read by a native MutyX executable.
* `examples/doom_picture.mtyx` decodes a WAD's `PLAYPAL` into 256 colours and a
  `patch_t` picture into palette indices, then draws it: managed and native
  output are identical for a synthesised WAD, and a `test_llvm` case checks the
  red/green/blue cells in the ANSI frame.
* `examples/doom_map.mtyx` reads a map's `VERTEXES`/`THINGS`/`LINEDEFS`/`SECTORS`
  into structures and prints its geometry; managed and native output are equal
  and the automated case pins the exact block.
* `text.from_code`, `text.code_at` and the `filesystem.read_bytes` limit are
  checked in both modes and fail with the same `MTX4xxx` code; a WAD whose lump
  name holds a byte above 127 (`BAD\xc8NAME`) is handled, not fatal.
* 67 automated tests in `tests/test_llvm.py`, plus `tests/test_doom_port.py`
  for the translated DOOM modules under `doom/`.
* `doom/tables.mtyx` (16 385 table entries from `tables.c`) and
  `doom/fixed.mtyx` (`m_fixed.c`) produce byte-identical output natively and in
  managed mode.

Not verified:

* Linux and FreeBSD binaries were **not executed**: this machine has no
  Linux/FreeBSD host, no user-mode emulator (QEMU here is the system emulator
  only) and no kernel to boot them with. Only their ELF headers and structure
  were checked.
* No visual/terminal check of the FreeBSD binary's `.note` branding; it links
  with lld for the FreeBSD triple but hardware boot is untested.
* Native garbage collection and an arena-free allocator do not exist yet.
