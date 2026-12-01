# Learn MutyX in six lessons

This is a hands-on tutorial, not a reference. Each lesson is a file in
[`learn/`](../learn) that you run, edit and break. Six lessons, plus an appendix
that turns pseudocode into a running program. The normative description of
the language is [`language.md`](language.md); come back to it when you want the
exact rule.

MutyX is **not** Python. The compiler and virtual machine are written in Python,
so you need Python 3.10+ installed to run them, but no MutyX program is ever
translated to Python. `pip install -e .` installs the *compiler*, not the
language.

## Before you start

From the repository root:

```bash
python mutyx.py version
python mutyx.py run learn/01_basics.mtyx
```

Two commands carry the whole tutorial:

| Command | What it does |
| --- | --- |
| `python mutyx.py check FILE` | parse + type-check only. Fast. Use it constantly. |
| `python mutyx.py run FILE` | compile and execute. |

Four rules that explain most beginner errors:

1. **Statements are lines, blocks are braces.** No indentation rules, no
   semicolons needed.
2. **Everything is typed.** `Number` (64-bit integer), `Decimal` (double),
   `Text`, `Boolean`, `Void`, `T[]` lists, and structures you declare.
3. **`/` is always `Decimal`.** `10 / 4` is `2.5`, never `2`.
4. **Names are explicit.** There are no globals, no closures, no overloading.

---

## Lesson 1 — Values, types and text

File: [`learn/01_basics.mtyx`](../learn/01_basics.mtyx)

```mutyx
include math
include text

entity name = "MutyX learner"      # Text
entity year = 2026                 # Number
entity ratio = 0.75                # Decimal
entity ready = true                # Boolean

display "Hello, " + name + "!"
display "Name length: " + core.to_text(text.length(name))

display 10 / 4                     # 2.5
display math.floor(10 / 4)         # 2
display 10 % 3                     # 1
display -10 % 3                    # 2
```

Output:

```text
Hello, MutyX learner!
2026
0.75
true
Name length: 13
2.5
2
1
2
9.0
50
5.0
123!
```

What matters here:

- `entity` declares a variable and **needs an initialiser**. The type is
  inferred from it, or written explicitly: `entity price: Decimal = 12`.
- `display` prints one line. A `Decimal` always shows its point (`4.0`), which
  is how you can tell a `Decimal` from a `Number` in output.
- There is no implicit conversion between `Text` and numbers. `"a" + 1` is a
  compile error (`MTX2009`); write `core.to_text(1)`.
- `Number` widens to `Decimal` for free. `Decimal` → `Number` needs
  `math.floor` / `math.ceil` / `math.round` / `core.to_number`.
- `%` is a *floored* remainder, matching `//`-style division: `-10 % 3` is `2`,
  not `-1`.
- Negation is `not` for Booleans and a leading `-` for numbers. `!` is not an
  operator.

**Try it:** print `7 / 2`, then `math.floor(7 / 2)`, then `-7 % 2`. Predict each
before you run.

---

## Lesson 2 — Branching and loops

File: [`learn/02_branch_loops.mtyx`](../learn/02_branch_loops.mtyx)

```mutyx
entity score = 72

when score >= 90 {
    display "grade A"
} elsewhen score >= 70 {
    display "grade B"
} else {
    display "grade F"
}
```

`elsewhen` **is** the else-if: it takes a condition. `else` takes none and must
be last. Conditions must be `Boolean` (`MTX2004` otherwise), so `when score {`
is an error — write `when score > 0 {`.

The three loops:

```mutyx
loop 3 { ... }                  # exactly 3 times; the count is evaluated once
loop { ... }                    # forever, until break
loop each values as item { ... }  # every element of a list, in order
```

`break` leaves the innermost loop, `continue` jumps to its next iteration.
Both are rejected outside a loop (`MTX2014`). In a counted loop the counter
still advances when you `continue`.

Output of the lesson:

```text
grade B
light jacket is fine
tick
tick
tick
n = 1
n = 3
n = 4
guess = 21
sum = 30
a, b, c
```

**Try it:** make the countdown print `n = 1..5` but skip `3`, using `continue`.
Then rewrite it as `loop each` over a list.

---

## Lesson 3 — Tasks

File: [`learn/03_tasks.mtyx`](../learn/03_tasks.mtyx)

```mutyx
task add(a: Number, b: Number) -> Number {
    return a + b
}

task banner(title: Text) {
    display "== " + title + " =="
}
```

A task with no `-> Type` is `Void`. Rules that catch people:

- Tasks live at the **top level only**. There are no nested tasks and no
  closures.
- Every call is checked at compile time: `add(1, "2")` is `MTX2013`,
  `add(1)` is `MTX2006`.
- A non-`Void` task must return on **every** path (`MTX2008`). `when` without
  `else` does not count as returning, unless a final `return` follows.
- Recursion is allowed and tasks can call each other in any order.
- `return` with no value is only valid in a `Void` task.

Output:

```text
== tasks ==
5
2.25
120
55
4.0
```

**Try it:** write `task power(base: Number, exponent: Number) -> Number` that
computes `base ** exponent` with a loop — MutyX has no `**` operator. Then write
`task is_even(n: Number) -> Boolean`.

---

## Lesson 4 — Structures and lists

File: [`learn/04_structs_lists.mtyx`](../learn/04_structs_lists.mtyx)

```mutyx
structure Point {
    x: Decimal,
    y: Decimal
}

entity p = Point(2, 3.5)     # positional, in field order
display p                     # Point(x=2.0, y=3.5)
p.x = 10.0
```

Structures are nominal: two structures with identical fields are still
different types. Fields can be primitives, lists or other structures, but a
structure can only use structures declared **before** it. Values are passed by
reference, and there are no methods — use a task that takes the structure.

Lists are typed and mutable:

```mutyx
entity numbers: Number[] = [5, 3, 9, 1]
entity empty: Number[] = []          # needs the annotation
numbers[2] = 90
collections.push(numbers, 7)
collections.sort_numbers(numbers)
```

- Indexing is bounds-checked at runtime (`MTX4013`), so guard with
  `collections.length(xs)`.
- `xs[i] += 1` is rejected; write `xs[i] = xs[i] + 1`.
- `collections.join` only accepts `Text[]`.

Output:

```text
Point(x=2.0, y=3.5)
2.0
15.0
edge
3.5
[5, 3, 9, 1]
9
[5, 3, 90, 1]
[1, 3, 5, 7, 90]
5
ada & alan & grace
0.0
1.0
2.0
```

**Try it:** add `z: Decimal` to `Point`, then fix every constructor call the
compiler complains about. That error message is the point of the exercise.

---

## Lesson 5 — Threads

File: [`learn/05_threads.mtyx`](../learn/05_threads.mtyx)

```mutyx
include threads
include time

task crunch(id: Number) -> Number {
    time.sleep(300)
    return id * id
}

entity a = threads.spawn("crunch", [1])
entity total = threads.join_number(a)
```

`spawn` names a **declared task** and passes its arguments as a list; the
arguments are type-checked before the thread starts. `join_*` waits and copies
the result back. Each thread gets its own heap, so values cross **by value** —
no shared state, no locks, no data races.

Output on a 2-core machine:

```text
cpu_count = 2
total = 30
elapsed ms = 304
```

Four 300 ms sleeps finished in ~304 ms instead of ~1200 ms, because the sleeps
overlap. Important for expectations: MutyX runs on CPython, so *blocking* work
overlaps but CPU-bound work does not get faster — threads give you concurrency,
not parallel number-crunching.

**Try it:** spawn eight workers that each `time.sleep(500)` and join them all.
Time it. Then change the task to count in a loop instead of sleeping and see the
time stop improving.

---

## Lesson 6 — Your own modules

Files: [`learn/06_include.mtyx`](../learn/06_include.mtyx),
[`learn/lib/stats.mtyx`](../learn/lib/stats.mtyx)

```mutyx
include "lib/stats.mtyx"

entity s = stats_of([10, 20, 30, 40])
display s.mean      # 25.0
```

The path is resolved relative to the **including file**, so it works from any
working directory. An included file shares its structures and tasks (and its own
`include`s), and nothing else: its top-level `entity` declarations and
`display` calls are *its own program* and do not run in yours. That is why
`stats.mtyx` can print a self-test and still be a library.

Output of lesson 6, then of the library run on its own:

```text
4
100.0
25.0
```

```text
stats self-test: mean = 2.0
```

Other rules: includes are expanded once (diamonds are fine), cycles are
`MTX1013`, depth over 16 is `MTX1014`, and two files declaring the same task or
structure is `MTX2007`.

---

## Error codes you will actually meet

| Code | Meaning |
| --- | --- |
| `MTX2001` | unknown type in a structure field |
| `MTX2002` | unknown field on a structure |
| `MTX2003` | module used without `include` |
| `MTX2004` | type mismatch (e.g. non-Boolean condition, list of mixed types) |
| `MTX2006` | wrong number of arguments |
| `MTX2007` | redeclaration in the same scope, or in two included files |
| `MTX2008` | non-Void task can finish without returning |
| `MTX2009` | wrong operand type (e.g. `Text + Number`) |
| `MTX2013` | wrong argument type |
| `MTX2014` | `break`/`continue` outside a loop, `return` outside a task |
| `MTX1015` | source nested too deeply to analyse — split the expression |
| `MTX3001` | included file missing |
| `MTX4003` | integer overflow at runtime |
| `MTX4009` | text index out of range |
| `MTX4013` | list index out of range |

## Appendix — From pseudocode to MutyX

File: [`learn/07_pseudocode.mtyx`](../learn/07_pseudocode.mtyx)

This is the whole reason MutyX is teachable: a program written the way you
would write pseudocode on paper usually *is* valid MutyX, with types added.

| On paper | In MutyX |
| --- | --- |
| `set x to 5` | `entity x = 5` |
| `print x` | `display x` |
| `if c then ... else if d then ... else ...` | `when c { ... } elsewhen d { ... } else { ... }` |
| `repeat 10 times` | `loop 10 { ... }` |
| `while c do ...` | `loop { when not c { break } ... }` |
| `for each v in A` | `loop each A as v { ... }` |
| `procedure f(a, b) returns n` | `task f(a: Number, b: Number) -> Number` |
| `procedure f(a)` (no result) | `task f(a: Number)` → `Void` |
| `append v to A` | `collections.push(A, v)` |
| `length(A)` | `collections.length(A)` |

So this pseudocode:

```text
procedure bubble_sort(A):
    repeat until no swaps:
        for i = 1 to length(A) - 1:
            if A[i-1] > A[i] then swap them
```

becomes this, and runs unchanged:

```mutyx
task bubble_sort(values: Number[]) {
    entity swapped = true
    loop {
        swapped = false
        entity i = 1
        loop collections.length(values) - 1 {
            when values[i - 1] > values[i] {
                entity temp = values[i - 1]
                values[i - 1] = values[i]
                values[i] = temp
                swapped = true
            }
            i = i + 1
        }
        when not swapped {
            break
        }
    }
}
```

Run the whole lesson:

```bash
python mutyx.py run learn/07_pseudocode.mtyx
```

```text
sorted:  47, 61, 72, 88, 95, 100
average: 77.16666666666667
highest: 100

  47  grade F
  61  grade D
  72  grade C
  88  grade B
  95  grade A
  100  grade A
```

### Where the pseudocode habit stops working

Pseudocode forgives; a compiler does not. Four places where you must be more
explicit than on paper:

1. **Every value has one type.** `total = 0` then `total = total + 0.5` is a
type error; start with `entity total = 0.0` when you mean a `Decimal`.
2. **`/` is real division.** `average` above returns `Decimal` on purpose; if
you want whole numbers, say `math.floor(...)`.
3. **A function that returns something must return on every path.** A `when`
   chain with no `else` does not count — end with a `return`.
4. **Lists are bounds-checked.** `A[i]` past the end is a runtime error
   (`MTX4013`), not a silently missing value.

## Where to go next

- [`language.md`](language.md) — the full grammar, operator precedence, and
  every standard-library signature.
- [`gui.md`](gui.md) — drawing, widgets and the window loop.   `gui/calculator.mtyx`
  and `gui/scientific.mtyx` are readable once you know lessons 1–4; the
  scientific calculator's expression parser is lesson 3 and 4 combined.
- [`threads.md`](threads.md) — the thread model in more detail.
- [`llvm.md`](llvm.md) — compiling to a native executable (needs `clang` + `lld`).
- [`../benchmarks/README.md`](../benchmarks/README.md) — how to measure your own
  programs instead of guessing.
