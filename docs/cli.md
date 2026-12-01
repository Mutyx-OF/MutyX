# MutyX CLI

Entry points:

```bash
python mutyx.py <command> [arguments]   # from a source checkout
mutyx <command> [arguments]             # after: pip install -e .
```

## Commands

### `mutyx build <file.mtyx> [-o <path>]`

Compiles source to a `.mtyxc` image. The default output is the source path with
the extension replaced (`hello.mtyx` → `hello.mtyxc`).

```
$ mutyx build hello.mtyx
MUTYX BUILD OK
  source    : hello.mtyx
  bytecode  : hello.mtyxc (367 bytes)
  functions : 1
  constants : 2
```

Compilation failures print the diagnostics (with source line and caret) to
stderr and exit with code 1. A `.mtyxc` input is rejected with a usage error.

### `mutyx run <file>`

Accepts either a source file or a bytecode file:

* `.mtyx` — compiled in memory, then executed. **No** `.mtyxc` is written.
* `.mtyxc` — loaded and fully verified, then executed.

Everything after the file is the program's own command line, available through
`system.args()`: it is not parsed as a CLI option, so a program can receive
`-o` or `--help` unchanged. `--no-color` is the one exception, because the CLI
removes it from the whole command line as a global option.

```
$ mutyx run greet.mtyx Ada "two words"
3
Hello, Ada
```

```mutyx
include collections
include core
include system

entity values = system.args()
display core.to_text(collections.length(values))
display "Hello, " + values[0]
```

Only the program's own output is printed.

```
$ mutyx run hello.mtyx
Welcome to MutyX!
MutyX Developer
$ mutyx run hello.mtyxc
Welcome to MutyX!
MutyX Developer
```

The program's exit code is propagated (`system.exit(7)` → shell status 7).
A runtime failure prints a `MUTYX RUNTIME ERROR` block and exits 1. A corrupted
image prints a `MUTYX LOADER ERROR` block and exits 1.

### `mutyx check <file.mtyx>`

Runs the full front end without generating bytecode.

```
$ mutyx check hello.mtyx
MUTYX CHECK OK
  hello.mtyx: no problems found.
```

Type errors are printed and the command exits 1.

### `mutyx inspect <file> [-f N]`

Shows the verified bytecode listing. A `.mtyx` input is compiled in memory
(nothing is written); a `.mtyxc` input is decoded and verified first.

```
$ mutyx inspect examples/hello.mtyx
MUTYX INSPECT
  file       : examples/hello.mtyx
  format     : 1.1
  runtime    : 1.1
  entry      : #0 __script__
  functions  : 1
  constants  : 2
  code bytes : 17
  source     : hello.mtyx

function #0 __script__ (script, arity=0, returns=Void, locals=1, stack=1)
  0000  CONST          const[0] = 'MutyX Developer' ; line 1
  0003  STORE          slot 0                       ; line 1
  0006  CONST          const[1] = 'Welcome to MutyX!' ; line 3
  0009  DISPLAY        type Text                    ; line 3
  ...
```

`-f/--function <n>` limits the listing to one function and rejects an invalid
index. Compile/load failures exit 1; usage errors exit 2.

### `mutyx native <build|build64|demo|demo64|info|run|run64>`

Systems-mode commands:

* `native build` compiles the supported subset to i386 machine code and links
  it with the i386 kernel/runtime object.
* `native build64` compiles the same subset for x86_64 long mode (8-byte
  frames; values/pointers still 32-bit) and links it with the long-mode kernel
  object.
* `native demo` writes the older hand-encoded i386 banner image; `native demo64`
  writes the standalone long-mode entry image.

```
$ mutyx native build64 examples/systems/native_hello.mtyx -o hello-x86_64.elf
MUTYX NATIVE BUILD OK
  source    : examples/systems/native_hello.mtyx
  image     : hello-x86_64.elf (4960 bytes)
  target    : x86_64 long mode (entered from a 32-bit multiboot stub)
  entry     : 0x00100010
  code      : 229 bytes
  data      : 64 bytes
```

```
$ mutyx native build examples/systems/native_hello.mtyx -o hello.elf
MUTYX NATIVE BUILD OK
  source    : examples/systems/native_hello.mtyx
  image     : hello.elf (4816 bytes)
  target    : i386 / ELF32 multiboot v1
  entry     : 0x00100010
  code      : 229 bytes
  data      : 64 bytes
```

* `native info <image>` re-validates the ELF/multiboot structure and prints it.
* `native run <file.mtyx>` compiles and boots an i386 program; `native run64
  <file.mtyx>` does the same in 64-bit long mode. With no file, they boot their
  respective demo images.
* QEMU is found via `MUTYX_QEMU`, then `PATH`, then `C:\Program Files\qemu`.
  The emulator is stopped as soon as the expected marker appears.
* Compiler diagnostics exit 1; missing QEMU, a damaged image or a missing halt
  marker exit 1; usage errors exit 2.
* Native Numbers are 32-bit signed. Text values, structures, lists and imports
  are rejected with `MTX5002`; image damage is `MTX5001`; code-generation
  failures are `MTX5003`.

### `mutyx llvm <build|run|ir|info>`

Native output through LLVM (Systems mode is paused). The command reuses the
managed front end, lowers to LLVM IR and asks clang/lld for an executable.

```
$ mutyx llvm build hello.mtyx
MUTYX LLVM BUILD OK
  source  : hello.mtyx
  target  : Windows x86_64 (PE32+ console executable)
  triple  : x86_64-w64-windows-gnu
  binary  : hello.exe (12288 bytes)
  clang   : C:\msys64\clang64\bin\clang.exe
```

| Subcommand | Meaning |
| --- | --- |
| `llvm build <file.mtyx>` | Compile to a native executable for the selected target |
| `llvm run <file.mtyx>` | Build for the host and run it immediately (exit code is propagated) |
| `llvm ir <file.mtyx>` | Print the LLVM IR, or write it with `-o` (no toolchain needed) |
| `llvm info` | Show the discovered clang/lld and the supported targets |

| Option | Meaning |
| --- | --- |
| `-o`, `--output <path>` | Output path (default: source name + target suffix) |
| `--target windows\|linux\|freebsd`, `-t <name>` | Target OS (default: host) |
| `--keep-ir` | Keep the generated `.ll` next to the binary |

```
$ mutyx llvm build examples/hello.mtyx --target linux -o hello
$ mutyx llvm build examples/hello.mtyx --target freebsd -o hello
$ mutyx llvm ir examples/functions.mtyx
```

* A missing toolchain is `MTX5003` with installation instructions.
* Constructs the back end does not implement yet (lists, structures,
  `loop each`, most stdlib functions) are `MTX5002` with a suggestion.
* `llvm run` refuses to execute a binary built for another operating system.
* Linux and FreeBSD output is freestanding and static; Windows output is a
  console PE that imports kernel32 only.

Details and the supported subset: [`docs/llvm.md`](llvm.md).

### `mutyx version`

```
MUTYX 0.5.0
Managed language - compiler, bytecode and virtual machine

Language version : 0.3.0
Runtime          : MutyX VM 1.1.0
Bytecode format  : 1.1
Managed mode     : available (this toolchain)
LLVM backend     : native Windows/Linux/FreeBSD executables (needs clang)
Systems mode     : compiled i386 and 64-bit long-mode subsets (paused)
Vareon OS        : not started (requires MutyX Systems first)
```

### `mutyx help`

Usage, command list and options. Also shown when no command is given.

## Options

| Option | Applies to | Meaning |
| --- | --- | --- |
| `-o`, `--output <path>` | `build` | Write the image elsewhere |
| `--no-color` | all | Disable ANSI colour |

Colour is only used when stdout is a terminal. `NO_COLOR` and `MUTYX_NO_COLOR`
disable it; `MUTYX_FORCE_COLOR` enables it. The CLI reconfigures its streams to
UTF-8, so output is identical across console code pages.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | success (including `check` with no diagnostics) |
| `1` | compile error, load error, runtime error, or I/O failure |
| `2` | usage error (unknown command, wrong number of files, wrong extension) |
| other | the value passed to `system.exit(code)` |

## Environment

| Variable | Effect |
| --- | --- |
| `MUTYX_FS_ROOT` | Sandbox `filesystem.*` paths to this directory tree |
| `MUTYX_CLANG` | Full path to clang for `mutyx llvm` (otherwise discovered) |
| `MUTYX_QEMU` | Full path to `qemu-system-x86_64` for `mutyx native` |
| `NO_COLOR`, `MUTYX_NO_COLOR` | Disable colour |
| `MUTYX_FORCE_COLOR` | Force colour |

## Interactive programs and Windows launchers

`mutyx run` hands standard input to the program, so interactive MutyX
programs work in any terminal. The repository ships two Windows launchers
(CRLF batch files, no registry changes required):

| File | Use |
| --- | --- |
| `calculator.cmd` | Double-click to open the MutyX Calculator in a console window. |
| `run-mtyx.cmd` | Drag a `.mtyx` file onto it (or pass a path) to run that program. |

Both pause before closing so a double-clicked window stays readable; set
`MUTYX_NO_PAUSE=1` to skip the pause (used by the automated tests). They use
`py -3` when the Windows launcher exists and fall back to `python`, and they
`cd` to the project directory first, so they work from any location.

```bat
rem Run any MutyX file by double-click or drag & drop
run-mtyx.cmd C:\work\hello.mtyx
```

To make `.mtyx` files open with double-click, use Explorer's
**Open with → Choose another app → run-mtyx.cmd**. MutyX never edits the
registry itself.

## Planned commands (not implemented in 0.3)

`clean`, `format`, `debug`, `package` are future milestones (0.5+/1.0). They
are **not** accepted by this CLI; using them prints the unknown-command error,
which keeps the toolchain honest. (`inspect` was delivered in 0.2.)
