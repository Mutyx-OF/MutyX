"""The file operations needed by the native linker driver."""

from __future__ import annotations

import os
import tempfile
import unittest

from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


class FilesystemToolchainPortTests(unittest.TestCase):
    def test_file_size_and_remove_file(self):
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(b"runtime-payload")
            path = handle.name
        try:
            source = (
                "include filesystem\n"
                "include core\n"
                f"display core.to_text(filesystem.file_size({quote(path)}))\n"
                f"filesystem.remove_file({quote(path)})\n"
                f"display core.to_text(filesystem.exists({quote(path)}))\n"
            )
            output, result, _ = run_source(source, file="<filesystem-toolchain>")
            self.assertTrue(result.ok, result.error)
            self.assertEqual(output.splitlines(), ["15", "false"])
        finally:
            if os.path.exists(path):
                os.remove(path)


if __name__ == "__main__":
    unittest.main()
