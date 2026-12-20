"""Check the binary interface separately from the instruction simulator."""

import unittest

from bridge.assembler import DEPTH, assemble


class AssemblerTests(unittest.TestCase):
    def test_instruction_words(self):
        program = """
            start: WAIT 7 1 [0xff] # high level, longest delay
                   BR 2 0 done
                   COUNT 16
            again:
                   IN 3 LSB [85]
                   LOOP again
                   PUSH [2]
                   PULL
                   OUT MSB 0b110 [4]
            done:  SET 0x2
                   JMP start
        """
        self.assertEqual(assemble(program), (
            0x1FFF, 0x2408, 0x3F00, 0x4755, 0x5003,
            0x6002, 0x7000, 0x8604, 0x9200, 0xA000,
        ))

    def test_order_and_zero_fields(self):
        program = "WAIT 0 0 [0]\nCOUNT 1\nIN 7 MSB\nOUT LSB 7\nSET 0"
        self.assertEqual(assemble(program), (0x1000, 0x3000, 0x4E00, 0x8F00, 0x9000))

    def test_nonblocking_push(self):
        self.assertEqual(assemble("PUSH\nPUSHNB\npushnb [255]"),
                         (0x6000, 0x6100, 0x61FF))

    def test_drive_timeout_ldi_waitrx(self):
        program = """
            DRIVE 0b1001 0b0101 [15]
            DRIVE 15 0
            TIMEOUT 4095
            TIMEOUT 0
            LDI 0xff
            LDI 0
            WAITRX [255]
            WAITRX
        """
        self.assertEqual(assemble(program), (
            0xB95F, 0xBF00, 0xCFFF, 0xC000, 0xD0FF, 0xD000, 0xE0FF, 0xE000,
        ))

    def test_program_depth(self):
        program = "JMP last\n" + "PUSH\n" * 30 + "last: PULL\n"
        words = assemble(program)
        self.assertEqual(len(words), DEPTH)
        self.assertEqual(words[0], 0xA01F)
        with self.assertRaisesRegex(ValueError, "line 33"):
            assemble(program + "PUSH")

    def test_call_and_return_aliases(self):
        self.assertEqual(assemble("CALL send\nJMP next\nsend: RET\nnext: PULL"),
                         (0xA102, 0xA003, 0xA200, 0x7000))

    def test_invalid_operands(self):
        for instruction in (
            "WAIT 8 0", "BR 0 2 top", "IN 0 FIRST", "IN -1 MSB",
            "COUNT 0", "COUNT 17", "OUT MSB 8", "OUT 0 1", "SET 0b12",
            "PUSH [256]", "PUSHNB [256]", "PUSHNB 1", "PULL [-1]", "SET 1 [1", "WAIT 0", "OUT",
            "PUSH 0", "LOOP top [1]", "JMP top [0]", "BR 0 1 top [2]",
            "JMP missing", "JMP 0", "top: PULL", "1bad: PUSH", "XYZ",
            "DRIVE 16 0", "DRIVE 0 16", "DRIVE 0", "DRIVE 0 0 [16]",
            "TIMEOUT 4096", "TIMEOUT -1", "TIMEOUT 1 [0]", "TIMEOUT",
            "LDI 256", "LDI -1", "LDI 1 [0]", "WAITRX 0", "WAITRX [256]",
            "CALL", "CALL missing", "CALL top [0]", "RET 0", "RET [0]",
        ):
            with self.subTest(instruction=instruction):
                with self.assertRaisesRegex(ValueError, "line 3:"):
                    assemble("top: PUSH\n# a comment\n" + instruction)

    def test_no_instruction_at_target(self):
        with self.assertRaisesRegex(ValueError, "line 2:"):
            assemble("JMP end\nend:\n# no instruction here")
        with self.assertRaisesRegex(ValueError, "line 1:"):
            assemble("# empty")
