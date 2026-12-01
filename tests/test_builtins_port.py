"""Differential tests for the Phase 0 runtime builtins.

The CLI port needs four things the managed runtime did not have: binary file
output, a standard-error stream, command-line arguments and an ISO-8601
formatter.  Each is one class here, and each is held to the Python behaviour
it reproduces:

============================  =============================================
`filesystem.write_bytes`      ``open(path, "wb").write(bytes(values))``
`core.write_error`            ``print(text, end="", file=sys.stderr)``
`system.args`                 ``sys.argv`` after the program file
`time.iso8601`                ``datetime(1970, 1, 1, UTC) + timedelta(seconds=n)``
============================  =============================================

The MutyX side is real source, compiled and run on the VM, so a signature that
is missing from ``bootstrap/builtins.mtyx`` fails here as a compile error.
The last class runs ``bootstrap/analyzedump.mtyx`` over one program that calls
all four, which is the port's own analyser reading the generated table - the
other half of keeping the two tables in sync.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from compiler.diagnostics import MTX_ARGUMENT_ERROR, MTX_RUNTIME_IO_ERROR
from runtime.vm import VirtualMachine
from tests.support import ROOT, ProgramError, compile_program, run_source

ANALYZEDUMP = os.path.join(ROOT, "bootstrap", "analyzedump.mtyx")


def mutyx_path(path: str) -> str:
    """A path spelling the MutyX filesystem resolver can use on both hosts."""
    return path.replace("\\", "/")


def run_capturing(source: str, **options) -> tuple[str, str, object]:
    """Compile and run *source*, returning stdout, stderr and the result."""
    program = compile_program(source)
    output: list[str] = []
    errors: list[str] = []
    vm = VirtualMachine(
        program, output=output.append, error_output=errors.append, **options
    )
    result = vm.run()
    if not result.ok:
        raise ProgramError(f"runtime error: {result.error}")
    return "".join(output), "".join(errors), result


def run_failure(source: str, **options):
    """Run *source* and return the VM result, which is expected to have failed."""
    program = compile_program(source)
    vm = VirtualMachine(
        program,
        output=lambda _: None,
        error_output=lambda _: None,
        **options,
    )
    result = vm.run()
    if result.error is None:
        raise ProgramError("expected the program to fail, but it succeeded")
    return result


class WriteBytesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="mutyx-write-bytes-")
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.target = mutyx_path(os.path.join(self.directory, "image.bin"))

    def write_source(self, values: list[int]) -> str:
        numbers = ", ".join(str(value) for value in values)
        return (
            "include filesystem\n\n"
            f"entity data: Number[] = [{numbers}]\n"
            f'filesystem.write_bytes("{self.target}", data)\n'
        )

    def test_every_byte_value_round_trips(self):
        values = list(range(256))
        output, _, _ = run_source(self.write_source(values))
        self.assertEqual(output, "")

        with open(self.target, "rb") as handle:
            written = handle.read()
        # The reference: the same numbers through Python's binary mode.
        self.assertEqual(written, bytes(values))

    def test_read_bytes_reads_back_what_write_bytes_wrote(self):
        values = [0, 1, 65, 255]
        numbers = ", ".join(str(value) for value in values)
        source = (
            "include collections\n"
            "include core\n"
            "include filesystem\n\n"
            f"entity data: Number[] = [{numbers}]\n"
            f'filesystem.write_bytes("{self.target}", data)\n'
            f'entity back = filesystem.read_bytes("{self.target}")\n'
            "display core.to_text(collections.length(back))\n"
            "display core.to_text(back[0])\n"
            "display core.to_text(back[3])\n"
        )
        lines = run_source(source)[0].splitlines()
        reference = list(bytes(values))
        self.assertEqual(lines, [str(len(reference)), "0", "255"])

    def test_a_non_byte_value_is_rejected_before_anything_is_written(self):
        result = run_failure(self.write_source([1, 256]))
        self.assertEqual(result.error.code, MTX_ARGUMENT_ERROR)
        self.assertEqual(
            result.error.message,
            "filesystem.write_bytes needs a byte value in 0..255, but got 256.",
        )
        self.assertFalse(os.path.exists(self.target))

    def test_write_bytes_respects_the_filesystem_sandbox(self):
        allowed = tempfile.mkdtemp(prefix="mutyx-root-")
        self.addCleanup(shutil.rmtree, allowed, True)
        with mock.patch.dict(os.environ, {"MUTYX_FS_ROOT": allowed}):
            result = run_failure(self.write_source([1, 2, 3]))
        self.assertEqual(result.error.code, MTX_RUNTIME_IO_ERROR)
        self.assertFalse(os.path.exists(self.target))


class WriteErrorTests(unittest.TestCase):
    def test_stdout_and_stderr_stay_separate_and_ordered(self):
        source = (
            "include core\n\n"
            'core.write("a")\n'
            'core.write_error("oops")\n'
            'core.write("b")\n'
            'core.write_error("!")\n'
        )
        log: list[tuple[str, str]] = []
        program = compile_program(source)
        vm = VirtualMachine(
            program,
            output=lambda text: log.append(("out", text)),
            error_output=lambda text: log.append(("err", text)),
        )
        result = vm.run()
        self.assertTrue(result.ok, result.error)

        # The reference: Python writing the same strings to the two streams in
        # the same order.  Neither stream gains a trailing newline.
        reference: list[tuple[str, str]] = []
        reference.append(("out", "a"))
        reference.append(("err", "oops"))
        reference.append(("out", "b"))
        reference.append(("err", "!"))
        self.assertEqual(log, reference)
        self.assertEqual(
            "".join(text for stream, text in log if stream == "out"), "ab"
        )
        self.assertEqual(
            "".join(text for stream, text in log if stream == "err"), "oops!"
        )

    def test_stderr_is_the_default_stream(self):
        program = compile_program('include core\n\ncore.write_error("x")\n')
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            vm = VirtualMachine(program, output=lambda _: None)
            result = vm.run()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(stream.getvalue(), "x")


class ArgumentsTests(unittest.TestCase):
    SOURCE = (
        "include collections\n"
        "include core\n"
        "include system\n\n"
        "entity values = system.args()\n"
        "display core.to_text(collections.length(values))\n"
        "loop each values as value {\n"
        '    display "arg:" + value\n'
        "}\n"
    )

    def test_the_host_arguments_reach_the_program_in_order(self):
        arguments = ["hello", "two words", ""]
        output, _, _ = run_capturing(self.SOURCE, arguments=arguments)
        self.assertEqual(
            output.splitlines(),
            [str(len(arguments))] + [f"arg:{value}" for value in arguments],
        )

    def test_a_program_without_arguments_sees_an_empty_list(self):
        output, _, _ = run_capturing(self.SOURCE)
        self.assertEqual(output.splitlines(), ["0"])

    def test_each_call_returns_a_fresh_list(self):
        source = (
            "include collections\n"
            "include core\n"
            "include system\n\n"
            "entity first = system.args()\n"
            'collections.push(first, "extra")\n'
            "display core.to_text(collections.length(system.args()))\n"
        )
        output, _, _ = run_capturing(source, arguments=["x"])
        self.assertEqual(output.splitlines(), ["1"])


class StdoutConsoleTests(unittest.TestCase):
    def test_stdout_console_predicate_reads_stdout_not_stdin(self):
        source = (
            "include system\n"
            "include core\n\n"
            "display core.to_text(system.stdout_is_console())\n"
        )

        class Terminal:
            def isatty(self):
                return True

        # The VM receives its visible output through a callback, while the
        # predicate must still model the host stdout used by the CLI.
        with mock.patch("stdlib.system.sys.stdout", Terminal()):
            output, _, _ = run_capturing(source)
        self.assertEqual(output, "true\n")


class Iso8601Tests(unittest.TestCase):
    #: Independently written, not recomputed with the formatter under test:
    #: the epoch, one second later, a leap day, a recent instant, a day before
    #: the epoch and the last second of year 9999.  ``fromtimestamp`` cannot
    #: produce the negative one on Windows, which is why the builtin adds from
    #: the epoch instead.
    CASES = {
        0: "1970-01-01T00:00:00+00:00",
        1: "1970-01-01T00:00:01+00:00",
        951782400: "2000-02-29T00:00:00+00:00",
        1700000000: "2023-11-14T22:13:20+00:00",
        -86400: "1969-12-31T00:00:00+00:00",
        253402300799: "9999-12-31T23:59:59+00:00",
    }

    def test_matches_python_isoformat(self):
        source = "include time\n\n" + "\n".join(
            f"display time.iso8601({instant})" for instant in self.CASES
        )
        output, _, _ = run_capturing(source)
        self.assertEqual(output.splitlines(), list(self.CASES.values()))

    def test_the_compiler_timestamp_is_reproducible(self):
        # tests/test_pipeline_port.py stamps every image with this exact value;
        # the formatter has to produce it from the same instant.
        output, _, _ = run_capturing("include time\n\ndisplay time.iso8601(0)\n")
        self.assertEqual(output, "1970-01-01T00:00:00+00:00\n")

    def test_an_unrepresentable_instant_is_rejected(self):
        result = run_failure("include time\n\ndisplay time.iso8601(9223372036854775807)\n")
        self.assertEqual(result.error.code, MTX_ARGUMENT_ERROR)
        self.assertEqual(
            result.error.message,
            "time.iso8601 needs a timestamp the calendar can represent.",
        )


class PortSignatureTableTests(unittest.TestCase):
    def test_the_port_analyser_accepts_every_new_builtin(self):
        directory = tempfile.mkdtemp(prefix="mutyx-surface-")
        self.addCleanup(shutil.rmtree, directory, True)
        path = mutyx_path(os.path.join(directory, "surface.mtyx"))
        source = (
            "include collections\n"
            "include core\n"
            "include filesystem\n"
            "include system\n"
            "include time\n\n"
            'filesystem.write_bytes("out.bin", [1, 2, 3])\n'
            'core.write_error("e")\n'
            "entity values = system.args()\n"
            "display core.to_text(collections.length(values))\n"
            "display time.iso8601(0)\n"
        )
        with open(path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(source)

        environment = dict(os.environ)
        environment["MUTYX_ANALYZE_FILES"] = path
        result = subprocess.run(
            [sys.executable, "mutyx.py", "run", "bootstrap/analyzedump.mtyx"],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            timeout=600,
        )
        text = result.stdout.decode("utf-8", "replace")
        if result.returncode != 0:
            self.fail(
                "the port analyser failed to run:\n"
                + (text + result.stderr.decode("utf-8", "replace"))[-3000:]
            )
        errors = [line for line in text.splitlines() if line.startswith("SERR|")]
        self.assertEqual(errors, [], f"the port rejected a valid call: {errors}")


if __name__ == "__main__":
    unittest.main()
