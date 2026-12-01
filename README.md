# MutyX

**A statically typed language with its own compiler, bytecode, virtual machine, GUI toolkit, and native LLVM back end.**

MutyX is an active language and toolchain project. Its managed compiler, VM, and CLI have MutyX implementations under `bootstrap/`; Python remains the development reference and host for parts of the standard library. The separate experimental Systems compiler targets low-level x86. MutyX is not yet 100% self-hosted.

- Source: `.mtyx`
- Project version: `0.5.0`
- Language compatibility version: `0.3.0`
- Python development requirement: `3.10+`

## Ready-to-run 3D pagoda

This release includes a native Windows OpenGL voxel garden written in MutyX. It renders a five-story pagoda, a sculpted island, trees, a torii gate, a pond, a bridge, and drifting petals as real depth-tested 3D cubes. The packaged executable uses the Windows OpenGL 1.1 system library; the scene has no external asset dependencies.

Run `build/pagoda.exe`, or build it from source:

```powershell
python mutyx.py llvm build gui/pagoda.mtyx --gui -o build/pagoda.exe
```

**Controls:** drag with the left mouse button to orbit; use the mouse wheel to zoom; click Day, Sunset, or Night in the upper-right corner. Arrow keys orbit, WASD pans, `+`/`-` zoom, `1`/`2`/`3` select lighting, and Escape closes the window.

### Screenshots

| Day | Sunset | Night |
| --- | --- | --- |
| ![Pagoda garden in daylight](screenshots/pagoda-day.png) | ![Pagoda garden at sunset](screenshots/pagoda-sunset.png) | ![Pagoda garden at night](screenshots/pagoda-night.png) |

The MutyX scene source is [`gui/pagoda.mtyx`](gui/pagoda.mtyx); renderer notes and API details are in [`docs/graphics3d.md`](docs/graphics3d.md).

## Self-hosting progress

**Managed compiler/CLI/VM: 58.2% line-weighted coverage (6,469 of 11,120 reference Python lines). Whole-repository self-hosting estimate: 31.9%.** These are the latest tracked line-coverage figures, not a claim that the entire language implementation has left Python. The compiler pipeline can self-compile and native MutyX builds a second-generation CLI. The remaining gaps include Python-hosted standard-library implementations, native/runtime host code, and unsupported language/backend features. The GPU/OpenGL driver is a host integration and is not counted as a pure-MutyX port.

See [`docs/status.md`](docs/status.md) for scope, evidence, and known gaps, and [`docs/testing.md`](docs/testing.md) for verification limits.

## Language and toolchain

The managed language includes a hand-written lexer, parser, semantic analysis, IR, versioned bytecode reader/writer/verifier, and stack VM with a managed heap and tracing collector. It supports tasks, recursion, scoped variables, control flow, lists, structures, and runtime/compiler diagnostics.

The LLVM back end uses Clang and LLD to build native Windows executables and cross-build Linux and FreeBSD targets. It supports a documented language subset and rejects unsupported constructs with diagnostics. Native Windows GUI programs use Win32/GDI; `graphics3d` adds OpenGL 1.1 rendering on Windows. See [`docs/llvm.md`](docs/llvm.md) for requirements and limitations.

The `gui/` directory also includes a MutyX GUI toolkit, calculator, scientific calculator, desktop shell, and the pagoda scene. The experimental Systems toolchain provides a separate x86 compiler and image builder; it is not a replacement for the managed VM.

## Quick start

Python 3.10 or newer is needed for the source checkout and managed runtime. The packaged `build/pagoda.exe` is a native Windows application and does not require Python to launch.

```bash
python mutyx.py version
python mutyx.py help
python mutyx.py check gui/pagoda.mtyx
python mutyx.py run gui/pagoda.mtyx
```

Build a managed bytecode image:

```bash
python mutyx.py build path/to/program.mtyx -o build/program.mtyxc
python mutyx.py run build/program.mtyxc
```

Run other GUI examples with `python mutyx.py run gui/demo.mtyx` or `python mutyx.py run gui/calculator.mtyx`. Managed GUI applications need Tk and a graphical desktop session.

## Example

```mutyx
entity username = "MutyX Developer"
display "Welcome to MutyX!"
display username

entity age = 20
when age >= 18 {
    display "Access granted"
} else {
    display "Access denied"
}

task multiply(a: Number, b: Number) -> Number {
    return a * b
}
display multiply(5, 10)
```

The language uses `entity` for variable declarations, `task` for functions, `display` for output, and `when`/`elsewhen`/`else` for branching. See [`docs/language.md`](docs/language.md).

## Repository guide

- `bootstrap/` ? MutyX implementations of compiler, CLI, VM, LLVM, and Systems components
- `compiler/`, `runtime/`, `stdlib/` ? Python reference implementation and host integrations
- `gui/` ? MutyX applications, including the pagoda garden
- `systems/` ? experimental freestanding x86 toolchain
- `docs/` ? architecture, language, runtime, CLI, graphics, and status documentation
- `tests/` ? differential, runtime, native build, and CLI checks
- `build/` ? ready-to-run pagoda executable and bytecode image
- `screenshots/` ? day, sunset, and night captures of the pagoda

## Documentation

| Document | Description |
| --- | --- |
| [`docs/tutorial.md`](docs/tutorial.md) | Hands-on language tutorial |
| [`docs/language.md`](docs/language.md) | Syntax, types, operators, and built-ins |
| [`docs/architecture.md`](docs/architecture.md) | Compiler and runtime design |
| [`docs/bytecode.md`](docs/bytecode.md) | `.mtyxc` format and verification |
| [`docs/vm.md`](docs/vm.md) | Virtual machine, heap, and garbage collector |
| [`docs/cli.md`](docs/cli.md) | CLI commands and options |
| [`docs/gui.md`](docs/gui.md) | GUI toolkit and included applications |
| [`docs/graphics3d.md`](docs/graphics3d.md) | OpenGL 3D renderer and pagoda controls |
| [`docs/llvm.md`](docs/llvm.md) | LLVM targets, requirements, and feature limits |
| [`docs/status.md`](docs/status.md) | Current implementation status and remaining work |
| [`docs/testing.md`](docs/testing.md) | Test coverage and verification record |
| [`systems/README.md`](systems/README.md) | Experimental Systems backend |
