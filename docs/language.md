# The MutyX Language (0.3)

MutyX is an original, statically typed, managed language. Source files use the
`.mtyx` extension. Programs are compiled to MutyX bytecode (`.mtyxc`) and run on
the MutyX virtual machine. MutyX is **not** Python: the compiler and VM are
written in Python, but no MutyX program is ever translated to Python.

This document is the normative description of what MutyX 0.3 accepts and how it
behaves. Anything not listed here is planned (see `status.md`).

## 1. Lexical structure

| Element | Rule |
| --- | --- |
| Identifiers | `[A-Za-z_][A-Za-z0-9_]*`, case sensitive |
| Number literal | digits, e.g. `42`, `0`, `9223372036854775807` |
| Decimal literal | digits with `.` and/or exponent, e.g. `3.14`, `1e9`, `2.5e-2` |
| Text literal | double quoted: `"MutyX"` |
| Escapes | `\n \t \r \0 \\ \"` |
| Comments | `# ...` to end of line, `// ...` to end of line, `/* ... */` block |
| Statement terminator | optional `;` |
| Whitespace | insignificant; blocks use braces |

Keywords (all lowercase, reserved):

```
entity display task when elsewhen else loop return include structure
break continue and or not true false unsafe
```

`unsafe` is a **Systems-mode** statement. The managed analyser rejects it with
`MTX2010`; it exists so pointer and port access must be written explicitly. See
`docs/native.md` for the Systems subset.

`!` is not an operator; negate with `not`.

## 2. Types

| Type | Meaning |
| --- | --- |
| `Number` | signed 64-bit integer (runtime-checked; overflow is `MTX4003`) |
| `Decimal` | IEEE-754 double precision float |
| `Text` | immutable UTF-8 text |
| `Boolean` | `true` / `false` |
| `Void` | no value; only valid as a task return type |
| `T[]` | mutable list of `T` (`Number[]`, `Text[]`, `Point[]`, ...); `T` is a primitive or a structure |
| structure name | nominal record value declared with `structure` |

Static typing rules:

* Every entity, parameter and return has a type. Entity types may be inferred
  from the initialiser (`entity age = 20` → `Number`).
* Numeric widening `Number → Decimal` is implicit in declarations,
  assignments, arguments and returns. It is performed by a `CONVERT`
  instruction, so the stored value really is a Decimal.
* Narrowing `Decimal → Number` is **not** implicit. Use `core.to_number(x)` or
  `math.floor(x)`.
* There is no implicit conversion between Text and numbers. Use
  `core.to_text`, `core.to_number`, `core.to_decimal`.
* `structure` types are nominal: two structures with the same fields are still
  different types.
* List types are invariant and fixed-element: `Number[]` never accepts a
  `Text[]` or a `Decimal[]`. A list literal widens its elements when the
  expected type says so (`entity xs: Decimal[] = [1, 2]`), and an empty list
  needs a declared type (`entity xs: Number[] = []`).

## 3. Operators

From highest to lowest precedence:

| Level | Operators | Notes |
| --- | --- | --- |
| 1 | `-` `not` `~` (unary) | numeric negation / Boolean negation / bitwise not |
| 2 | `*` `/` `%` | `/` always yields `Decimal`; `%` follows floored division |
| 3 | `+` `-` | `+` also concatenates `Text + Text` |
| 4 | `<<` `>>` | `Number` only; shift count 0..63 |
| 5 | `<` `<=` `>` `>=` | numeric↔numeric or Text↔Text |
| 6 | `==` `!=` | same type (numeric operands may mix) |
| 7 | `&` | `Number` only |
| 8 | `^` | `Number` only |
| 9 | `\|` | `Number` only |
| 10 | `and` | Boolean only, short-circuit |
| 11 | `or` | Boolean only, short-circuit |

Parentheses override precedence. Examples:

```
1 + 2 * 3          # 7
10 / 4             # 2.5 (Decimal)
"a" + "b"          # "ab"
"a" + 1            # MTX2009 — convert with core.to_text(1)
2 > 1 and 3 > 2    # true
```

`and`/`or` evaluate the right operand only when needed.

`==` and `!=` require the same type (numeric operands may mix only
Number/Decimal). Lists and structures are reference values, so comparing them
compares *references*: `p == p` is true, `P(1) == P(1)` is false.

Bitwise operators follow C precedence (`a & b == 0` compares first, `a << 2 + 1`
adds first) and work on the signed 64-bit representation:

```
12 & 10            # 8
1 << 5             # 32     (wraps at 64 bits, never MTX4003)
~12                # -13
-8 >> 1            # -4     (>> is arithmetic: the sign bit propagates)
65 & 255           # 65     mask bytes out of a file
65 << 64           # MTX4011 — shift counts must be 0..63
```

Results wrap into the signed 64-bit range instead of raising `MTX4003`: masking
is the point of `& 255`. Convert a `Decimal` first with `math.floor(value)`.

## 4. Statements

### 4.1 `entity` — variable declaration

```
entity name = expression
entity name: Type = expression
```

The initialiser is mandatory in 0.3. Declarations are block scoped, cannot be
redeclared in the same scope (`MTX2007`), and may shadow an outer name.

### 4.2 Assignment

```
name = expression
name += expression        # also -= *= /= %=
```

Compound assignment applies the corresponding binary operator rule first, so
`n /= 2` on a `Number` is a compile error: `/` produces `Decimal`.

### 4.3 `display` — output

```
display expression
```

Prints one line. `Number` prints as an integer, `Decimal` in shortest round-trip
form (`2.5`, `2.0`), `Boolean` as `true`/`false`, `Text` as its content.
A list prints as `[1, 2, 3]` with Text elements quoted
(`["a", "b"]`); a structure prints as `Point(x=1, y=2.5)` and nested values
recurse. A `Void` expression cannot be displayed (`MTX2015`).

### 4.4 `when` — conditional

```
when condition {
    ...
} elsewhen condition {
    ...
} else {
    ...
}
```

* `when` takes a `Boolean` condition (`MTX2004` otherwise).
* **`elsewhen` is an else-if branch**: it requires a condition.
* `else` is the catch-all and must be last.
* For compatibility with early MutyX sample code, a bare
  `} elsewhen {` (no condition) is also accepted and behaves exactly like
  `else`. It must still be the final branch (`MTX1010` otherwise).
* Branches are tested in order; the first true branch runs and no other.

### 4.5 `loop` — repetition

```
loop 5 { ... }              # exactly five iterations (count evaluated once)
loop { ... }                # infinite loop; leave it with break
loop each values as item { ... }   # iterate every element of a list
```

`break` exits the innermost loop, `continue` skips to its next iteration
(for a counted loop the counter is still updated). Both are rejected outside a
loop (`MTX2014`). The count must be a `Number`; `0` or negative means zero
iterations. `loop each` requires a list (`MTX2009` otherwise), binds each
element to `item` with that list's element type, and visits elements in order.
The iterable is evaluated once; mutating the list during iteration is allowed
but only affects elements not yet visited.

### 4.6 `task` — function declaration

```
task name(parameter: Type, ...) -> ReturnType { ... }
task sideEffect(parameter: Type) { ... }        # -> Void
```

* Tasks are declared at the top level only.
* Signatures are collected before bodies are checked, so tasks may call each
  other in any order and may recurse.
* There is no overloading, no closures, no global variables and no default
  arguments in 0.3.
* `return expr` returns a value; `return` alone is only valid in a Void task.
* A non-Void task must return on every path (`MTX2008`), proven structurally:
  a final `return`, a `when` chain with a catch-all where every branch returns,
  or an infinite `loop` without `break`.
* Arguments and returns are checked statically (`MTX2006`, `MTX2013`,
  `MTX2016`); `Number` widens to `Decimal` automatically.

Example (also in `examples/functions.mtyx`):

```
task multiply(a: Number, b: Number) -> Number {
    return a * b
}

display multiply(5, 10)      # 50
```

### 4.7 `return`

Described with tasks. `return` outside a task is `MTX2014`.

### 4.8 `include` — standard-library modules and local files

```
include math
include "math"          # equivalent
include "../lib/wad.mtyx"
```

`include` must appear at the top level. `core` is always available; every other
module must be included, and modules are called with their namespace:
`math.sqrt(16)`. Using a module without including it is `MTX2003`.

#### Local files

A name ending in `.mtyx`, or containing a path separator, is a file. Its path is
resolved **relative to the including file**, not the working directory, so a
program behaves the same however it is launched.

An included file contributes its **declarations** — structures and tasks, plus
the standard-library includes it depends on — at the point of the `include`.
Everything else in it is that file's own program and is not run: a file can
print a conformance report *and* serve as a library.

```
# lib/geometry.mtyx
include math

task square(value: Number) -> Number {
    return value * value
}

display "geometry self-test"     # runs only when this file is compiled directly

# main.mtyx
include "lib/geometry.mtyx"      # brings `square` and `math` into scope
display core.to_text(square(7))  # 49
```

Rules:

* **Include once.** A file reached along several paths is expanded a single
  time, so diamond-shaped dependency graphs need no guards of their own.
* **No cycles.** Including a file that is already being included is `MTX1013`;
  a file including itself is the same error.
* **No redeclaration.** Two files declaring the same task or structure is
  `MTX2007`, which names both files.
* **Shared type names.** Every file contributes its declarations to one flat
  namespace, so `Linedef` in one file and `Linedef` in another is an error, not
  shadowing.
* **Only declarations are shared.** A top-level `entity` in an included file is
  not visible to the includer and never runs; export a value with a task
  (`task player_height() -> Number { return 56 }`) or pass it as an argument.
* **Bounded.** Includes nested deeper than 16 levels are `MTX1014`, and a
  source nested too deeply for the compiler to analyse (thousands of nested
  parentheses, or one expression with thousands of operators) is `MTX1015`.
* A missing or unreadable file is `MTX3001`, naming the `include` line.

Because expansion happens before semantic analysis, both backends see exactly
the same program: `mutyx run` and `mutyx llvm build` need no separate handling
for includes and their output stays identical.

Implemented modules: `core`, `math`, `text`, `time`, `random`, `filesystem`,
`system`, `collections`, `threads`, `networking` (TCP, managed mode only - see
`docs/networking.md`) and `window`. Nothing is registered as planned: a module
either exists or including it is `MTX2003`, and no stub functions exist.

### 4.9 `structure` — record types

```
structure Point {
    x: Decimal,
    y: Decimal
}
```

Fields are comma or semicolon separated; the trailing separator is optional.
Unknown field types are `MTX2001` and duplicate fields `MTX2012`. Fields may be
primitives, lists or other structures (declaration order matters: a structure
can only refer to structures declared before it).

A structure is instantiated with a call using the field order:

```
entity start = Point(0.0, 0.0)
entity p = Point(2, 3.5)     # 2 widens to Decimal
display p.x                  # 2.0
p.x = 10.0
p.x += 5.0
```

Field access and assignment require a structure target (`MTX2009`); an unknown
field is `MTX2002` with the available fields in the suggestion. Constructor
arguments are checked like task arguments (`MTX2006`, `MTX2013`). Structure
values are heap allocated and passed by reference. Methods do not exist.

### 4.10 Lists

```
entity values = [10, 20, 30]          # Number[]
entity names: Text[] = ["a", "b"]
entity empty: Number[] = []

display values[0]                     # 10
values[1] = 200
values[1] += 1                        # rejected: use values[1] = values[1] + 1
display values                        # [10, 201, 30]
```

* List literals infer a common element type; mixed numeric elements widen to
  `Decimal`. A list whose elements differ in type is `MTX2004`.
* Indexing requires a list and a `Number` index (`MTX2009`, `MTX2004`).
  Bounds are checked at runtime (`MTX4013`). Out-of-range reads and writes
  abort the program; guard them with `collections.length`.
* `xs[i] = value` and `xs[i].field = value` are supported. Compound assignment
  to an element (`xs[i] += 1`) is rejected with `MTX2010`.
* Lists are heap objects with a fixed element type, mutable, and passed by
  reference. They participate in garbage collection, including cycles with
  structures.
* `loop each xs as item { ... }` iterates a list in order.

### 4.11 Blocks and scopes

Blocks `{ ... }` introduce a scope. Entities declared inside are invisible
afterwards; their VM slots are reused, so nested scopes do not inflate frames.

## 5. Standard library (implemented surface)

```
core.to_text(value: Any) -> Text
core.to_number(value: Text) -> Number
core.to_decimal(value: Text) -> Decimal
core.assert(condition: Boolean, message: Text) -> Void
core.gc() -> Number
core.write(value: Any) -> Void            # print without a trailing newline, then flush
core.write_error(value: Text) -> Void     # the same for standard error
core.read_line() -> Text                  # read one line of input; "" at end of input

math.abs(x: Number) -> Number
math.min(a: Number, b: Number) -> Number
math.max(a: Number, b: Number) -> Number
math.sqrt(x: Decimal) -> Decimal
math.pow(base: Decimal, exponent: Decimal) -> Decimal
math.floor(x: Decimal) -> Number
math.ceil(x: Decimal) -> Number
math.round(x: Decimal) -> Number
math.pi() -> Decimal
math.float_bits(x: Decimal) -> Number      # IEEE-754 double as a signed 64-bit pattern
math.bits_float(bits: Number) -> Decimal   # inverse of float_bits

text.length(t: Text) -> Number
text.upper(t: Text) -> Text
text.lower(t: Text) -> Text
text.trim(t: Text) -> Text
text.contains(t: Text, needle: Text) -> Boolean
text.starts_with(t: Text, prefix: Text) -> Boolean
text.ends_with(t: Text, suffix: Text) -> Boolean
text.index_of(t: Text, needle: Text) -> Number      # -1 when absent
text.slice(t: Text, start: Number, end: Number) -> Text  # [start, end), MTX4009 when invalid
text.replace(t: Text, old: Text, new: Text) -> Text
text.repeat(t: Text, count: Number) -> Text
text.char_at(t: Text, index: Number) -> Text        # MTX4009 when out of range
text.code_at(t: Text, index: Number) -> Number      # Unicode code point at the character index; MTX4009 when out of range
text.from_code(code: Number) -> Text               # one ASCII character, MTX4011 outside 1..127
text.from_codes(codes: Number[]) -> Text           # the same for a list, one allocation, MTX4011 outside 1..127
text.split(t: Text, separator: Text) -> Text[]      # MTX4011 for an empty separator

collections.push(values: Any[], value: Any) -> Void
collections.insert(values: Any[], index: Number, value: Any) -> Void
collections.remove_at(values: Any[], index: Number) -> Any   # MTX4013 when out of range
collections.reverse(values: Any[]) -> Void
collections.length(values: Any[]) -> Number
collections.is_empty(values: Any[]) -> Boolean
collections.index_of(values: Any[], value: Any) -> Number    # -1 when absent
collections.contains(values: Any[], value: Any) -> Boolean
collections.join(values: Text[], separator: Text) -> Text
collections.sort_numbers(values: Number[]) -> Void
collections.sort_text(values: Text[]) -> Void
collections.clear(values: Any[]) -> Void

threads.spawn(name: Text, args: Any[]) -> Number   # run task 'name' on an OS thread
threads.join_number(handle: Number) -> Number      # wait and return the result
threads.join_text(handle: Number) -> Text
threads.join_decimal(handle: Number) -> Decimal
threads.join_boolean(handle: Number) -> Boolean
threads.wait(handle: Number) -> Void                # wait, discard the result
threads.done(handle: Number) -> Boolean
threads.cpu_count() -> Number

time.now() -> Number            # Unix seconds
time.millis() -> Number         # Unix milliseconds
time.iso8601(seconds: Number) -> Text    # UTC, e.g. "1970-01-01T00:00:00+00:00"
time.sleep(millis: Number) -> Void

random.seed(value: Number) -> Void
random.int(low: Number, high: Number) -> Number     # inclusive
random.decimal() -> Decimal
random.bool() -> Boolean

filesystem.read_bytes(path: Text) -> Number[]       # bytes 0..255, 5 MiB limit, MTX4006
filesystem.write_bytes(path: Text, data: Number[]) -> Void  # MTX4011 outside 0..255
filesystem.read_text(path: Text) -> Text
filesystem.write_text(path: Text, content: Text) -> Void
filesystem.exists(path: Text) -> Boolean
filesystem.is_directory(path: Text) -> Boolean
filesystem.join(a: Text, b: Text) -> Text
filesystem.basename(path: Text) -> Text

system.blit(frame: Number[], width: Number, height: Number) -> Void  # ANSI truecolour frame
system.blit_cells(codes: Number[], styles: Number[], width: Number, height: Number) -> Void  # 256-colour cells, writes without allocating
system.os() -> Text
system.arch() -> Text
system.runtime() -> Text
system.env(name: Text) -> Text
system.args() -> Text[]                   # arguments after the program file
system.run(argv: Text[]) -> Number         # shell-free child process
system.run_until(argv: Text[], marker: Text, timeout_ms: Number) -> Number  # bounded merged-output capture
system.console_width() -> Number          # visible console columns, 80 when redirected
system.console_height() -> Number         # visible console rows, 24 when redirected
system.exit(code: Number) -> Void

window.open(title: Text, width: Number, height: Number) -> Void   # a real window
window.close() -> Void
window.fill(x: Number, y: Number, w: Number, h: Number, colour: Number) -> Void
window.round(x: Number, y: Number, w: Number, h: Number, radius: Number, colour: Number) -> Void
window.ring(x: Number, y: Number, w: Number, h: Number, radius: Number, colour: Number) -> Void
window.line(x1: Number, y1: Number, x2: Number, y2: Number, colour: Number) -> Void
window.text(x: Number, y: Number, value: Text, size: Number, weight: Number, colour: Number) -> Void
window.text_width(value: Text, size: Number, weight: Number) -> Number
window.text_height(size: Number, weight: Number) -> Number
window.present() -> Void
window.event() -> Text                    # "click", a key name, or ""
window.mouse_x() -> Number
window.mouse_y() -> Number
window.closed() -> Boolean
window.visible() -> Boolean               # false in a headless run
window.frameless(radius: Number, colour: Number) -> Void   # no OS title bar
window.opacity(percent: Number) -> Void   # whole-window alpha, 10..100
window.drag() -> Void                     # move a borderless window
```

`MUTYX_FS_ROOT`, when set, confines every filesystem path to that directory tree
(`MTX4006` otherwise).

## 6. Runtime semantics

* Numbers are signed 64-bit; overflow raises `MTX4003`.
* `/` always produces a Decimal and raises `MTX4001` for a zero divisor.
* `%` on Numbers uses floored division semantics (sign of the divisor).
* Text is immutable and heap allocated; concatenation allocates a new value
  in O(1) (the VM stores a lazy rope and flattens it on first use), so building
  a Text with `s = s + part` in a loop is linear in the result's length.
* Interactive programs read line-based input with `core.read_line`; the
  returned Text never includes the line terminator, and `""` means end of input.
  `core.write` prints without a newline (useful for prompts) and flushes.
* `random` is seeded from the operating system; `random.seed` makes a run
  reproducible.
* `threads.spawn` runs a task on another operating-system thread with its own
  heap and VM; values cross the boundary by value, so threads never share
  mutable state. Joining returns the task's result or re-raises its runtime
  error. See `docs/threads.md`.
* Recursion is limited to 1024 frames (`MTX4008`).

## 7. Diagnostics

Every diagnostic is a block:

```
MUTYX COMPILER ERROR

Code: MTX2004
File: hello.mtyx
Line: 8
Column: 14

Problem:
Cannot assign Text to Number.

Suggestion:
Convert with core.to_text(value), or use a Text expression.
```

The source line and a caret are added when the source is available. Code
families: `1xxx` lexical/syntax, `2xxx` semantic/type, `3xxx` bytecode/loader,
`4xxx` runtime. The full registry lives in `compiler/diagnostics.py`.

## 8. Systems mode (separate subset)

`mutyx native build` compiles a subset of MutyX to native i386 code instead of
bytecode; `mutyx native build64` compiles the same subset for x86_64 long mode
with a true 64-bit ABI (REX.W values, 8-byte pointers/frames, heap and stack
above 4 GiB). Number is signed 32-bit on i386 and signed 64-bit on x86_64, and
literals are range-checked per target. It supports Boolean, Pointer, tasks,
`when`, `loop`, `display` of Number/Boolean/text literals, and `unsafe` blocks
with `memory.*`/`io.*`. It rejects Decimal, Text entities, structures, lists
and imports with `MTX5002`; managed behaviour above describes the VM only.

```mutyx
unsafe {
    entity block: Pointer = memory.alloc(16)
    memory.store(block, 42)
    display memory.load(block)
    memory.free(block)
}
```

## 9. Complete example

```mutyx
entity username = "MutyX Developer"

display "Welcome to MutyX!"
display username
```

```
$ mutyx build hello.mtyx
$ mutyx run hello.mtyxc
Welcome to MutyX!
MutyX Developer
```

## 9. Explicit non-goals for 0.3

Maps, generics, exceptions, closures, user-written modules, threads, async,
`while` loops, string interpolation, operator overloading, packages, formatter,
debugger and native code generation are all planned but absent. Lists cannot
nest directly (`Number[][]`), a list cannot be resized from the language except
through `collections`, and structure fields are fixed after declaration. See
`docs/status.md` for the honest milestone table.
