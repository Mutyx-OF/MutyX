# MutyX Systems

> **Status: paused (Phase 16).** Everything described here still works and is
> still covered by the test suite, but no new OS work is being done. Native
> output moved to the LLVM back end (`docs/llvm.md`), which produces Windows,
> Linux and FreeBSD executables. Resume here with the IDT, CPU exceptions and a
> panic path when the Systems track is unpaused.

MutyX Systems is the second execution model described in the master plan:

```
.mtyx source
   -> Systems checker (separate from managed semantics)
   -> native code generator
   -> relocatable object
   -> linker (+ kernel/runtime object)
   -> bootable ELF32 multiboot image -> QEMU
```

## Current state (Phases 9–15)

**MutyX source compiles to native x86 machine code and boots.** There is no VM
and no interpreter in the compiled path. Two targets exist:

* `native build` — i386 protected mode with 32-bit values.
* `native build64` — 64-bit long mode with 64-bit values, pointers and frames.
  The heap and stack are mapped above 4 GiB.

```bash
python mutyx.py native build examples/systems/native_hello.mtyx
python mutyx.py native run examples/systems/native_hello.mtyx
python mutyx.py native build64 examples/systems/native_hello.mtyx
python mutyx.py native run64 examples/systems/native_memory.mtyx
python mutyx.py native disasm examples/systems/native_hello.mtyx --target x86_64
```

| Path | What it does |
| --- | --- |
| `compiler/checker.py` | Systems-only static check: Number/Boolean/Pointer, tasks, control flow, unsafe rules, per-target Number range |
| `compiler/codegen.py` | lowers checked AST to 32-bit or REX.W machine instructions and relocatable code/data |
| `compiler/abi.py` | documented i386 and x86_64 calling conventions and frame layouts |
| `backend/assembler.py` | two-pass x86 encoder with labels, fixups and relocatable objects |
| `backend/linker.py` | lays out objects, resolves symbols/relocations, defines `__heap_start` |
| `backend/elf.py` | writes and validates ELF32 multiboot v1 images |
| `backend/disassemble.py` | decodes the emitted instruction subset and renders a symbol-aware listing (`native disasm`) |
| `backend/qemu.py` | QEMU discovery and bounded boot harness |
| `runtime/kernel.py` | i386 `_start`, debug-console printing and the 32-bit allocator |
| `runtime/longmode_entry.py` | shared long-mode setup: GDT, PAE, low identity map, 4 GiB high window, far jump and 64-bit prologue |
| `runtime/kernel64.py` | 64-bit entry/runtime: high stack, 64-bit printing and allocator |
| `runtime/longmode.py` | standalone long-mode entry proof (`native demo64`) |
| `runtime/bootstrap.py` | the earlier hand-encoded banner demo |

Every build links two objects: the kernel/runtime object and the compiled
program object. `_start` calls the program's `__script__`, then emits a halt
marker and halts.

Memory map (`systems/target/x86_64.py`):

```
0x00100000  loaded image -> __heap_start (i386 heap starts here)
0x001F0000  __heap_end: i386 heap limit = i386 stack bottom
0x00200000  i386 stack top (the demo also uses it)
0x00300000  long-mode page tables: PML4, PDPT, low PD
0x00303000  high-window PD (eight 2 MiB entries)
0x00400000  end of low identity map / high window's physical backing

0x100000000  heap base (virtual, above 4 GiB)
0x100FF0000  heap limit (virtual)
0x101000000  stack top (virtual)
```

The high window maps virtual 4 GiB..4 GiB+16 MiB to physical 4–20 MiB, so
64-bit allocation and stack traffic use genuine 64-bit addresses. The image
itself remains low, because its own data references are 32-bit immediates that
long mode zero-extends.

Both allocators refuse (return a null `Pointer`) any allocation that would
pass their limit, so they cannot overwrite the stack or the page tables. The
linker rejects an image whose data already reaches the i386 limit.

## Language surface

Compiled today:

* `entity` declarations and assignment, including `+= -= *= /= %=` for Numbers.
* `Number` (i32 on i386, i64 on x86_64), `Boolean`, `Pointer`, `Void` returns.
* arithmetic `+ - * / %`, comparisons, `and`/`or`/`not`.
* `when` / `elsewhen` / `else`, `loop N`, infinite `loop`, `break`, `continue`.
* tasks with parameters, recursion, early `return`.
* `display` of Numbers, Booleans and text literals.
* `unsafe { ... }` and these builtins (all require `unsafe`):
  * `memory.alloc(size) -> Pointer`
  * `memory.free(pointer)`
  * `memory.load(pointer) -> Number`, `memory.store(pointer, value)`
  * `memory.load_byte(pointer)`, `memory.store_byte(pointer, value)`
  * `memory.volatile_load(pointer)`, `memory.volatile_store(pointer, value)`
  * `io.outb(port, value)`, `io.inb(port) -> Number`

Rejected with `MTX5002`, never silently miscompiled: `Decimal`, Text entities,
structures, lists, `include`, nested tasks, pointer use outside `unsafe`,
imports, and anything else outside the subset.

## Runtime and memory

* Debug console on port `0xE9`; numbers print in decimal, text literals print
  followed by a newline. The 64-bit printer divides `rdx:rax` with `div rcx`
  and handles the full signed 64-bit range.
* i386 allocator: first-fit, 8-byte alignment, 8-byte header, free list without
  coalescing.
* x86_64 allocator: first-fit, 16-byte alignment, 16-byte header (size, next),
  8-byte links, bump pointer initialized to `0x100000000`; a request past
  `0x100FF0000` returns a null `Pointer`.
* `free` returns a block to the list and `alloc` reuses it. There are **no
  per-block bounds checks**, no null checks and no guard pages.
* `volatile_load`/`volatile_store` emit ordinary loads/stores; there is no
  optimiser, so no reordering currently exists to suppress. They are explicit
  intent, not a memory model.
* Pointer and port operations are unchecked by design inside `unsafe`.

## Not implemented

* Null-pointer literals/tests, so allocation failure cannot be handled in the
  language yet.
* Guard pages at the heap limit and the stack bottom.
* IDT, interrupts, exception handling and a paging API (long mode enables
  paging only to enter 64-bit mode and to place heap/stack high).
* Drivers, serial/VGA output, timers, syscalls.
* A custom bootloader. QEMU's multiboot v1 loader is the loader today.
* Kernel services beyond the entry stub, debug output, allocator and port I/O.
* Text values/variables, structures, lists, maps, modules/imports.
* A Systems standard library, threads, timers.
* A symbol table and code/data boundary inside the image, so a saved `.elf`
  can be disassembled with names; `native disasm` works from source because
  the image carries neither.
* Optimisation and debug information.
* Vareon. No Vareon code or banner exists.

## Layout as it grows

```
systems/
├── backend/     # assembler, linker, ELF writer, QEMU harness, disassembler
├── compiler/    # Systems checker, ABIs, native code generator
├── runtime/     # kernel entry/runtime objects, long-mode setup, demos
└── target/      # target constants and environment assumptions
```

## Separation rules

* Managed programs never require Systems features; `unsafe` is rejected by the
  managed analyser.
* Systems code never loads `runtime/vm.py` or the tracing collector.
* The compiled path contains no bytecode and no interpreter.
* `.mtyxc` managed bytecode and native ELF images remain different products.
* No LLVM or external assembler is used.

## Next milestones

1. IDT, CPU exceptions and a panic path that prints the fault, then halts.
2. Guard pages at the heap limit and the stack bottom.
3. A symbol/code-size table in the image for saved-image disassembly.
4. Imports/objects at the language level so separately compiled files can be
   linked (the linker itself already supports multiple objects), then drivers,
   kernel services and Vareon stage 1.
