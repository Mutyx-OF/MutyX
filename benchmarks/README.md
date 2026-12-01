# MutyX benchmark suite

Twenty programs under `cases/` measure the managed VM's Text operations, its
general interpreter paths and its threads module. Each case prints a deterministic result; the
expected output lives next to it in `cases/<name>.out`, so a benchmark run also
verifies that the program still computes the same answer.

```bash
python3 benchmarks/bench.py                     # all cases, median of 3 runs
python3 benchmarks/bench.py --iterations 5      # more samples
python3 benchmarks/bench.py --case concat_build # one case
python3 benchmarks/bench.py --json /tmp/new.json
python3 benchmarks/bench.py --compare /tmp/base.json
```

Each iteration creates a fresh `VirtualMachine`, compiles the case once, and
measures wall time around `VirtualMachine.run()`. `--json` records median/min
time, executed VM steps and an output hash; `--compare` prints the speedup
against an earlier JSON file, which is how the lazy-Text/GC change was
measured against a pristine `MutyX` checkout.

| Case | What it measures |
| --- | --- |
| `concat_build` | 200 000 single-character `s = s + "x"` appends (quadratic before the rope) |
| `concat_parts` | 50 000 appends of `core.to_text(i % 10)` |
| `text_flatten` | building a 200 000-character rope, then one slice forces a flatten |
| `text_length` | 100 000 `text.length` reads on a 200 000-character Text |
| `text_compare` | 20 000 equality checks on equal 2 000-character Texts |
| `text_slice` | 200 000 ten-character slices of a 100 000-character Text |
| `text_index` | 100 000 `text.code_at` / `text.char_at` reads |
| `text_search` | `contains` / `index_of` misses over a 10 000-character Text |
| `text_transform` | 500 rounds of `upper`/`lower`/`trim`/`replace` |
| `text_repeat` | 1 000 repeats of a 10 000-character Text |
| `text_split_join` | 2 000 `text.split` + `collections.join` round trips |
| `text_from_codes` | bulk `text.from_codes` and single `text.from_code` appends |
| `text_churn` | 100 000 short-lived Texts through `upper(to_text(i))` |
| `text_heap_churn` | 20 000 structures holding a Text and a list, for GC |
| `loop_baseline` | 500 000 arithmetic iterations with no allocation |
| `task_recursion` | `fib(22)`, ~57 000 task calls |
| `list_ops` | 200 000 list pushes, a `loop each` sum, and sorting 20 000 numbers |
| `number_ops` | 500 000 integer operations including floored `%` |
| `threads_io` | four 100 ms blocking tasks on OS threads (~100 ms total, not 400 ms) |
| `threads_tasks` | four CPU-bound tasks spawned as threads and joined |

`python -m unittest tests.test_benchmark_suite -v` runs every case once and
checks all of the expected outputs.
