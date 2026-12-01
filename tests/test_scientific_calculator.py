"""Tests for gui/scientific.mtyx and its evaluator gui/scimath.mtyx."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

from tests.support import ROOT

GUI = os.path.join(ROOT, "gui", "scientific.mtyx")
MATH = os.path.join(ROOT, "gui", "scimath.mtyx")

EVALUATOR_TABLE = [
    "2+3*4 = 14   [14]",
    "(2+3)*4 = 20   [20]",
    "2^10 = 1024   [1024]",
    "2^0.5 = 1.414214   [1.414214]",
    "-3^2 = -9   [-9]",
    "sin(30) = 0.5   [0.5]",
    "cos(60) = 0.5   [0.5]",
    "tan(45) = 1   [1]",
    "sin(pi/2) = 1   [1]",
    "asin(0.5) = 30   [30]",
    "acos(0) = 90   [90]",
    "atan(1) = 45   [45]",
    "ln(e) = 1   [1]",
    "log(1000) = 3   [3]",
    "sqrt(2)^2 = 2   [2]",
    "5! = 120   [120]",
    "50% = 0.5   [0.5]",
    "sqrt(-1) = ERR SQRT OF NEGATIVE   [SQRT OF NEGATIVE]",
    "1/0 = ERR DIVIDE BY ZERO   [DIVIDE BY ZERO]",
    "2+ = ERR UNEXPECTED END   [UNEXPECTED END]",
    "2 3 = ERR SYNTAX ERROR   [SYNTAX ERROR]",
    "2^-2 = 0.25   [0.25]",
]


def run_math() -> list[str]:
    completed = subprocess.run(
        [sys.executable, "mutyx.py", "run", MATH],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
    return completed.stdout.splitlines()


def run_gui(keys: str, frames: int = 30, mouse: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["MUTYX_WINDOW_KEYS"] = keys
    env["MUTYX_WINDOW_FRAMES"] = str(frames)
    if mouse is not None:
        env["MUTYX_WINDOW_MOUSE"] = mouse
    completed = subprocess.run(
        [sys.executable, "mutyx.py", "run", GUI],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
    state: dict[str, str] = {}
    for line in completed.stdout.splitlines():
        if "=" in line and line.split("=", 1)[0] in {
            "EXPR",
            "RESULT",
            "ERROR",
            "MODE",
            "FRAMES",
        }:
            key, value = line.split("=", 1)
            state[key] = value
    return state


class EvaluatorTests(unittest.TestCase):
    def test_conformance_table(self):
        self.assertEqual(run_math(), EVALUATOR_TABLE)


class CalculatorGuiTests(unittest.TestCase):
    def test_precedence(self):
        state = run_gui("2,+,3,*,4,enter")
        self.assertEqual(state["EXPR"], "14")
        self.assertEqual(state["RESULT"], "14")
        self.assertEqual(state["ERROR"], "")

    def test_parentheses(self):
        self.assertEqual(run_gui("(,2,+,3,),*,4,enter")["EXPR"], "20")

    def test_power(self):
        self.assertEqual(run_gui("2,^,1,0,enter")["EXPR"], "1024")

    def test_factorial(self):
        self.assertEqual(run_gui("5,!,enter")["EXPR"], "120")

    def test_percent(self):
        self.assertEqual(run_gui("5,0,%,enter")["EXPR"], "0.5")

    def test_result_chains_into_the_next_expression(self):
        self.assertEqual(run_gui("2,+,3,enter,*,4,enter")["EXPR"], "20")

    def test_divide_by_zero_is_reported_not_crashing(self):
        state = run_gui("1,/,0,enter")
        self.assertEqual(state["ERROR"], "DIVIDE BY ZERO")
        self.assertEqual(state["RESULT"], "")

    def test_delete_and_clear(self):
        self.assertEqual(run_gui("1,2,backspace,enter")["EXPR"], "1")
        self.assertEqual(run_gui("9,9,c,7,enter")["EXPR"], "7")

    def test_live_preview_matches_the_expression(self):
        # No "=": the preview line already shows the result.
        state = run_gui("6,*,7")
        self.assertEqual(state["RESULT"], "42")
        self.assertEqual(state["EXPR"], "6*7")

    def test_degree_mode_toggles_by_clicking(self):
        # DEG is the first button: x 24..84, y 176..222.
        self.assertEqual(run_gui("7", frames=3)["MODE"], "DEG")
        self.assertEqual(
            run_gui("click", frames=4, mouse="54,199")["MODE"], "RAD"
        )

    def test_inverse_then_sin_gives_asin(self):
        # INV is button 1, sin is button 5 on the second row.
        state = run_gui(
            "click,click,0,.,5,),enter",
            mouse="122,199;54,253",
        )
        self.assertEqual(state["EXPR"], "30")
        self.assertIn("INV", state["MODE"])


if __name__ == "__main__":
    unittest.main()
