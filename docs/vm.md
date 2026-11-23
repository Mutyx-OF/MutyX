# The MutyX Virtual Machine

`runtime/vm.py` implements the managed MutyX runtime. It executes verified
`.mtyxc` bytecode and never executes Python code derived from MutyX source.

## Architecture choice: stack machine

| Aspect | Stack machine (chosen) | Register machine |
| --- | --- | --- |
| Instruction size | 1 byte + small operands | opcode + 2–3 register numbers |
| Encoder/verifier | one depth counter per path | register allocation + liveness |
| Call frames | operand stack + locals array | register windows / spill slots |
| GC roots | stack + locals, trivially enumerable | must scan every register file |
| Dispatch cost | higher (implicit operands) | lower |

For 0.3 the simplicity and verifiability dominate. The IR (`compiler/ir.py`)
is the designated place to add a register allocator or optimiser later without
changing the language.

## Execution model

* One operand stack per VM (`VirtualMachine.stack`).
* `Frame(function_index, locals, stack_base, return_pc)` per call.
* `stack_base` is the operand-stack height when the callee started (arguments
  already removed). `RET` truncates the stack back to it and then pushes the
  returned value for non-Void tasks.
* Locals are a fixed-size list sized `max_locals`; parameters occupy slots
  `0..arity-1`. Slot numbers are assigned by the semantic analyser with scope
  reuse, so `max_locals` is minimal.
* Jump targets are absolute byte offsets; each decoded function keeps a map
  `offset → (opcode, operands)` plus `offset → next offset`.
* `CALL` pops `argc` values in order, creating the callee's locals directly
  (no copying into a separate argument area).
* `CALL_BUILTIN` pops arguments, converts `TextObject → str` at the boundary,
  calls the registered Python implementation, then boxes a `str` result back
  into a heap `TextObject`. Void builtins push nothing.
* `system.exit(n)` records the exit code and unwinds the interpreter
  immediately; `run()` returns that code.

## Values

| MutyX type | Host value | Notes |
| --- | --- | --- |
| `Number` | `int` | range checked against int64 on every arithmetic result |
| `Decimal` | `float` | IEEE-754 double |
| `Boolean` | `bool` | |
| `Text` | `TextObject` | heap allocated, immutable |
| `T[]` | `ListObject` | heap allocated, mutable, fixed element type |
| structure | `StructObject` | heap allocated, one slot per declared field |
| `Void` | nothing pushed | |

Division always produces a `Decimal`; the compiler enforces the static type
consequence (`Number / Number` is `Decimal`), so an unexpected float can never
be stored in a `Number`.

Modulo on Numbers follows floored-division semantics (the sign of the divisor),
matching Python's `%`. This is documented behaviour, not a host leak.

## Managed memory

### Heap

`runtime/memory.py`:

* `HeapObject` — base class, mark bit, charged size, `children()`, `size_bytes()`.
* `TextObject` — immutable `value: str`, size `32 + 2·len(value)` bytes.
* `ListObject` — `items`, children are the heap values it holds, size
  `32 + 8·len(items)` at allocation.
* `StructObject` — `type_name` and `fields`; children are heap-valued fields,
  size `32 + 8·field_count` at allocation.
* `Heap` — object list, byte accounting, counters, threshold and collector hook;
  `maybe_collect()`, `alloc_text`, `alloc_list`, `alloc_struct`.

List growth after allocation is not re-charged; this is an accounting
approximation documented in `memory.py`.

All Text produced at runtime is allocated on the heap: concatenation, `text.*`
results, `filesystem.read_text`, `core.to_text`, constant pool strings (loaded
once at VM creation).

### Collector

`runtime/garbage_collector.py` implements **mark & sweep**:

1. For each root, set `marked` and traverse `children()` iteratively.
2. `Heap.sweep()` drops unmarked objects, subtracts their bytes and resets the
   marks of the survivors.

Roots (`VirtualMachine._live_values`): the constant pool, the operand stack and
every frame's locals.

Trigger points:

* **Threshold** — before allocating an object, if
  `bytes_allocated >= gc_threshold` (default 64 KiB). Collecting *before*
  allocating means the new object is never part of the cycle, and no operand is
  mid-use at a collection point.
* **Explicit** — `core.gc()` calls `VirtualMachine.collect_garbage()` and
  returns the number of objects freed.

Why this is safe with a stack machine: every live MutyX value is either an
immediate (int/float/bool, not collected) or reachable from the stack/locals/
constants. Temporaries in the Python interpreter loop are only consumed after
their MutyX-visible copies are on the stack.

`ListObject` and `StructObject` return their heap-valued elements/fields from
`children()`, so the collector is cycle-safe: unreachable
`struct → list → struct` graphs are reclaimed as a unit, and reachable ones are
kept intact. `NEW_LIST`/`NEW_STRUCT` call `maybe_collect()` **before** popping
their operands, because those operands are still VM roots at that point.
Incremental or generational collection, and a moving collector, are possible
later improvements; 0.3 is stop-the-world by design.

## Runtime errors (`MTX4xxx`)

| Code | Meaning |
| --- | --- |
| `MTX4001` | division or modulo by zero |
| `MTX4002` | runtime type violation (defensive; static types prevent it) |
| `MTX4003` | Number overflow outside int64 |
| `MTX4004` | operand-stack error |
| `MTX4005` | `core.assert` failure |
| `MTX4006` | filesystem / I/O failure |
| `MTX4007`–`MTX4012` | conversion, call-stack, index, math-domain, argument and execution-limit errors |
| `MTX4013` | list index out of range |
| `MTX4014` | field index absent from the actual structure |
| `MTX4007` | text → number conversion failure |
| `MTX4008` | call stack overflow |
| `MTX4009` | text index out of range |
| `MTX4010` | math domain error |
| `MTX4011` | invalid standard-library argument |
| `MTX4012` | instruction budget exceeded |

Each error is rendered as:

```
MUTYX RUNTIME ERROR

Code: MTX4001
File: hello.mtyx
Line: 2
Column: 1

Problem:
Division by zero.

Suggestion:
Guard the divisor with a 'when' check.

Note:
Function: __script__
```

The `Line` comes from the bytecode debug section; the function name from the
active frame.

## Limits and configuration

| Setting | Default | Where |
| --- | --- | --- |
| Call depth | 1024 frames | `VirtualMachine(max_call_depth=...)` |
| GC threshold | 64 KiB | `VirtualMachine(gc_threshold=...)` |
| Instruction budget | unlimited | `VirtualMachine(max_steps=...)` |
| File read limit | 8 MiB | `stdlib/filesystem.py` |
| `text.repeat` limit | 10,000,000 chars | `stdlib/text.py` |

Embedding is straightforward:

```python
from compiler.pipeline import compile_source
from runtime.vm import VirtualMachine

compiled = compile_source(source, file="hello.mtyx")
chunks = []
result = VirtualMachine(compiled.program, output=chunks.append).run()
print(result.exit_code, "".join(chunks), result.heap)
```

`ExecutionResult` reports `exit_code`, `error` (a `MutyxRuntimeError` or
`None`), executed `steps` and heap statistics (`objects`, `bytes`,
`total_allocations`, `freed`, `collections`, `threshold`).
