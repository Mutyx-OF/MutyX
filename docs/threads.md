# Threads

`include threads` adds structured concurrency to MutyX. A task runs on a real
operating-system thread, in its own virtual machine.

```mutyx
include threads
include time

task fetch(id: Number) -> Number {
    time.sleep(100)
    return id * 2
}

entity a = threads.spawn("fetch", [1])
entity b = threads.spawn("fetch", [2])
display threads.join_number(a) + threads.join_number(b)
```

## Surface

| Function | Meaning |
| --- | --- |
| `threads.spawn(name: Text, args: Any[]) -> Number` | start a declared task on a new thread; returns a handle |
| `threads.join_number(handle: Number) -> Number` | wait for the task and return its `Number` result |
| `threads.join_text(handle: Number) -> Text` | the same for a `Text` result |
| `threads.join_decimal(handle: Number) -> Decimal` | the same for a `Decimal` result |
| `threads.join_boolean(handle: Number) -> Boolean` | the same for a `Boolean` result |
| `threads.wait(handle: Number) -> Void` | wait and discard the result |
| `threads.done(handle: Number) -> Boolean` | whether the task has finished, without blocking |
| `threads.cpu_count() -> Number` | logical processors on the host |

A task is named by its declared name. Arguments are passed as a list and are
checked against the task's parameter types before the thread starts, so a
`Number` parameter never receives a `Text`. Handles are positive Numbers and
belong to the running program; joining a handle twice returns the same result.

## Memory model

Each thread gets its own `VirtualMachine` — its own heap, operand stack, frames
and garbage collector — over the same immutable bytecode. Values cross the
boundary **by value**: arguments are copied into the worker heap, and the
result is copied back into the heap of the thread that joins. Text, lists and
structures are never shared between threads, so there are no data races and no
thread-safe lock API to learn. Communication is arguments in, result out;
`display`/`core.write` from a worker go to the program's own output stream and
may interleave with other threads' output.

Because the heaps are separate, a task cannot observe mutations made by another
thread, and mutating a list passed as an argument does not affect the caller.

## Errors

A worker's MutyX runtime error does not abort the program by itself: it is
stored on the handle, and the `join_*`/`wait` call that observes it fails with
the same diagnostic code and message, prefixed with the handle number. A
`threads.spawn` that names an unknown task, passes the wrong number of
arguments or passes a wrongly typed argument fails immediately with `MTX4011`.
Joining a handle with the wrong `join_*` type fails with `MTX4002`.

## Lifetime

Unjoined tasks are still joined when the program finishes, waiting up to two
seconds per task, so a run does not leak host threads. Worker threads are
daemons: a task that never finishes cannot keep the host process alive after
the program exits. A worker may itself `include threads` and spawn nested
tasks; those belong to the worker's VM and are cleaned up when it finishes.

## Parallelism versus concurrency

MutyX programs run on CPython, whose global interpreter lock allows only one
thread to execute Python bytecode at a time. Threads therefore provide
**concurrency, not parallel CPU throughput**:

* work that blocks — `time.sleep`, networking, file I/O — really does overlap;
* CPU-bound MutyX tasks interleave on one core and do not run faster together.

`threads.cpu_count()` reports the host's processors for programs that want to
size their own pool. Native (LLVM) builds do not link the threads module,
which is rejected with `MTX5002` like the other managed-only modules.
