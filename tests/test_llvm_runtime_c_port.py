"""The MutyX LLVM runtime payload matches the Python source exactly."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest

from compiler.llvm import host_target_name, target_for
from compiler.llvm.runtime_c import RUNTIME_SOURCE
from compiler.llvm.toolchain import _toolchain_environment, build_command, find_clang
from tests.support import run_source


class LlvmRuntimeCPortTests(unittest.TestCase):
    def test_runtime_source_matches_python_payload_byte_for_byte(self):
        source = (
            'include "bootstrap/llvm_runtime_c.mtyx"\n'
            "include core\n"
            "core.write(llvm_runtime_c())\n"
        )
        actual, result, _ = run_source(source, file="<llvm-runtime-c-port>")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(actual.encode("utf-8"), RUNTIME_SOURCE.encode("utf-8"))

    def test_native_thread_workers_allocate_without_overlapping(self):
        target = target_for(host_target_name())
        clang = find_clang()
        self.assertIsNotNone(target)
        self.assertIsNotNone(clang)
        harness = r"""
#define TEST_THREADS 4
#define TEST_BLOCKS 512
typedef struct { i64 id; } test_argument;
static test_argument test_arguments[TEST_THREADS];
static char *test_blocks[TEST_THREADS][TEST_BLOCKS];

static void test_worker(void *record) {
    test_argument *argument = (test_argument *)mutyx_thread_data(record);
    for (i64 index = 0; index < TEST_BLOCKS; index++) {
        char *block = (char *)mutyx_alloc(32);
        block[0] = (char)(argument->id + 1);
        *((i64 *)(block + 8)) = index;
        test_blocks[argument->id][index] = block;
    }
    mutyx_thread_set_result(record, argument->id + 40, 0, "Number");
}

void mutyx_main(void) {
    i64 handles[TEST_THREADS];
    for (i64 index = 0; index < TEST_THREADS; index++) {
        test_arguments[index].id = index;
        handles[index] = mutyx_thread_spawn(test_worker, &test_arguments[index], "test_worker");
        if (handles[index] <= 0) os_exit(81);
    }
    for (i64 index = 0; index < TEST_THREADS; index++) {
        mutyx_thread_wait(handles[index]);
        if (!mutyx_thread_done(handles[index])) os_exit(82);
        if (mutyx_thread_join_result(handles[index], 0) != index + 40) os_exit(83);
    }
    for (i64 owner = 0; owner < TEST_THREADS; owner++) {
        for (i64 index = 0; index < TEST_BLOCKS; index++) {
            char *block = test_blocks[owner][index];
            if (block == MUTYX_NULL || (u8)block[0] != (u8)(owner + 1) ||
                *((i64 *)(block + 8)) != index) os_exit(84);
        }
    }
    os_write(1, "THREAD ARENA OK\n", 16);
    os_exit(0);
}
"""
        with tempfile.TemporaryDirectory(prefix="mutyx-thread-arena-") as directory:
            runtime_path = os.path.join(directory, "runtime.c")
            ir_path = os.path.join(directory, "empty.ll")
            output_path = os.path.join(directory, "thread-arena" + target.suffix)
            with open(runtime_path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(RUNTIME_SOURCE + harness)
            with open(ir_path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("; runtime harness\n")
            command = build_command(clang, target, runtime_path, ir_path, output_path)
            built = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                env=_toolchain_environment(clang),
            )
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            native = subprocess.run([output_path], capture_output=True, timeout=20)
            self.assertEqual(native.returncode, 0, native.stderr.decode("utf-8", "replace"))
            self.assertEqual(native.stdout, b"THREAD ARENA OK\n")


if __name__ == "__main__":
    unittest.main()
