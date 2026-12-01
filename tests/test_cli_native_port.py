"""Differential coverage for the MutyX Systems native CLI commands."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import ROOT
from systems.runtime.bootstrap import build_demo_image
from systems.runtime.longmode import build_longmode_image
from systems.compiler.driver import compile_native_source


class NativeCliPortTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="mutyx-native-cli-")
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.source = os.path.join(self.directory, "hello.mtyx")
        with open(self.source, "w", encoding="utf-8", newline="\n") as stream:
            stream.write("display 42\n")

    def run_cli(self, arguments: list[str], **extra_environment):
        environment = dict(os.environ)
        for name in ("MUTYX_FORCE_COLOR", "MUTYX_NO_COLOR", "NO_COLOR"):
            environment.pop(name, None)
        environment.update(extra_environment)
        return subprocess.run(
            [sys.executable, os.path.join(ROOT, "mutyx.py"), *arguments],
            cwd=self.directory,
            env=environment,
            capture_output=True,
            timeout=600,
        )

    def run_port(self, arguments: list[str], **extra_environment):
        return self.run_cli(
            ["run", os.path.join(ROOT, "bootstrap", "cli.mtyx"), "native", *arguments],
            **extra_environment,
        )

    def test_build_and_build64_images_match_python(self):
        for action, target, output in (
            ("build", "i386", "hello.elf"),
            ("build64", "x86_64", "hello-x86_64.elf"),
        ):
            with self.subTest(action=action):
                result = self.run_port([action, self.source])
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                expected = compile_native_source(
                    "display 42\n", file="hello.mtyx", target=target
                )
                self.assertTrue(expected.ok)
                with open(os.path.join(self.directory, output), "rb") as stream:
                    self.assertEqual(stream.read(), expected.program.image())

    def test_demo_images_and_summaries_match_python(self):
        for action, expected_builder in (
            ("demo", build_demo_image),
            ("demo64", build_longmode_image),
        ):
            with self.subTest(action=action):
                result = self.run_port([action])
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                expected = self.run_cli(["native", action])
                self.assertEqual(result.stdout, expected.stdout)
                self.assertEqual(result.stderr, expected.stderr)
                output = "mutyx-longmode.elf" if action == "demo64" else "mutyx-native.elf"
                with open(os.path.join(self.directory, output), "rb") as stream:
                    self.assertEqual(stream.read(), expected_builder())

    def test_info_output_matches_python(self):
        image = build_demo_image()
        with open(os.path.join(self.directory, "image.elf"), "wb") as stream:
            stream.write(image)
        expected = self.run_cli(["native", "info", "image.elf"])
        actual = self.run_port(["info", "image.elf"])
        self.assertEqual(actual.returncode, expected.returncode)
        self.assertEqual(actual.stdout, expected.stdout)
        self.assertEqual(actual.stderr, expected.stderr)

    def test_disasm_listing_matches_python_for_both_targets(self):
        source = (
            "task sum(a: Number, b: Number) -> Number {\n"
            "    entity result = a + b\n"
            "    when result > 0 { return result } else { return -result }\n"
            "}\n"
            "entity value = sum(3, 4)\n"
            'display "native"\n'
            "display value\n"
            "loop 2 { value += 1; when value == 8 { continue } }\n"
            "unsafe {\n"
            "    entity pointer: Pointer = memory.alloc(16)\n"
            "    memory.store(pointer, value)\n"
            "    memory.store_byte(pointer, 65)\n"
            "    entity byte = memory.load_byte(pointer)\n"
            "    io.outb(233, byte)\n"
            "    entity port = io.inb(233)\n"
            "    entity loaded = memory.volatile_load(pointer)\n"
            "    memory.volatile_store(pointer, loaded)\n"
            "    memory.free(pointer)\n"
            "}\n"
        )
        with open(self.source, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(source)
        for target in ("i386", "x86_64"):
            with self.subTest(target=target):
                arguments = ["disasm", self.source]
                python_arguments = ["native", "disasm", self.source]
                if target == "x86_64":
                    arguments.extend(["--target", target])
                    python_arguments.extend(["--target", target])
                expected = self.run_cli(python_arguments)
                actual = self.run_port(arguments)
                self.assertEqual(actual.returncode, expected.returncode)
                self.assertEqual(actual.stdout, expected.stdout)
                self.assertEqual(actual.stderr, expected.stderr)
        expected_file = self.run_cli(
            ["native", "disasm", self.source, "--target", "x86_64", "-o", "listing.lst"]
        )
        with open(os.path.join(self.directory, "listing.lst"), "rb") as stream:
            python_listing = stream.read()
        actual_file = self.run_port(
            ["disasm", self.source, "--target", "x86_64", "-o", "listing.lst"]
        )
        self.assertEqual(actual_file.returncode, expected_file.returncode)
        self.assertEqual(actual_file.stdout, expected_file.stdout)
        self.assertEqual(actual_file.stderr, expected_file.stderr)
        with open(os.path.join(self.directory, "listing.lst"), "rb") as stream:
            port_listing = stream.read()
        self.assertEqual(port_listing, python_listing)

    def test_run_commands_report_missing_qemu_like_python(self):
        missing = os.path.join(self.directory, "missing-qemu.exe")
        for action in ("run", "run64"):
            with self.subTest(action=action):
                expected = self.run_cli(
                    ["native", action], MUTYX_QEMU=missing
                )
                actual = self.run_port([action], MUTYX_QEMU=missing)
                self.assertEqual(actual.returncode, expected.returncode)
                self.assertEqual(actual.stdout, expected.stdout)
                self.assertEqual(actual.stderr, expected.stderr)


if __name__ == "__main__":
    unittest.main()
