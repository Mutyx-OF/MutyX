"""Native LLVM support for the managed system.args() contract."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

from compiler.llvm import find_clang
from tests.support import ROOT


class NativeArgumentsTests(unittest.TestCase):
    def test_unicode_text_runtime_cross_compiles_for_elf_targets(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = (
            "include text\n"
            'entity value = "café\\0"\n'
            "display text.length(value)\n"
            "display text.code_at(value, 3)\n"
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-unicode-cross-") as directory:
            source_path = os.path.join(directory, "unicode.mtyx")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            for target in ("linux", "freebsd"):
                with self.subTest(target=target):
                    executable = os.path.join(directory, f"unicode-{target}")
                    build = subprocess.run(
                        [
                            sys.executable, "mutyx.py", "llvm", "build", source_path,
                            "--target", target, "-o", executable,
                        ],
                        cwd=ROOT,
                        capture_output=True,
                        timeout=120,
                    )
                    self.assertEqual(
                        build.returncode, 0, build.stderr.decode("utf-8", "replace")
                    )
                    self.assertTrue(os.path.isfile(executable))

    def test_native_text_uses_unicode_codepoints_and_preserves_nul(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = (
            "include core\ninclude text\n"
            "include filesystem\n"
            'entity value = "Aé😀\\0Z"\n'
            'filesystem.write_text("written.txt", value)\n'
            'entity raw = filesystem.read_text("raw.txt")\n'
            "display text.length(value)\n"
            "display text.code_at(value, 1)\n"
            "display text.code_at(value, 2)\n"
            "display text.code_at(value, 3)\n"
            "display text.char_at(value, 3)\n"
            "display text.slice(value, 1, 4)\n"
            'display text.index_of(value, "😀")\n'
            'display core.to_text(text.contains(value, "\\0"))\n'
            'display text.trim("  x  ")\n'
            'display core._text_from_codes([65, 0, 128512])\n'
            "display text.length(raw)\n"
            "display text.code_at(raw, 1)\n"
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-unicode-text-") as directory:
            source_path = os.path.join(directory, "unicode.mtyx")
            executable = os.path.join(directory, "unicode.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            with open(os.path.join(directory, "raw.txt"), "wb") as handle:
                handle.write(b"A\x00Z")
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], cwd=directory, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertEqual(
                run.stdout.splitlines(),
                [
                    b"5", b"233", b"128512", b"0", b"\x00",
                    "é😀\x00".encode("utf-8"), b"2", b"true", b"x",
                    "A\x00😀".encode("utf-8"), b"3", b"0",
                ],
            )
            with open(os.path.join(directory, "written.txt"), "rb") as handle:
                self.assertEqual(handle.read(), "Aé😀\x00Z".encode("utf-8"))

    def test_llvm_string_literals_escape_quotes_and_backslashes(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = r'display "quote: \" slash: \\"' + "\n"
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-string-escape-") as directory:
            source_path = os.path.join(directory, "escape.mtyx")
            executable = os.path.join(directory, "escape.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertEqual(run.stdout, b'quote: " slash: \\\n')

    def test_stdout_console_predicate_is_available_natively(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = (
            "include system\ninclude core\n"
            "display core.to_text(system.stdout_is_console())\n"
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-stdout-tty-") as directory:
            source_path = os.path.join(directory, "stdout.mtyx")
            executable = os.path.join(directory, "stdout.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertEqual(run.stdout, b"false\n")

    def test_time_contract_matches_managed_utc_format(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = (
            "include time\n"
            "display time.iso8601(0)\n"
            "display time.iso8601(-1)\n"
            "display time.iso8601(951782400)\n"
            "display time.iso8601(253402300799)\n"
            "display time.now()\n"
            "display time.millis()\n"
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-time-") as directory:
            source_path = os.path.join(directory, "time.mtyx")
            executable = os.path.join(directory, "time.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            lines = run.stdout.decode("ascii").splitlines()
            self.assertEqual(
                lines[:4],
                [
                    "1970-01-01T00:00:00+00:00",
                    "1969-12-31T23:59:59+00:00",
                    "2000-02-29T00:00:00+00:00",
                    "9999-12-31T23:59:59+00:00",
                ],
            )
            now = int(lines[4])
            millis = int(lines[5])
            self.assertLessEqual(abs(millis // 1000 - now), 2)
            self.assertLess(abs(millis - int(__import__("time").time() * 1000)), 10_000)

    def test_time_iso8601_rejects_out_of_calendar_timestamp(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = "include time\ndisplay time.iso8601(253402300800)\n"
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-time-range-") as directory:
            source_path = os.path.join(directory, "time.mtyx")
            executable = os.path.join(directory, "time.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 1)
            self.assertIn(b"MTX4011: time.iso8601 needs a timestamp the calendar can represent.", run.stderr)

    def test_arguments_keep_order_empty_values_and_unicode(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = (
            "include collections\n"
            "include system\n"
            'display collections.join(system.args(), "|")\n'
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-args-") as directory:
            source_path = os.path.join(directory, "args.mtyx")
            executable = os.path.join(directory, "args.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [
                    sys.executable,
                    "mutyx.py",
                    "llvm",
                    "build",
                    source_path,
                    "-o",
                    executable,
                ],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run(
                [executable, "first", "two words", "", "-x", "caf\u00e9", "\u4e16\u754c"],
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertEqual(
                run.stdout,
                "first|two words||-x|caf\u00e9|\u4e16\u754c\n".encode("utf-8"),
            )


    def test_native_portable_builtins_and_file_io(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = (
            "include collections\n"
            "include core\n"
            "include filesystem\n"
            "include math\n"
            "include system\n"
            "include text\n"
            'entity numbers: Number[] = [3, 1, 2, 1]\n'
            "collections.sort_numbers(numbers)\n"
            'display core.to_text(numbers)\n'
            'display core.to_text(collections.contains(numbers, 2))\n'
            'display collections.index_of(numbers, 1)\n'
            'display core.to_text(collections.is_empty(numbers))\n'
            "collections.clear(numbers)\n"
            'display core.to_text(collections.is_empty(numbers))\n'
            'entity decimals: Decimal[] = [1.0, 0.0, -2.5]\n'
            'display core.to_text(collections.contains(decimals, -2.5))\n'
            'display collections.index_of(decimals, -0.0)\n'
            'entity flags: Boolean[] = [false, true]\n'
            'display core.to_text(collections.contains(flags, true))\n'
            'display collections.index_of(flags, false)\n'
            'entity words: Text[] = ["b", "a"]\n'
            'display core.to_text(collections.contains(words, "a"))\n'
            'display collections.index_of(words, "z")\n'
            'entity names: Text[] = ["c", "a", "b"]\n'
            "collections.sort_text(names)\n"
            'display collections.join(names, ",")\n'
            "collections.remove_at(names, 0)\n"
            'display collections.join(names, ",")\n'
            'collections.insert(names, 0, "z")\n'
            "collections.reverse(names)\n"
            'display collections.join(names, ",")\n'
            'display text.repeat("ab", 3)\n'
            'display text.replace("aaaa", "aa", "x")\n'
            'display text.lower("MutYx")\n'
            'display text.upper("MutYx")\n'
            'display core.to_text(math.float_bits(math.bits_float(4602678819172646912)))\n'
            'display filesystem.basename("a\\\\b.txt")\n'
            'display filesystem.join("a", "b")\n'
            'display filesystem.is_directory(".")\n'
            'filesystem.write_text("sample.txt", "one\\r\\ntwo\\r")\n'
            'display filesystem.read_text("sample.txt")\n'
            'filesystem.write_bytes("bytes.bin", [0, 127, 255])\n'
            'display filesystem.read_bytes("bytes.bin")\n'
            'display filesystem.exists("sample.txt")\n'
            'core.write_error("ERR")\n'
        )
        expected = (
            "[1, 1, 2, 3]\n"
            "true\n"
            "0\n"
            "false\n"
            "true\n"
            "true\n"
            "1\n"
            "true\n"
            "0\n"
            "true\n"
            "-1\n"
            "a,b,c\n"
            "b,c\n"
            "c,b,z\n"
            "ababab\n"
            "xx\n"
            "mutyx\n"
            "MUTYX\n"
            "4602678819172646912\n"
            "b.txt\n"
            "a\\b\n"
            "true\n"
            "one\ntwo\n\n"
            "[0, 127, 255]\n"
            "true\n"
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-stdlib-") as directory:
            source_path = os.path.join(directory, "stdlib.mtyx")
            executable = os.path.join(directory, "stdlib.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], cwd=directory, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertEqual(run.stdout, expected.encode("utf-8"))
            self.assertEqual(run.stderr, b"ERR")
            with open(os.path.join(directory, "bytes.bin"), "rb") as handle:
                self.assertEqual(handle.read(), b"\x00\x7f\xff")

    def test_system_exit_propagates_native_exit_code(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-exit-") as directory:
            source_path = os.path.join(directory, "exit.mtyx")
            executable = os.path.join(directory, "exit.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write('include system\nsystem.exit(7)\ndisplay "unreachable"\n')
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 7)
            self.assertEqual(run.stdout, b"")


    def test_seeded_random_and_math_match_managed_values(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        import random
        import struct

        seed = 123456789
        generator = random.Random(seed)
        expected = [
            str(generator.randint(-123, 456)),
            str(struct.unpack("<q", struct.pack("<d", generator.random()))[0]),
            "true" if generator.random() < 0.5 else "false",
            str(struct.unpack("<q", struct.pack("<d", 1024.0))[0]),
        ]
        source = (
            "include core\ninclude math\ninclude random\n"
            f"random.seed({seed})\n"
            "display random.int(-123, 456)\n"
            "display core.to_text(math.float_bits(random.decimal()))\n"
            "display random.bool()\n"
            "display core.to_text(math.float_bits(math.pow(2.0, 10.0)))\n"
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-random-") as directory:
            source_path = os.path.join(directory, "random.mtyx")
            executable = os.path.join(directory, "random.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertEqual(run.stdout.decode("ascii").splitlines(), expected)

    def test_struct_list_membership_uses_reference_identity(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = (
            "include collections\n"
            "include core\n"
            "structure Point { x: Number }\n"
            "entity first = Point(1)\n"
            "entity alias = first\n"
            "entity other = Point(1)\n"
            "entity points: Point[] = [first, other]\n"
            'display core.to_text(collections.contains(points, alias))\n'
            "display collections.index_of(points, alias)\n"
            'display core.to_text(collections.contains(points, Point(1)))\n'
            "display collections.index_of(points, other)\n"
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-struct-membership-") as directory:
            source_path = os.path.join(directory, "membership.mtyx")
            executable = os.path.join(directory, "membership.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            run = subprocess.run([executable], cwd=directory, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            managed = subprocess.run(
                [sys.executable, "mutyx.py", "run", source_path],
                cwd=ROOT,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(managed.returncode, 0, managed.stderr.decode("utf-8", "replace"))
            self.assertEqual(run.stdout.splitlines(), managed.stdout.splitlines())
            self.assertEqual(run.stdout, b"true\n0\nfalse\n1\n")

    def test_numeric_list_membership_matches_mixed_numeric_equality(self):
        if find_clang() is None:
            self.skipTest("clang and lld are not installed")
        source = (
            "include collections\n"
            "include core\n"
            "entity integers: Number[] = [1, 9007199254740993]\n"
            "entity decimals: Decimal[] = [1.0, 2.5, -0.0]\n"
            'display core.to_text(collections.contains(integers, 1.0))\n'
            'display core.to_text(collections.contains(integers, 9007199254740992.0))\n'
            'display core.to_text(collections.contains(integers, true))\n'
            "display collections.index_of(decimals, 1)\n"
            "display collections.index_of(decimals, 2)\n"
            "display collections.index_of(decimals, 0)\n"
        )
        with tempfile.TemporaryDirectory(prefix="mutyx-llvm-mixed-numbers-") as directory:
            source_path = os.path.join(directory, "mixed.mtyx")
            executable = os.path.join(directory, "mixed.exe")
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source)
            build = subprocess.run(
                [sys.executable, "mutyx.py", "llvm", "build", source_path, "-o", executable],
                cwd=ROOT,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(build.returncode, 0, build.stderr.decode("utf-8", "replace"))
            native = subprocess.run([executable], cwd=directory, capture_output=True, timeout=10)
            self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
            managed = subprocess.run(
                [sys.executable, "mutyx.py", "run", source_path],
                cwd=ROOT,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(managed.returncode, 0, managed.stderr.decode("utf-8", "replace"))
            self.assertEqual(native.stdout.splitlines(), managed.stdout.splitlines())
            self.assertEqual(native.stdout.splitlines(), [b"true", b"false", b"false", b"0", b"-1", b"2"])


if __name__ == "__main__":
    unittest.main()
