# MutyX

**An original, statically typed programming language with its own compiler, bytecode format, virtual machine, GUI toolkit, and native compilation back ends.**

MutyX is a programming-language project built around two execution paths: a managed runtime for general application development, and an experimental freestanding Systems compiler for low-level x86 work. It also includes a MutyX-written desktop GUI toolkit and a small desktop shell.

The long-term vision is to use MutyX Systems as part of building **Vareon**, an independent operating system. Vareon itself has **not started**; the current repository is the language and toolchain.

- Source files: `.mtyx`
- Managed bytecode: `.mtyxc`
- Project version: `0.3.0`
- Python requirement: `3.10+`

## What is implemented

### Managed language and runtime

- Hand-written lexer, parser, AST, and static semantic/type analysis.
- Intermediate representation and a custom, versioned `.mtyxc` bytecode format.
- Bytecode loader and verifier.
- Stack-based MutyX virtual machine with explicit call frames.
- Tasks, recursion, scoped variables, control flow, typed lists, and structure values.
- Managed heap with tracing mark-and-sweep garbage collection.
- Runtime and compiler diagnostics with source locations.
- Standard-library modules for core operations, math, text, time, random, filesystem, system operations, collections, networking, and windows.

### Native compilation with LLVM

The LLVM back end reuses the MutyX front end, lowers supported MutyX programs to LLVM IR, and uses **clang + lld** to produce native executables.

Documented targets:

- Windows: PE32+ executable
- Linux: ELF executable
- FreeBSD: ELF executable

The native back end supports a defined subset of the language. Unsupported operations are rejected with diagnostics rather than silently compiled. The Windows GUI path is supported; the `window` module is not implemented for native Linux or FreeBSD targets.

### MutyX GUI and desktop

The `gui/` directory contains a small GUI toolkit written in MutyX. It draws pixel-based interfaces in real operating-system windows and handles keyboard and mouse input.

Included programs:

- `gui/demo.mtyx` — settings-style widget demo.
- `gui/calculator.mtyx` — graphical calculator.
- `gui/desktop.mtyx` — experimental desktop shell with a top bar, dock, clock, and movable application windows.
- `gui/canvas.mtyx`, `gui/theme.mtyx`, `gui/widgets.mtyx` — drawing, theme, and widget layers.
- `gui/desk.mtyx` — desktop model and window-management logic.

The managed GUI backend uses Tk. Native Windows GUI executables use Win32/GDI. The desktop shell is an application running on the host operating system; it is **not** the Vareon desktop.

### MutyX Systems (experimental, paused)

MutyX Systems is a separate freestanding execution model. Its hand-written x86 toolchain includes a Systems-specific checker, code generator, assembler, linker, ELF image writer, disassembler, and QEMU boot harness.

The current documented targets are:

- i386 protected mode.
- x86_64 long mode with 64-bit values, pointers, stack frames, and high virtual memory.

It supports a deliberately small low-level language subset, including `Pointer`, `unsafe` blocks, allocation, memory access, volatile access, and x86 port I/O. The compiled path does not use the managed VM or LLVM.

**Systems development is paused.** Interrupts, CPU exception handling, drivers, a paging API, and kernel services are not implemented. See [`systems/README.md`](systems/README.md) and [`docs/native.md`](docs/native.md).

## Quick start

You need Python 3.10 or newer. The managed compiler and VM use the Python standard library; no third-party Python packages are required for the managed path.

From the repository root:

```bash
python mutyx.py version
python mutyx.py help
```

Run the GUI demo in managed mode:

```bash
python mutyx.py run gui/demo.mtyx
```

Run the graphical calculator:

```bash
python mutyx.py run gui/calculator.mtyx
```

Run the desktop shell:

```bash
python mutyx.py run gui/desktop.mtyx
```

The GUI programs need a working Tk installation and a graphical desktop session.

## Build native executables with LLVM

Install an LLVM toolchain containing `clang` and `lld`. On Windows, one option is:

```powershell
winget install LLVM.LLVM
```

Check whether MutyX can find the toolchain:

```bash
python mutyx.py llvm info
```

Build a native executable for the host target:

```bash
python mutyx.py llvm build gui/calculator.mtyx -o build/calculator.exe
```

Build a Windows GUI executable without a console window:

```bash
python mutyx.py llvm build gui/demo.mtyx --gui -o build/demo.exe
```

Cross-compile a supported program:

```bash
python mutyx.py llvm build path/to/program.mtyx --target linux -o build/program
python mutyx.py llvm build path/to/program.mtyx --target freebsd -o build/program
```

Inspect generated LLVM IR or build and run for the host:

```bash
python mutyx.py llvm ir path/to/program.mtyx
python mutyx.py llvm run path/to/program.mtyx
```

Native support is not identical to the managed standard library. Consult [`docs/llvm.md`](docs/llvm.md) for supported features, target details, toolchain requirements, and known limitations. Cross-compiling an executable does not by itself prove that it has been run successfully on the target operating system.

## Managed compiler commands

The CLI also provides the managed bytecode workflow:

```bash
python mutyx.py build path/to/program.mtyx
python mutyx.py run path/to/program.mtyx
python mutyx.py run path/to/program.mtyxc
python mutyx.py check path/to/program.mtyx
python mutyx.py inspect path/to/program.mtyx
python mutyx.py version
python mutyx.py help
```

- `build` compiles source to `.mtyxc`.
- `run` compiles and executes `.mtyx`, or loads and executes verified `.mtyxc`.
- `check` performs front-end and type checks without emitting bytecode.
- `inspect` displays program/bytecode information.

You can optionally install the command-line entry point:

```bash
pip install -e .
mutyx version
```

## Language example

```mutyx
entity username = "MutyX Developer"
display "Welcome to MutyX!"
display username

entity age = 20

when age >= 18 {
    display "Access granted"
} elsewhen age >= 13 {
    display "Teen access"
} else {
    display "Access denied"
}

task multiply(a: Number, b: Number) -> Number {
    return a * b
}

display multiply(5, 10)
```

The language uses `entity` for variable declarations, `task` for functions, `display` for output, `when` / `elsewhen` / `else` for branching, and `loop` for repetition. The full grammar and type rules are documented in [`docs/language.md`](docs/language.md).

## Repository structure

```text
MutyX/
├── compiler/          # lexer, parser, AST, type analysis, IR, bytecode, code generation
│   └── llvm/          # LLVM IR lowering and native toolchain integration
├── runtime/           # bytecode loader, VM, managed heap, garbage collector
├── stdlib/            # built-in modules, including collections, networking and window
├── gui/               # MutyX GUI toolkit, apps, and desktop shell
├── systems/           # experimental freestanding x86 compiler and runtime
├── docs/              # language, architecture, GUI, native and runtime documentation
├── build/             # build utilities/output area
├── cli.py             # command-line interface
├── mutyx.py           # source-checkout launcher
└── pyproject.toml      # package metadata and console-script entry point
```

## Documentation

| Document | Description |
| --- | --- |
| [`docs/language.md`](docs/language.md) | Language syntax, grammar, types, operators, and standard library |
| [`docs/architecture.md`](docs/architecture.md) | Compiler and runtime architecture |
| [`docs/bytecode.md`](docs/bytecode.md) | `.mtyxc` format and verification |
| [`docs/vm.md`](docs/vm.md) | Virtual machine, memory management, and runtime |
| [`docs/cli.md`](docs/cli.md) | CLI commands and options |
| [`docs/gui.md`](docs/gui.md) | MutyX GUI toolkit and included applications |
| [`docs/window.md`](docs/window.md) | Window API and managed/native Windows back ends |
| [`docs/desktop.md`](docs/desktop.md) | Experimental MutyX desktop shell |
| [`docs/llvm.md`](docs/llvm.md) | LLVM back end, targets, supported subset, and limitations |
| [`docs/native.md`](docs/native.md) | MutyX Systems native compiler |
| [`docs/networking.md`](docs/networking.md) | Networking module |
| [`docs/status.md`](docs/status.md) | Current implementation status and roadmap |
| [`docs/testing.md`](docs/testing.md) | Test inventory and test instructions |
| [`systems/README.md`](systems/README.md) | MutyX Systems architecture and paused status |

## Current limitations and project status

MutyX is an active experimental project, not a stable 1.0 language release.

- The LLVM back end supports a subset of MutyX; some structures and standard-library operations remain unsupported natively.
- The native GUI backend is Windows-specific. Managed GUI operation depends on Tk and a graphical session.
- MutyX Systems is paused and does not yet provide the hardware support or kernel services needed for an operating system.
- Vareon has not started.
- The project has no declared top-level open-source licence in the supplied repository snapshot. Check the licensing of any bundled or third-party code before redistributing it.

The repository's status and testing documents contain different historical test totals. This README intentionally does not advertise a single test count; consult [`docs/status.md`](docs/status.md) and [`docs/testing.md`](docs/testing.md), and run the test command documented there against the complete development checkout.

## Roadmap

The documented direction includes:

1. Expand and stabilise the managed language and standard library.
2. Improve the LLVM native backend and broaden native feature coverage.
3. Add developer tooling such as optimisation, debugging, formatting, and package support.
4. Resume MutyX Systems work, beginning with CPU exceptions and a panic path.
5. Work toward Vareon only after the required systems foundations exist.

## Project vision

MutyX aims to be more than a syntax experiment: it is being developed as a language with its own compiler pipeline, bytecode, runtime, GUI layer, and native compilation paths. The longer-term goal is to make MutyX capable of systems development and eventually contribute to the creation of **Vareon**.

Contributions, bug reports, and technical feedback are welcome. Please describe the exact command, platform, and MutyX source involved when reporting a problem.
