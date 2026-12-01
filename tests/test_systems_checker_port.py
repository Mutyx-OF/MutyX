"""Differential checks for the MutyX Systems semantic checker."""

from __future__ import annotations

import unittest
from pathlib import Path

from compiler.diagnostics import DiagnosticBag
from compiler.lexer import Lexer
from compiler.parser import Parser
from systems.compiler.checker import check_native
from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def compile_and_check(source: str, word_size: int = 4):
    diagnostics = DiagnosticBag(file="<native-check>", source=source)
    tokens = Lexer(source, file="<native-check>", diagnostics=diagnostics).tokenize()
    program = Parser(tokens, file="<native-check>", diagnostics=diagnostics).parse()
    analysis = check_native(program, diagnostics, word_size=word_size)
    errors = [
        f"{item.code}|{item.line}|{item.column}|{item.message}|{item.suggestion or ''}"
        for item in diagnostics.diagnostics
    ]
    task_rows = []
    for task in analysis.tasks:
        params = ",".join(f"{param.name}:{param.slot}" for param in task.params)
        task_rows.append(f"task|{task.name}|{task.return_type}|{task.max_slots}|{task.index}|{params}")
    return errors, task_rows, analysis.script.max_slots


def systems_check_source(source: str, word_size: int = 4) -> str:
    bootstrap = Path(__file__).resolve().parents[1] / "bootstrap"
    module = bootstrap / "systems_checker.mtyx"
    parser_module = bootstrap / "parser.mtyx"
    return (
        f"include {quote(str(module))}\n"
        f"include {quote(str(parser_module))}\n"
        "include core\n"
        f"entity source = {quote(source)}\n"
        "entity lexed = lexer_tokenize(source)\n"
        "entity parser = parser_new(lexed.tokens)\n"
        "entity root = p_program(parser)\n"
        'entity bag = bag_new("<native-check>", source)\n'
        f"entity checker = systems_check_new(parser.arena, bag, {word_size})\n"
        "entity analysis = systems_check_check(checker, root)\n"
        "loop each bag.diagnostics as diagnostic {\n"
        '    display diagnostic.code + "|" + core.to_text(diagnostic.line) + "|" + core.to_text(diagnostic.column) + "|" + diagnostic.message + "|" + diagnostic.suggestion\n'
        "}\n"
        "loop each analysis.tasks as checked_task {\n"
        '    entity row = "task|" + checked_task.name + "|" + checked_task.return_type + "|" + core.to_text(checked_task.max_slots) + "|" + core.to_text(checked_task.index) + "|"\n'
        "    entity index = 0\n"
        "    loop each checked_task.params as parameter_index {\n"
        "        when index > 0 { row += \",\" }\n"
        '        row += parser.arena.nodes[parameter_index].s1 + ":" + core.to_text(parser.arena.nodes[parameter_index].slot)\n'
        "        index += 1\n"
        "    }\n"
        "    display row\n"
        "}\n"
        'display "script|" + core.to_text(analysis.script.max_slots)\n'
    )


class SystemsCheckerPortTests(unittest.TestCase):
    def test_valid_tasks_scopes_calls_and_unsafe_builtins_match(self):
        source = (
            "task choose(a: Number, b: Number) -> Number {\n"
            "    entity total = a + b\n"
            "    when total > 0 {\n"
            "        entity local = total\n"
            "        return local\n"
            "    } else {\n"
            "        return 0\n"
            "    }\n"
            "}\n"
            "entity result = choose(2, 3)\n"
            "unsafe {\n"
            "    entity pointer: Pointer = memory.alloc(16)\n"
            "    memory.store(pointer, result)\n"
            "    memory.free(pointer)\n"
            "}\n"
            "display result\n"
        )
        expected_errors, expected_tasks, script_slots = compile_and_check(source)
        stdout, result, _ = run_source(systems_check_source(source), file="<systems-checker-port>")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(stdout.splitlines(), expected_errors + expected_tasks + [f"script|{script_slots}"])
        self.assertEqual(expected_errors, [])
        self.assertEqual(expected_tasks, ["task|choose|Number|4|0|a:0,b:1"])

    def test_type_scope_unsafe_and_return_diagnostics_match(self):
        source = (
            "task bad(a: Number) -> Boolean {\n"
            "    entity a = true\n"
            "    entity text_value = \"x\"\n"
            "    return 1\n"
            "}\n"
            "entity value = missing\n"
            "memory.alloc(4)\n"
            "break\n"
            "task missing_return() -> Number {\n"
            "    when true { return 1 }\n"
            "}\n"
        )
        expected_errors, expected_tasks, script_slots = compile_and_check(source)
        stdout, result, _ = run_source(systems_check_source(source), file="<systems-checker-errors>")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(stdout.splitlines(), expected_errors + expected_tasks + [f"script|{script_slots}"])
        self.assertEqual(len(expected_errors), 6)

    def test_x86_64_number_range_and_slots_match(self):
        source = (
            "task identity(value: Number) -> Number { return value }\n"
            "entity answer = identity(9223372036854775807)\n"
        )
        expected_errors, expected_tasks, script_slots = compile_and_check(source, word_size=8)
        stdout, result, _ = run_source(systems_check_source(source, word_size=8), file="<systems-checker-64>")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(stdout.splitlines(), expected_errors + expected_tasks + [f"script|{script_slots}"])


if __name__ == "__main__":
    unittest.main()
