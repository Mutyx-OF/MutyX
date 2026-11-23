# MutyX Systems — native compiler (Phases 10–15)

**Status: `.mtyx` source compiles to native code and boots on two targets:**

* **i386** protected mode (`native build` / `native run`) with 32-bit values.
* **x86_64 long mode** (`native build64` / `native run64`), entered from a
  32-bit multiboot stub with a GDT, PAE and page tables. Values, frames,
  arguments and pointers are **64-bit**, Numbers are signed 64-bit, and the
  heap and stack live in a high virtual window above 4 GiB.

No VM, interpreter, LLVM or external assembler is used.

## Pipeline

```
source
  -> compiler.lexer / compiler.parser        (shared MutyX syntax)
  -> systems.compiler.checker                (Systems-only rules, target word size)
  -> systems.compiler.codegen                (x86-32 or REX.W x86-64 instructions)
  -> systems.backend.assembler               (relocatable object)
  -> systems.backend.linker                  (program + kernel/runtime)
  -> systems.backend.elf                     (ELF32 multiboot image)
  -> QEMU                                    (boot + debug console)
```

The managed analyser is not reused: Systems code has different types and no
garbage-collected values.

## Commands

```bash
python mutyx.py native build hello.mtyx -o hello.elf
python mutyx.py native info hello.elf
python mutyx.py native run hello.mtyx
python mutyx.py native build64 hello.mtyx -o hello-x86_64.elf
python mutyx.py native run64 hello.mtyx
python mutyx.py native demo64 -o mutyx-longmode.elf
python mutyx.py native run64                     # boot the long-mode demo
python mutyx.py native disasm hello.mtyx          # print the emitted machine code
python mutyx.py native disasm hello.mtyx --target x86_64 -o hello.lst
python mutyx.py native demo -o mutyx-native.elf   # hand-encoded i386 demo
python mutyx.py native run                        # boot the i386 demo
```

`native build` writes `<source>.elf`; `native build64` writes
`<source>-x86_64.elf`. `native run` / `native run64` compile, link, boot under
QEMU and strip the halt marker.

## Language subset

| Feature | Status |
| --- | --- |
| `entity`, assignment, compound assignment | yes |
| `Number`, `Boolean`, `Pointer`, `Void` | yes |
| `+ - * / %`, comparisons, `and`/`or`/`not` | yes |
| `when`/`elsewhen`/`else`, `loop N`, infinite `loop` | yes |
| `break`, `continue` | yes |
| tasks, parameters, recursion, `return` | yes |
| `display` Number/Boolean/text literal | yes |
| `unsafe { ... }` | yes |
| pointers, alloc/free, volatile, port I/O | yes |
| `Decimal`, Text entities, structures, lists, imports | rejected (`MTX5002`) |
| 64-bit long-mode target | yes, with 64-bit values, pointers and high memory |
| Number range | i386: i32; x86_64: i64 |

Out-of-range literals are diagnosed per target. Division and modulo use signed
`idiv` (`cdq` on i386, `cqo` on x86_64); division by zero faults.

## Pointers and memory

All pointer and port operations require `unsafe`:

```
unsafe {
    entity block: Pointer = memory.alloc(16)
    memory.store(block, 1234)
    display memory.load(block)
    memory.store_byte(block, 65)
    display memory.load_byte(block)
    memory.free(block)
}
```

* `alloc`: first-fit over a freelist. The i386 runtime uses 8-byte headers and
  8-byte alignment; the 64-bit runtime uses 16-byte headers (`size`, `next`),
  16-byte payload alignment and 8-byte links. New blocks come from a bump
  pointer.
* `free`: pushes the block back onto the freelist; no coalescing, no double-free
  detection.
* `volatile_load` / `volatile_store`: ordinary loads/stores. There is no
  optimiser, so these exist to state intent; they are not a formal memory model.
* `io.outb` / `io.inb`: x86 port I/O; `io.outb(233, ch)` writes to the QEMU
  debug console.
* No bounds checks, no null checks, no guard pages. A bad pointer corrupts
  memory or faults.

## Memory map

Constants live in `systems/target/x86_64.py`.

i386 and the shared image layout:

| Address | Use |
| --- | --- |
| `0x00100000` | linked image load address (ELF `PT_LOAD`) |
| `0x00100010` | entry point: kernel code, then program code, then data |
| `__heap_start` | first byte after all linked data; the i386 allocator bumps up from here |
| `0x001F0000` | `__heap_end`: the i386 allocator may not allocate at or beyond this |
| `0x00200000` | i386 stack top (`ESP`; the standalone demo also uses it) |
| `0x00300000`–`0x00302FFF` | long-mode page tables: PML4, PDPT, low PD |
| `0x00303000` | high-window PD (eight 2 MiB entries) |
| `0x00400000` | end of the low identity map, start of the high window's physical backing |

64-bit heap and stack (virtual addresses):

| Address | Use |
| --- | --- |
| `0x0000000100000000` | `HEAP64_BASE`: first byte the 64-bit allocator may use |
| `0x0000000100FF0000` | `HEAP64_LIMIT`: exclusive heap limit (stack bottom − 64 KiB) |
| `0x0000000101000000` | `STACK64_TOP`: initial `RSP`; the stack grows down through the last 64 KiB |

The high window maps virtual `0x100000000..0x101000000` onto physical
`0x00400000..0x01400000` with eight 2 MiB pages. Heap and stack pointers are
therefore genuinely above 32 bits; the image itself stays low because its code
uses 32-bit absolute immediates, which long mode zero-extends.

`__heap_end` is the i386 stack bottom (`STACK_TOP - 64 KiB`) and is defined by
the linker, so the i386 heap and stack can never overlap; the page tables sit
above the stack and are outside that heap. Both allocators compare the new
bump pointer against their limit **before** committing it: an allocation that
would cross the limit returns a null `Pointer` and leaves the bump pointer
unchanged. The language has no null literal or null test yet, so an
out-of-memory result is currently only observable as a zero value — do not
dereference it. The linker rejects an image whose data would already reach
`__heap_end`.

## 64-bit target

`native build64` compiles the same subset with 8-byte values, frames and
argument slots, and every value operation carries the REX.W prefix. The setup
is emitted by `systems/runtime/longmode_entry.py`, shared by the kernel object
and the standalone `native demo64` image:

1. load a GDT with a 64-bit code descriptor and flat data descriptor,
2. set `CR4.PAE` and `EFER.LME`,
3. build two 2 MiB identity pages covering 0–4 MiB at `0x300000`–`0x302FFF`,
4. install a second PD at `0x303000` behind PDPT entry 4, mapping virtual
   4 GiB..4 GiB+16 MiB onto physical 4–20 MiB,
5. set `CR3`, enable `CR0.PG`, far-jump to selector `0x08`,
6. set data segments and `RSP` (`0x101000000` for the kernel object,
   `0x200000` for the demo).

After that the kernel object calls the program's `__script__`; the demo prints
its banner and halts. The 64-bit allocator's state is initialized to
`0x100000000` and `0x100FF0000`, so the first allocation is above 4 GiB.

## ABI (i386)

See `systems/compiler/abi.py` for the authoritative text.

* Caller evaluates arguments left to right and pushes them.
* `call`; callee sees the last argument at `[ebp+8]`.
* Callee: `push ebp; mov ebp, esp; sub esp, locals*4`, copies parameters into
  local slots, returns in `eax`.
* Caller cleans the arguments with `add esp, 4*argc`.
* `eax` result; `ecx`/`edx` caller-saved; `ebx`/`esi`/`edi` callee-saved (the
  generated code does not rely on them for values).
* 4-byte stack alignment, no SSE assumptions, no stack protector, no red zone.
* Entry `_start` sets `esp = 0x00200000`, calls `__script__`, prints the halt
  marker and halts forever.

## ABI (x86_64)

The same shape with 8-byte slots:

* Caller pushes each 8-byte argument left to right, executes `call`, then
  `add rsp, 8*argc`.
* Callee: `push rbp; mov rbp, rsp; sub rsp, locals*8`; parameter `i` is copied
  from `[rbp + 16 + 8*(argc-1-i)]` (return address + saved `rbp` are 16 bytes).
* Local slot `n` is at `[rbp - 8*(n+1)]`.
* Result in `rax`; `rcx`/`rdx`/`rsi`/`rdi` are scratch; `rbx`/`rbp` are
  callee-saved and preserved by the runtime; `r8`–`r15` are never used by
  generated code.
* No red zone, no stack protector, no SSE alignment guarantee.
* Entry sets `rsp = 0x101000000`, calls `__script__`, prints the halt marker
  and halts.

## Linker

`native build` always links two relocatable objects:

1. `kernel` or `kernel64` — entry, debug printing, allocator, runtime data.
2. `program` — compiled tasks, `__script__`, text literals.

The linker:

* places the entry object first (entry must be at code offset 0),
* aligns code to 16 and data to 8,
* merges symbols and rejects duplicates,
* patches `abs32` and `rel32` relocations,
* defines `__heap_start` after all data and `__heap_end` from the i386 memory
  map,
* rejects unresolved symbols, a misplaced entry point, and an image whose data
  reaches `__heap_end`.

The object format is in memory (`NativeObject`); there is no serialized `.mtxo`
format yet and no language-level import/export syntax.

## Image layout

```
0x0000  ELF32 header
0x0034  one PT_LOAD (file 0x1000 -> virtual 0x100000, R|X)
0x1000  multiboot v1 header + padding
0x1010  kernel code, program code, kernel data, program data
```

`parse_multiboot_image()` validates magic, class, machine, entry, segment
bounds/alignment, multiboot magic/flags/checksum and code presence. Failures
use `MTX5001`.

## Disassembly

`systems/backend/disassemble.py` decodes exactly the encodings the assembler
emits: `decode(code, base)` walks every byte (unknown bytes become `db 0xNN`
and decoding continues), and `format_listing()` renders an Intel-syntax listing
with labels on instruction boundaries, `<symbol>` after branch/call targets and
`; symbol` for exact data references.

The decoder understands the REX.W (`0x48`) forms: 64-bit registers, `[rbp±disp]`,
the SIB absolute form `[disp32]` used for data labels in long mode, sign-extended
`imm32`, `movabs`, `cqo` and 64-bit `div`/`idiv`/`inc`/`dec`/`neg`. Other REX
prefixes and RIP-relative addressing are deliberately reported as `db` bytes:
the encoder emits neither.

```bash
python mutyx.py native disasm examples/systems/native_hello.mtyx
```

```
_start:
0x00100010  BC 00 00 20 00     mov esp, 0x00200000
0x00100015  E8 A2 01 00 00     call 0x001001BC <__script__>
0x0010001A  B8 04 00 00 00     mov eax, 0x00000004
0x0010001F  E6 E9              out 0xE9, al
```

The command compiles the source in memory, so the listing keeps the linker's
symbols, and decodes only `LinkedImage.code_size` bytes — the data section is
not mistaken for code. It takes **source, not a saved image**: the image
contains neither a symbol table nor a code/data boundary.

## Tests

`tests/test_disasm.py` (19 tests): 91 encoder/decoder pairs covering every
assembler method (including 34 REX.W forms), unknown/truncated input becoming
`db`, relative targets resolving absolutely, complete decoding of a compiled
i386 and a compiled 64-bit image (only linker zero padding is undecodable),
each assembler label landing on a decoded instruction boundary, the 64-bit
listing showing high-memory setup and REX.W operations, and the `native disasm`
CLI paths. An optional `objdump` instruction-boundary cross-check is skipped
when the tool is not installed.

`tests/test_native_compiler.py` (32 tests):

* encoder bytes and relocation extraction;
* linker success, unresolved symbol, duplicate symbol, entry placement;
* compiler errors for unsupported features and unsafe violations;
* QEMU boots for arithmetic, recursion, control flow, text/booleans,
  pointers/allocator reuse, volatile/byte access and port output;
* CLI build/run paths.

`tests/test_longmode.py` (21 tests): long-mode GDT/entry symbols and shared
entry bytes, image validation, the bounded i386 heap map, 64-bit heap/stack
constants above 4 GiB, 64-bit allocator qword state, allocator guards and
oversized-image rejection, standalone and compiled 64-bit QEMU boots
(including `5000000000` through a >4 GiB pointer), 64-bit literal ranges,
`demo64`, `build64`, `run64` source boot and missing-QEMU handling.

The Phase 9 bootstrap tests remain in `tests/test_native.py` (23 tests).

## Not implemented (honest list)

* Null `Pointer` literals/comparisons, so allocation failure can be handled in
  the language; the allocators return `0` and the program cannot test it.
* Guard pages at the heap limit and the stack bottom.
* IDT, interrupts, exceptions, a paging API and drivers/timers.
* A custom bootloader; QEMU's multiboot loader loads the image.
* Kernel services beyond entry, debug output, allocation and port I/O.
* A symbol table and code/data boundary in the image, so saved `.elf` files
  cannot be disassembled with names.
* Text values, structures, lists, maps, modules, imports, standard library.
* Optimisation, debug info, stack unwinding, panic formatting.
* Vareon. Nothing in this document is a Vareon claim.

## Next steps

1. IDT, CPU exceptions and a panic path that prints the fault, then halts.
2. A symbol and code-size table in the image for saved-image disassembly.
3. Guard pages at the heap limit and the stack bottom.
4. Import/export syntax and a serialized object format, then serial/VGA
   drivers, kernel services and Vareon stage 1.
