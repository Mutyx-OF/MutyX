#!/usr/bin/env python3
"""MutyX benchmark suite.

Runs every program in ``benchmarks/cases`` on the managed VM, checks its output
against the checked-in ``.out`` file, and reports median / minimum wall time per
case.  Results can be written as JSON and compared against another run, which is
how the lazy-Text/GC work was measured against a pristine checkout.

Usage::

    python3 benchmarks/bench.py                       # run everything
    python3 benchmarks/bench.py --iterations 5        # more samples
    python3 benchmarks/bench.py --case concat_build   # one case (repeatable)
    python3 benchmarks/bench.py --json /tmp/new.json
    python3 benchmarks/bench.py --compare /tmp/base.json
    python3 benchmarks/bench.py --write-expected      # regenerate .out files

Exit code is 0 only when every case runs without a runtime error and produces
its expected output.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from compiler.pipeline import compile_source  # noqa: E402
from runtime.vm import VirtualMachine  # noqa: E402

CASES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases")


def case_names() -> list[str]:
    return sorted(
        name[: -len(".mtyx")]
        for name in os.listdir(CASES_DIR)
        if name.endswith(".mtyx")
    )


def expected_path(name: str) -> str:
    return os.path.join(CASES_DIR, name + ".out")


def compile_case(name: str):
    path = os.path.join(CASES_DIR, name + ".mtyx")
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    result = compile_source(source, file=path, base_dir=CASES_DIR)
    if not result.ok:
        raise SystemExit(
            f"benchmark '{name}' failed to compile:\n{result.diagnostics.render()}"
        )
    return result.program


def run_case(name: str, iterations: int = 3, gc_threshold: int | None = None) -> dict:
    """Run one benchmark *iterations* times in fresh VMs and collect timings."""
    program = compile_case(name)
    times: list[float] = []
    outputs: list[str] = []
    steps = 0

    for _ in range(iterations):
        chunks: list[str] = []
        vm = VirtualMachine(
            program,
            output=chunks.append,
            gc_threshold=gc_threshold if gc_threshold is not None else 64 * 1024,
        )
        start = time.perf_counter()
        result = vm.run()
        elapsed = time.perf_counter() - start
        if not result.ok:
            raise SystemExit(f"benchmark '{name}' failed at runtime: {result.error}")
        times.append(elapsed * 1000.0)
        outputs.append("".join(chunks))
        steps = result.steps

    for output in outputs[1:]:
        if output != outputs[0]:
            raise SystemExit(f"benchmark '{name}' produced non-deterministic output")

    return {
        "iterations": iterations,
        "median_ms": round(statistics.median(times), 3),
        "min_ms": round(min(times), 3),
        "steps": steps,
        "output": outputs[0],
        "output_sha": _sha(outputs[0]),
    }


def _sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def check_expected(name: str, output: str) -> bool:
    path = expected_path(name)
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read() == output


def write_expected(name: str, output: str) -> None:
    with open(expected_path(name), "w", encoding="utf-8", newline="") as handle:
        handle.write(output)


def compare(results: dict, baseline: dict) -> None:
    base_cases = baseline.get("cases", {})
    print()
    print(f"{'case':<22}{'baseline ms':>12}{'now ms':>10}{'speedup':>10}{'change':>10}")
    print("-" * 64)
    for name in sorted(results):
        if name not in base_cases:
            continue
        base = base_cases[name]["median_ms"]
        now = results[name]["median_ms"]
        speedup = base / now if now else float("inf")
        change = (now - base) / base * 100.0 if base else 0.0
        print(f"{name:<22}{base:>12.1f}{now:>10.1f}{speedup:>9.2f}x{change:>+9.1f}%")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--iterations", "-n", type=int, default=3,
        help="fresh-VM runs per case (default 3; the median is reported)",
    )
    parser.add_argument(
        "--case", action="append", dest="cases", metavar="NAME",
        help="only run this case (repeatable)",
    )
    parser.add_argument("--json", metavar="PATH", help="write results as JSON")
    parser.add_argument(
        "--compare", metavar="PATH", help="compare against an earlier JSON result",
    )
    parser.add_argument(
        "--write-expected", action="store_true",
        help="regenerate the .out files instead of checking them",
    )
    parser.add_argument(
        "--gc-threshold", type=int, default=None,
        help="override the VM's GC threshold in bytes",
    )
    parser.add_argument("--list", action="store_true", help="list case names and exit")
    args = parser.parse_args(argv)

    available = case_names()
    if args.list:
        print("\n".join(available))
        return 0
    selected = args.cases or available
    unknown = [name for name in selected if name not in available]
    if unknown:
        parser.error("unknown case(s): " + ", ".join(unknown))
    if args.iterations < 1:
        parser.error("--iterations must be at least 1")

    results: dict[str, dict] = {}
    failures: list[str] = []
    suite_start = time.perf_counter()

    print(
        f"{'case':<22}{'median ms':>10}{'min ms':>9}{'steps':>12}  status",
        flush=True,
    )
    print("-" * 62, flush=True)

    for name in selected:
        entry = run_case(name, args.iterations, args.gc_threshold)
        output = entry.pop("output")
        results[name] = entry
        if args.write_expected:
            write_expected(name, output)
            status = "written"
        elif check_expected(name, output):
            status = "ok"
        else:
            status = "OUTPUT MISMATCH"
            failures.append(name)
        print(
            f"{name:<22}{entry['median_ms']:>10.1f}{entry['min_ms']:>9.1f}"
            f"{entry['steps']:>12}  {status}",
            flush=True,
        )

    total = time.perf_counter() - suite_start
    print("-" * 62)
    print(f"{len(results)} cases in {total:.2f}s")

    if args.json:
        payload = {
            "cases": results,
            "meta": {
                "iterations": args.iterations,
                "gc_threshold": args.gc_threshold,
                "python": sys.version.split()[0],
                "total_seconds": round(total, 3),
            },
        }
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
        print(f"wrote {args.json}")

    if args.compare:
        with open(args.compare, encoding="utf-8") as handle:
            compare(results, json.load(handle))

    if failures:
        print("output mismatch: " + ", ".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
