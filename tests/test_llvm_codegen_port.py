"""Parity checks for the initial MutyX LLVM lowerer primitives."""

from __future__ import annotations

import unittest

from compiler.llvm.backend import LLVMLowerer
from compiler.llvm.builder import Module
from compiler.typesystem import BOOLEAN, DECIMAL, NUMBER, TEXT
from tests.support import run_source


CODEGEN_PROGRAM = r'''include "bootstrap/llvm_codegen.mtyx"
include core

entity module = llvm_module_new("slots.mtyx", "x86_64-unknown-linux-gnu")
entity codegen = llvm_codegen_new(module)
llvm_codegen_begin(codegen, "slots", type_decimal(), ["i64 %number", "ptr %text"], 3)
llvm_codegen_store_slot(codegen, 0, "%number", type_number())
llvm_codegen_store_slot(codegen, 2, "%text", type_text())
entity number = llvm_codegen_load_slot(codegen, 0, type_number())
entity decimal = llvm_codegen_coerce(codegen, number.value, number.ty, type_decimal())
llvm_codegen_store_slot(codegen, 1, decimal, type_decimal())
entity text_value = llvm_codegen_load_slot(codegen, 2, type_text())
entity decimal_value = llvm_codegen_load_slot(codegen, 1, type_decimal())
entity function = module.functions[codegen.current_function[0]]
llvm_function_terminate(function, "ret double " + decimal_value.value)
core.write(llvm_codegen_render(codegen))
'''


def expected_function() -> str:
    module = Module("slots.mtyx", "x86_64-unknown-linux-gnu")
    lowerer = LLVMLowerer(None, module)
    lowerer._begin(
        "slots", "double", [("i64", "%number"), ("ptr", "%text")], 3
    )
    lowerer._store_slot(0, "%number", NUMBER)
    lowerer._store_slot(2, "%text", TEXT)
    number, ty = lowerer._load_slot(0, NUMBER)
    decimal = lowerer._coerce(number, ty, DECIMAL)
    lowerer._store_slot(1, decimal, DECIMAL)
    lowerer._load_slot(2, TEXT)
    decimal_value, _ = lowerer._load_slot(1, DECIMAL)
    lowerer.fn.terminate(f"ret double {decimal_value}")
    return lowerer.fn.render()


class LlvmCodegenPortTests(unittest.TestCase):
    def test_types_slots_boxing_and_widening_match_python(self):
        actual, _, _ = run_source(CODEGEN_PROGRAM, file="<llvm-codegen-port>")
        self.assertEqual(actual, expected_function())

    def test_checked_integer_operation_matches_python(self):
        source = r'''include "bootstrap/llvm_codegen.mtyx"
include core

entity module = llvm_module_new("checked.mtyx", "x86_64-unknown-linux-gnu")
entity codegen = llvm_codegen_new(module)
llvm_codegen_begin(codegen, "checked", type_number(), ["i64 %left", "i64 %right"], 1)
entity result = llvm_codegen_checked_int(codegen, "sadd", "%left", "%right")
llvm_codegen_terminate(codegen, "ret i64 " + result)
core.write(llvm_codegen_render(codegen))
'''
        actual, _, _ = run_source(source, file="<llvm-codegen-checked>")

        module = Module("checked.mtyx", "x86_64-unknown-linux-gnu")
        lowerer = LLVMLowerer(None, module)
        lowerer._begin("checked", "i64", [("i64", "%left"), ("i64", "%right")], 1)
        result = lowerer._checked_int("sadd", "%left", "%right")
        lowerer.fn.terminate(f"ret i64 {result}")
        self.assertEqual(actual, lowerer.fn.render())

    def test_binary_lowering_matches_python_for_each_supported_family(self):
        types = {
            "Number": (NUMBER, "i64"),
            "Decimal": (DECIMAL, "double"),
            "Text": (TEXT, "ptr"),
            "Boolean": (BOOLEAN, "i1"),
        }
        cases = [
            ("+", "Number", "Number", NUMBER),
            ("+", "Number", "Decimal", DECIMAL),
            ("/", "Decimal", "Decimal", DECIMAL),
            ("%", "Number", "Number", NUMBER),
            ("%", "Decimal", "Decimal", DECIMAL),
            ("+", "Text", "Text", TEXT),
            ("<", "Text", "Text", BOOLEAN),
            ("==", "Boolean", "Boolean", BOOLEAN),
            (">=", "Number", "Decimal", BOOLEAN),
            ("<<", "Number", "Number", NUMBER),
        ]
        for index, (op, left_name, right_name, result_type) in enumerate(cases):
            with self.subTest(op=op, left=left_name, right=right_name):
                left_type, left_ir = types[left_name]
                right_type, right_ir = types[right_name]
                result_ir = next(ir for ty, ir in types.values() if ty is result_type)
                params = [f"{left_ir} %left", f"{right_ir} %right"]
                source = (
                    'include "bootstrap/llvm_codegen.mtyx"\n'
                    "include core\n"
                    'entity module = llvm_module_new("binary.mtyx", "x86_64-unknown-linux-gnu")\n'
                    "entity codegen = llvm_codegen_new(module)\n"
                    f'llvm_codegen_begin(codegen, "binary{index}", type_{result_type.kind}(), ["{params[0]}", "{params[1]}"], 1)\n'
                    f'entity result = llvm_codegen_binary(codegen, "{op}", "%left", type_{left_type.kind}(), "%right", type_{right_type.kind}(), type_{result_type.kind}())\n'
                    f'llvm_codegen_terminate(codegen, "ret {result_ir} " + result.value)\n'
                    "core.write(llvm_codegen_render(codegen))\n"
                )
                actual, _, _ = run_source(
                    source, file=f"<llvm-codegen-binary-{index}>"
                )

                module = Module("binary.mtyx", "x86_64-unknown-linux-gnu")
                lowerer = LLVMLowerer(None, module)
                lowerer._begin(
                    f"binary{index}", result_ir,
                    [(left_ir, "%left"), (right_ir, "%right")], 1
                )
                result, _ = lowerer._binary(
                    op, "%left", left_type, "%right", right_type, result_type, None
                )
                lowerer.fn.terminate(f"ret {result_ir} {result}")
                self.assertEqual(actual, lowerer.fn.render())

    def test_floored_integer_remainder_matches_python(self):
        source = r'''include "bootstrap/llvm_codegen.mtyx"
include core

entity module = llvm_module_new("remainder.mtyx", "x86_64-unknown-linux-gnu")
entity codegen = llvm_codegen_new(module)
llvm_codegen_begin(codegen, "remainder", type_number(), ["i64 %left", "i64 %right"], 1)
entity result = llvm_codegen_integer_mod(codegen, "%left", "%right")
llvm_codegen_terminate(codegen, "ret i64 " + result)
core.write(llvm_codegen_render(codegen))
'''
        actual, _, _ = run_source(source, file="<llvm-codegen-remainder>")

        module = Module("remainder.mtyx", "x86_64-unknown-linux-gnu")
        lowerer = LLVMLowerer(None, module)
        lowerer._begin("remainder", "i64", [("i64", "%left"), ("i64", "%right")], 1)
        result = lowerer._integer_mod("%left", "%right")
        lowerer.fn.terminate(f"ret i64 {result}")
        self.assertEqual(actual, lowerer.fn.render())

    def test_shift_and_sqrt_guards_match_python_across_functions(self):
        source = r'''include "bootstrap/llvm_codegen.mtyx"
include core

entity module = llvm_module_new("guards.mtyx", "x86_64-unknown-linux-gnu")
entity codegen = llvm_codegen_new(module)
llvm_codegen_begin(codegen, "shift", type_number(), ["i64 %left", "i64 %count"], 1)
entity shifted = llvm_codegen_bitwise_op(codegen, "<<", "%left", "%count")
llvm_codegen_terminate(codegen, "ret i64 " + shifted)
entity shift_ir = llvm_function_render(module.functions[codegen.current_function[0]])
llvm_codegen_begin(codegen, "sqrt_guard", type_void(), ["double %value"], 1)
llvm_codegen_guard_negative_decimal(codegen, "%value")
llvm_codegen_terminate(codegen, "ret void")
entity sqrt_ir = llvm_function_render(module.functions[codegen.current_function[0]])
core.write(shift_ir + "\n" + sqrt_ir)
'''
        actual, _, _ = run_source(source, file="<llvm-codegen-guards>")

        module = Module("guards.mtyx", "x86_64-unknown-linux-gnu")
        lowerer = LLVMLowerer(None, module)
        lowerer._begin("shift", "i64", [("i64", "%left"), ("i64", "%count")], 1)
        shifted = lowerer._bitwise_op("<<", "%left", "%count")
        lowerer.fn.terminate(f"ret i64 {shifted}")
        shift_ir = lowerer.fn.render()
        lowerer._begin("sqrt_guard", "void", [("double", "%value")], 1)
        lowerer._guard_negative_decimal("%value")
        lowerer.fn.terminate("ret void")
        sqrt_ir = lowerer.fn.render()
        self.assertEqual(actual, shift_ir + "\n" + sqrt_ir)


if __name__ == "__main__":
    unittest.main()
