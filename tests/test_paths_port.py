"""Differential test: `bootstrap/paths.mtyx` against Python's `posixpath`.

The CLI port works on '/'-separated paths (the includes port splits on '/'
too), so the reference is `posixpath`, not the host's `os.path`: on Windows a
backslash must stay an ordinary character.

`bootstrap/pathsdump.mtyx` reads a JSON array of paths and prints one row per
helper and case; this module computes the same rows with `posixpath`.
"""

from __future__ import annotations

import json
import os
import posixpath
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.support import ROOT

DRIVER = os.path.join(ROOT, "bootstrap", "pathsdump.mtyx")

#: Edge spellings, not just ordinary filenames: empty, root and
#: separator-only paths, trailing and doubled separators, dotfiles,
#: multi-dot names, parent and current segments, a drive-letter path (which
#: POSIX treats as a relative name), backslashes, spaces, unicode and a long
#: name.  Rows are pipe-separated, so no case may contain '|' or a newline.
CASES = [
    "",
    "/",
    "//",
    "///",
    "a",
    "a.mtyx",
    ".mtyx",
    "..",
    ".",
    "dir/a.mtyx",
    "dir/",
    "dir//",
    "dir//a",
    "/a/b.mtyx",
    "a/b/",
    "a//b//c",
    "a.b.mtyx",
    "a.b",
    "dir/.hidden",
    "dir/...x",
    "a/..",
    "../a.mtyx",
    "./a.mtyx",
    "C:/x/a.mtyx",
    "a\\b.mtyx",
    "with space/na me.mtyx",
    "ünicode/文件.mtyx",
    "x" * 200 + ".mtyx",
    ".a.b",
    "a/.",
    "a/./b.mtyx",
    "//a/b",
    "a//.b.mtyx",
]


def expected_rows(path: str) -> list[str]:
    stem, extension = posixpath.splitext(path)
    return [
        f"P|{path}",
        f"D|{posixpath.dirname(path)}",
        f"B|{posixpath.basename(path)}",
        f"E|{extension}",
        f"S|{stem}",
        f"X|{stem}.mtyxc",
        f"J0|{posixpath.join('', path)}",
        f"J1|{posixpath.join('dir', path)}",
        f"J2|{posixpath.join('dir/', path)}",
        f"J3|{posixpath.join('/', path)}",
        f"J4|{posixpath.join(path, '')}",
    ]


def run_port(cases_path: str) -> list[str]:
    environment = dict(os.environ)
    environment["MUTYX_PATH_CASES"] = cases_path
    result = subprocess.run(
        [sys.executable, "mutyx.py", "run", DRIVER],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise AssertionError(
            "the MutyX path driver failed to run:\n"
            + (result.stdout + result.stderr).decode("utf-8", "replace")[-4000:]
        )
    return (
        result.stdout.decode("utf-8")
        .replace("\r\n", "\n")
        .rstrip("\n")
        .split("\n")
    )


class PathHelperTests(unittest.TestCase):
    def test_the_corpus_is_row_safe_and_covers_the_edges(self):
        for path in CASES:
            self.assertNotIn("|", path)
            self.assertNotIn("\n", path)
        self.assertIn("", CASES)
        self.assertIn("/", CASES)
        self.assertIn("dir/", CASES)
        self.assertIn(".mtyx", CASES)
        self.assertIn("a\\b.mtyx", CASES)
        self.assertIn("ünicode/文件.mtyx", CASES)
        self.assertIn("../a.mtyx", CASES)

    def test_every_helper_matches_posixpath(self):
        directory = tempfile.mkdtemp(prefix="mutyx-paths-")
        self.addCleanup(shutil.rmtree, directory, True)
        cases_path = os.path.join(directory, "cases.json").replace("\\", "/")
        with open(cases_path, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(CASES, stream, ensure_ascii=False)

        expected: list[str] = []
        for path in CASES:
            expected.extend(expected_rows(path))

        actual = run_port(cases_path)
        if actual == expected:
            return

        problems: list[str] = []
        for index in range(max(len(expected), len(actual))):
            want = expected[index] if index < len(expected) else "<missing>"
            got = actual[index] if index < len(actual) else "<missing>"
            if want != got:
                problems.append(f"row {index + 1}:\n  python: {want!r}\n  mutyx : {got!r}")
            if len(problems) == 8:
                break
        self.fail(
            "the MutyX path helpers and posixpath disagree\n"
            + "\n".join(problems)
        )


if __name__ == "__main__":
    unittest.main()
