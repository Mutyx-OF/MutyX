from __future__ import annotations

import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUTYX = os.path.join(ROOT, "mutyx.py")


class LlvmDiscoveryPortTests(unittest.TestCase):
    def run_discovery(self, directory: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        source_path = os.path.join(directory, "discover.mtyx")
        with open(source_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(
                'include "../bootstrap/llvm_discovery.mtyx"\n'
                'display llvm_discover_installed()\n'
            )
        return subprocess.run(
            ["python", MUTYX, "run", source_path],
            text=True,
            capture_output=True,
            cwd=ROOT,
            env=env,
            timeout=30,
        )

    def test_override_candidate_wins_and_returns_exact_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mutyx-clang-discovery-", dir=ROOT) as directory:
            candidate = os.path.join(directory, "clang custom.exe")
            with open(candidate, "wb") as handle:
                handle.write(b"tool")
            env = os.environ.copy()
            env["MUTYX_CLANG"] = candidate
            result = self.run_discovery(directory, env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), candidate)

    def test_path_candidate_is_found(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mutyx-clang-path-", dir=ROOT) as directory:
            candidate = os.path.join(directory, "clang.exe" if os.name == "nt" else "clang")
            with open(candidate, "wb") as handle:
                handle.write(b"tool")
            env = os.environ.copy()
            env.pop("MUTYX_CLANG", None)
            env["PATH"] = directory
            result = self.run_discovery(directory, env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), candidate)


if __name__ == "__main__":
    unittest.main()
