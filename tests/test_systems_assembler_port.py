"""Differential byte checks for the MutyX Systems x86 encoders."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from systems.backend.assembler import EAX, EBX, EBP, ESP, NativeAssembler
from tests.support import run_source


def quote(value: str) -> str:
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


class SystemsAssemblerPortTests(unittest.TestCase):
    def test_common_instruction_encodings_match_python(self):
        source_module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_assembler.mtyx"
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-assembler-") as directory:
            output_path = Path(directory) / "instructions.bin"
            operations = [
                "systems_asm_push_reg(code, 0, false)",
                "systems_asm_pop_reg(code, 7, true)",
                "systems_asm_mov_reg_imm(code, 0, 42, false)",
                "systems_asm_mov_reg_imm(code, 3, -7, true)",
                "systems_asm_mov_reg_imm(code, 2, 4886718345, true)",
                "systems_asm_mov_reg_reg(code, 0, 3, true)",
                "systems_asm_mov_reg_local(code, 1, -4, true)",
                "systems_asm_mov_local_reg(code, -8, 2, true)",
                "systems_asm_mov_reg_ptr(code, 0, 1, 0, false)",
                "systems_asm_mov_ptr_reg(code, 5, 0, 4, true)",
                "systems_asm_mov_ptr_disp_imm(code, 5, -16, 4660, true)",
                "systems_asm_mov_byte_ptr_imm(code, 5, 0, 127)",
                "systems_asm_mov_byte_ptr_reg(code, 5, -1, 0)",
                "systems_asm_mov_reg_byte_ptr(code, 0, 5, -5)",
                "systems_asm_movzx_eax_al(code)",
                "systems_asm_mov_ax_imm(code, 4660)",
                "systems_asm_mov_seg_ax(code, 3)",
                "systems_asm_store_abs(code, 0, 305419896)",
                "systems_asm_store_abs_imm(code, 305419896, 4660)",
                "systems_asm_mov_from_cr(code, 0, 0)",
                "systems_asm_mov_to_cr(code, 3, 0)",
                "systems_asm_rdmsr(code)",
                "systems_asm_wrmsr(code)",
                "systems_asm_neg_reg(code, 0, true)",
                "systems_asm_cdq(code)",
                "systems_asm_cqo(code)",
                "systems_asm_idiv_reg(code, 3, true)",
                "systems_asm_div_reg(code, 2, false)",
                "systems_asm_inc_reg(code, 0, true)",
                "systems_asm_dec_reg(code, 1, false)",
                'systems_asm_setcc_al(code, "ne")',
                "systems_asm_out_dx_al(code)",
                "systems_asm_in_al_dx(code)",
                "systems_asm_out_imm8_al(code, 233)",
                "systems_asm_add_reg_reg(code, 0, 1, true)",
                "systems_asm_sub_reg_reg(code, 0, 1, false)",
                "systems_asm_imul_reg_reg(code, 2, 3, true)",
                "systems_asm_and_reg_reg(code, 0, 1, false)",
                "systems_asm_or_reg_reg(code, 1, 2, true)",
                "systems_asm_xor_reg_reg(code, 2, 3, false)",
                "systems_asm_cmp_reg_reg(code, 0, 1, true)",
                "systems_asm_cmp_ptr_reg(code, 5, -8, 0, true)",
                "systems_asm_test_reg_reg(code, 0, 1, false)",
                "systems_asm_add_reg_imm(code, 0, 127, true)",
                "systems_asm_or_reg_imm(code, 1, 255, false)",
                "systems_asm_and_reg_imm(code, 2, -1, true)",
                "systems_asm_sub_reg_imm(code, 3, 305419896, false)",
                "systems_asm_cmp_reg_imm(code, 4, -2147483648, true)",
                "systems_asm_ret(code)",
                "systems_asm_cli(code)",
                "systems_asm_hlt(code)",
            ]
            program_source = (
                f"include {quote(str(source_module))}\n"
                "include filesystem\n"
                "entity code: Number[] = []\n"
                + "\n".join(operation for operation in operations) + "\n"
                + f"filesystem.write_bytes({quote(str(output_path))}, code)\n"
            )
            _, result, _ = run_source(program_source, file="<systems-assembler-port>")
            self.assertTrue(result.ok, result.error)

            assembler = NativeAssembler()
            assembler.push_reg(EAX)
            assembler.pop_reg(7, wide=True)
            assembler.mov_reg_imm(EAX, 42)
            assembler.mov_reg_imm(EBX, -7, wide=True)
            assembler.mov_reg_imm(2, 4886718345, wide=True)
            assembler.mov_reg_reg(EAX, EBX, wide=True)
            assembler.mov_reg_local(1, -4, wide=True)
            assembler.mov_local_reg(-8, 2, wide=True)
            assembler.mov_reg_ptr(EAX, 1)
            assembler.mov_ptr_reg(EBP, ESP, wide=True)
            assembler.mov_ptr_disp_imm(EBP, -16, 4660, wide=True)
            assembler.mov_byte_ptr_imm(EBP, 0, 127)
            assembler.mov_byte_ptr_reg(EBP, -1, 0)
            assembler.mov_reg_byte_ptr(EAX, EBP, -5)
            assembler.movzx_eax_al()
            assembler.mov_ax_imm(4660)
            assembler.mov_seg_ax(3)
            assembler.store_abs(EAX, 305419896)
            assembler.store_abs_imm(305419896, 4660)
            assembler.mov_from_cr(EAX, 0)
            assembler.mov_to_cr(3, EAX)
            assembler.rdmsr()
            assembler.wrmsr()
            assembler.neg_reg(EAX, wide=True)
            assembler.cdq()
            assembler.cqo()
            assembler.idiv_reg(3, wide=True)
            assembler.div_reg(2)
            assembler.inc_reg(EAX, wide=True)
            assembler.dec_reg(1)
            assembler.setcc_al("ne")
            assembler.out_dx_al()
            assembler.in_al_dx()
            assembler.out_imm8_al(233)
            assembler.add_reg_reg(EAX, 1, wide=True)
            assembler.sub_reg_reg(EAX, 1)
            assembler.imul_reg_reg(2, 3, wide=True)
            assembler.and_reg_reg(EAX, 1)
            assembler.or_reg_reg(1, 2, wide=True)
            assembler.xor_reg_reg(2, 3)
            assembler.cmp_reg_reg(EAX, 1, wide=True)
            assembler.cmp_ptr_reg(EBP, -8, EAX, wide=True)
            assembler.test_reg_reg(EAX, 1)
            assembler.add_reg_imm(EAX, 127, wide=True)
            assembler.or_reg_imm(1, 255)
            assembler.and_reg_imm(2, -1, wide=True)
            assembler.sub_reg_imm(3, 0x12345678)
            assembler.cmp_reg_imm(4, -2147483648, wide=True)
            assembler.ret()
            assembler.cli()
            assembler.hlt()
            self.assertEqual(output_path.read_bytes(), assembler.code)

    def test_labels_and_fixups_match_python_assembler(self):
        source_module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_assembler.mtyx"
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-fixups-") as directory:
            code_path = Path(directory) / "code.bin"
            data_path = Path(directory) / "data.bin"
            object_code_path = Path(directory) / "object-code.bin"
            object_data_path = Path(directory) / "object-data.bin"
            source = (
                f"include {quote(str(source_module))}\n"
                "include filesystem\ninclude core\ninclude collections\n"
                "entity state = systems_asm_new()\n"
                'systems_asm_label(state, "start")\n'
                'systems_asm_jmp_label(state, "after", 0)\n'
                'systems_asm_call_label(state, "target", 0)\n'
                'systems_asm_jcc_label(state, "ne", "start", 0)\n'
                'systems_asm_label(state, "after")\n'
                "systems_asm_ret(state.code)\n"
                "systems_asm_data_bytes(state, [1, 2, 3])\n"
                "systems_asm_align_data(state, 8)\n"
                'systems_asm_data_label(state, "target")\n'
                "systems_asm_data_dword(state, 305419896)\n"
                "entity linked = systems_asm_resolve(state, 1048576)\n"
                f"filesystem.write_bytes({quote(str(code_path))}, linked.code)\n"
                f"filesystem.write_bytes({quote(str(data_path))}, linked.data)\n"
                'display core.to_text(linked.ok) + "|" + linked.message\n'
                "entity missing_state = systems_asm_new()\n"
                'systems_asm_jmp_label(missing_state, "missing", 0)\n'
                "entity missing = systems_asm_resolve(missing_state, 1048576)\n"
                'display core.to_text(missing.ok) + "|" + missing.message\n'
                "entity object_state = systems_asm_new()\n"
                'systems_asm_label(object_state, "local")\n'
                'systems_asm_jmp_label(object_state, "local", 0)\n'
                'systems_asm_mov_reg_abs(object_state, 0, "local", 2)\n'
                'systems_asm_call_label(object_state, "external", 0)\n'
                'systems_asm_data_label(object_state, "payload")\n'
                'systems_asm_data_dword_label(object_state, "payload", -1)\n'
                "entity object_file = systems_asm_assemble_object(object_state)\n"
                f"filesystem.write_bytes({quote(str(object_code_path))}, object_file.code)\n"
                f"filesystem.write_bytes({quote(str(object_data_path))}, object_file.data)\n"
                'display core.to_text(object_file.ok) + "|" + core.to_text(collections.length(object_file.relocations)) + "|" + object_file.relocations[0].section + "|" + core.to_text(object_file.relocations[0].offset) + "|" + object_file.relocations[0].symbol + "|" + core.to_text(object_file.relocations[0].addend) + "|" + object_file.relocations[0].kind + "|" + object_file.relocations[1].section + "|" + core.to_text(object_file.relocations[1].offset) + "|" + object_file.relocations[1].symbol + "|" + core.to_text(object_file.relocations[1].addend) + "|" + object_file.relocations[1].kind + "|" + object_file.relocations[2].section + "|" + core.to_text(object_file.relocations[2].offset) + "|" + object_file.relocations[2].symbol + "|" + core.to_text(object_file.relocations[2].addend) + "|" + object_file.relocations[2].kind\n'
            )
            stdout, result, _ = run_source(source, file="<systems-fixup-port>")
            self.assertTrue(result.ok, result.error)

            assembler = NativeAssembler()
            assembler.label("start")
            assembler.jmp_label("after")
            assembler.call_label("target")
            assembler.jcc_label("ne", "start")
            assembler.label("after")
            assembler.ret()
            assembler.data_bytes(bytes((1, 2, 3)))
            assembler.align_data(8)
            assembler.data_label("target")
            assembler.data_dword(305419896)
            expected_code, expected_data = assembler.assemble(1048576)
            self.assertEqual(code_path.read_bytes(), expected_code)
            self.assertEqual(data_path.read_bytes(), expected_data)
            object_assembler = NativeAssembler()
            object_assembler.label("local")
            object_assembler.jmp_label("local")
            object_assembler.mov_reg_abs(0, "local", 2)
            object_assembler.call_label("external")
            object_assembler.data_label("payload")
            object_assembler.data_dword_label("payload", -1)
            expected_object_code, expected_object_data, expected_relocations = object_assembler.assemble_object()
            self.assertEqual(object_code_path.read_bytes(), expected_object_code)
            self.assertEqual(object_data_path.read_bytes(), expected_object_data)
            self.assertEqual(len(expected_relocations), 3)
            expected_relocation_fields = "|".join(
                part
                for relocation in expected_relocations
                for part in (
                    relocation.section,
                    str(relocation.offset),
                    relocation.symbol,
                    str(relocation.addend),
                    relocation.kind,
                )
            )
            actual_relocation_fields = stdout.splitlines()[2].split("|", 2)[2]
            self.assertEqual(actual_relocation_fields, expected_relocation_fields)
            self.assertEqual(stdout.splitlines()[:2], ["true|", "false|unresolved label 'missing'"])

    def test_absolute_global_and_descriptor_fixups_match_python(self):
        source_module = Path(__file__).resolve().parents[1] / "bootstrap" / "systems_assembler.mtyx"
        with tempfile.TemporaryDirectory(prefix="mutyx-systems-absolute-fixups-") as directory:
            code_path = Path(directory) / "code.bin"
            data_path = Path(directory) / "data.bin"
            source = (
                f"include {quote(str(source_module))}\n"
                "include filesystem\ninclude core\n"
                "entity state = systems_asm_new()\n"
                'systems_asm_label(state, "entry")\n'
                'systems_asm_load_global(state, 0, "payload", 0, false)\n'
                'systems_asm_store_global(state, 3, "payload", 0, true)\n'
                'systems_asm_lgdt_label(state, "payload", 0)\n'
                'systems_asm_far_jmp(state, 8, "entry", 0)\n'
                'systems_asm_data_label(state, "payload")\n'
                'systems_asm_data_bytes(state, [0, 0, 0, 0, 0, 0, 0, 0])\n'
                "entity linked = systems_asm_resolve(state, 1048576)\n"
                f"filesystem.write_bytes({quote(str(code_path))}, linked.code)\n"
                f"filesystem.write_bytes({quote(str(data_path))}, linked.data)\n"
                'display core.to_text(linked.ok) + "|" + linked.message\n'
            )
            stdout, result, _ = run_source(source, file="<systems-absolute-fixups>")
            self.assertTrue(result.ok, result.error)

            assembler = NativeAssembler()
            assembler.label("entry")
            assembler.load_global(EAX, "payload")
            assembler.store_global(EBX, "payload", wide=True)
            assembler.lgdt_label("payload")
            assembler.far_jmp(8, "entry")
            assembler.data_label("payload")
            assembler.data_bytes(bytes(8))
            expected_code, expected_data = assembler.assemble(1048576)
            self.assertEqual(stdout, "true|\n")
            self.assertEqual(code_path.read_bytes(), expected_code)
            self.assertEqual(data_path.read_bytes(), expected_data)


if __name__ == "__main__":
    unittest.main()
