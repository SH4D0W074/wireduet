"""Instruction and simultaneous queue behaviour outside normal bridge traffic."""

import unittest
from collections import deque

from bridge.assembler import assemble
from bridge.model import Engine, Pair, WaitTimeout


def pair(a, b="idle: JMP idle"):
    return Pair(assemble(a), assemble(b))


class EngineTests(unittest.TestCase):
    def test_atomic_drive_and_ldi(self):
        dut = pair("DRIVE 11 9 [1]\nLDI 0x80\nOUT MSB 0\nSET 3\nDRIVE 0 0")
        for expected in ((5, 1, 9, 0), (5, 1, 9, 0), (5, 1, 9, 128),
                         (0, 1, 9, 0), (3, 1, 9, 0), (0, 0, 0, 0)):
            dut.step(0)
            a = dut.a
            self.assertEqual((a.controls, a.data, a.drive_oe, a.shift), expected)

    def test_call_overwrites_return_address(self):
        dut = pair("CALL outer\nSET 7\nouter: CALL inner\nRET\ninner: RET")
        for expected in ((2, 1), (4, 3), (3, 3), (3, 3)):
            dut.step(0)
            self.assertEqual((dut.a.pc, dut.a.link), expected)
        dut.reset()
        self.assertEqual(dut.a.link, 0)

    def test_wait_limit_reloads_on_match_and_can_be_disabled(self):
        engine = Engine(assemble("TIMEOUT 2\nWAIT 0 1 [2]\nWAIT 0 1\nTIMEOUT 0\nWAIT 0 1"))
        for pins in (0, 0, 1, 0, 0, 0, 1, 0):
            engine.issue(pins, deque(), deque())
        self.assertEqual((engine.pc, engine.wait_left), (4, 0))
        for _ in range(4096):
            engine.issue(0, deque(), deque())
        self.assertEqual((engine.pc, engine.timeout), (4, False))
        engine.issue(1, deque(), deque())
        self.assertEqual(engine.pc, 5)

    def test_timeout_clears_both_engines_and_queues(self):
        dut = pair("DRIVE 1 1\nPUSH\nloop: JMP loop", "TIMEOUT 2\nWAIT 0 0")
        dut.step(1)
        dut.step(1)
        self.assertTrue(dut.ab)
        with self.assertRaises(WaitTimeout):
            dut.step(1)
        self.assertTrue(dut.timeout and dut.fault)
        self.assertFalse(dut.ab or dut.ba)
        dut.step(0)
        self.assertEqual((dut.a.drive_oe, dut.a.pc, dut.b.pc), (0, 0, 0))
        dut.reset()
        self.assertFalse(dut.timeout or dut.fault)
        dut.step(0)
        self.assertEqual(dut.a.drive_oe, 1)

    def test_corrupt_program_releases_outputs_and_halts(self):
        for bad in (0x0000, 0xF000, 0x6200, 0x6300, 0xA120, 0xA201, 0xA300, 0xD100, 0xE100):
            with self.subTest(bad=bad):
                engine = Engine((0xBFF0, bad), controls=2)
                engine.issue(0, deque(), deque())
                with self.assertRaises(RuntimeError):
                    engine.issue(0, deque(), deque())
                engine.issue(0, deque(), deque())
                self.assertEqual((engine.controls, engine.data, engine.drive_oe), (2, 0, 0))
                self.assertTrue(engine.fault)
                self.assertFalse(engine.timeout)

    def test_timeout_visible_alongside_unloaded_fetch(self):
        dut = pair("SET 0", "TIMEOUT 1\nWAIT 0 0")
        dut.step(1)
        with self.assertRaises(WaitTimeout):
            dut.step(1)
        self.assertTrue(dut.timeout and dut.fault)

    def test_wait_delay_starts_on_synchronised_match(self):
        dut = pair("WAIT 3 0 [2]\nSET 5")
        controls = []
        for pins in (0xF7, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF):
            dut.step(pins)
            controls.append(dut.a.controls)
        # The low pulse reaches WAIT at tick 2. SET issues at 2 + 1 + 2.
        self.assertEqual(controls, [0, 0, 0, 0, 0, 5])

    def test_opposite_shift_orders_and_atomic_control(self):
        dut = pair("SET 0 [1]\nIN 7 MSB\nIN 7 MSB\nOUT LSB 5\nOUT LSB 3")
        for pins in (0x80, 0, 0, 0):
            dut.step(pins)
        self.assertEqual(dut.a.shift, 0b10)
        dut.step(0)
        self.assertEqual((dut.a.data, dut.a.controls), (0, 5))
        dut.step(0)
        self.assertEqual((dut.a.data, dut.a.controls), (1, 3))

    def test_programming_errors(self):
        dut = pair("SET 0")
        dut.step(0)
        with self.assertRaisesRegex(RuntimeError, "unloaded"):
            dut.step(0)
        with self.assertRaisesRegex(RuntimeError, "LOOP"):
            pair("here: LOOP here").step(0)


class QueueTests(unittest.TestCase):
    def test_waitrx_leaves_byte_queued_until_pull(self):
        dut = pair("LDI 0x96\nPUSH [5]",
                   "TIMEOUT 1\nWAITRX [1]\nLDI 0xA0\nPULL")
        for _ in range(2):
            dut.step(0)
        self.assertEqual((dut.b.pc, list(dut.ab)), (1, [0x96]))
        for _ in range(3):
            dut.step(0)
        self.assertEqual((dut.b.shift, list(dut.ab)), (0xA0, [0x96]))
        dut.step(0)
        self.assertEqual((dut.b.shift, list(dut.ab)), (0x96, []))

    def test_no_bypass_in_either_direction(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                tx, rx = "PUSH\nSET 0", "PULL [2]"
                dut = pair(rx, tx) if reverse else pair(tx, rx)
                src, dst = (dut.b, dut.a) if reverse else (dut.a, dut.b)
                src.shift = 0x96
                dut.step(0)
                self.assertEqual((dst.pc, dst.shift, dst.delay), (0, 0, 0))
                dut.step(0)
                self.assertEqual((dst.pc, dst.shift, dst.delay), (1, 0x96, 2))
                self.assertFalse(dut.ab or dut.ba)

    def test_full_stalls_even_with_concurrent_read(self):
        dut = pair("PUSH [3]", "PULL\nPULL\nPULL")
        dut.ab.extend([0x11, 0x22])
        dut.a.shift = 0x33
        dut.step(0)
        self.assertEqual((dut.a.pc, dut.a.delay), (0, 0))
        self.assertEqual(dut.b.shift, 0x11)
        # With one byte pending, the second pull and retried push both commit.
        dut.step(0)
        self.assertEqual((dut.a.pc, dut.a.delay), (1, 3))
        self.assertEqual(dut.b.shift, 0x22)
        self.assertEqual(list(dut.ab), [0x33])
        dut.step(0)
        self.assertEqual(dut.b.shift, 0x33)
        self.assertFalse(dut.ab)

    def test_reset_discards_pending_bytes(self):
        dut = pair("PUSH [8]", "PUSH [8]")
        dut.step(0)
        self.assertTrue(dut.ab and dut.ba)
        dut.reset()
        self.assertFalse(dut.ab or dut.ba)
        for engine in (dut.a, dut.b):
            self.assertEqual((engine.pc, engine.delay), (0, 0))

    def test_pushnb_full_with_concurrent_read(self):
        # One offer on a full queue, then retry explicitly after the delay.
        dut = pair("PUSHNB [1]\nPUSHNB", "PULL [1]\nPULL")
        dut.ab.extend([0x11, 0x22])
        dut.a.shift = 0x33
        dut.step(0)
        self.assertEqual((dut.a.pc, dut.a.delay, dut.a.shift), (1, 1, 0x33))
        self.assertEqual((dut.b.shift, list(dut.ab)), (0x11, [0x22]))
        self.assertTrue(dut.a.tx_drop)
        dut.step(0)
        self.assertFalse(dut.a.tx_drop)
        dut.step(0)
        self.assertEqual((dut.b.shift, list(dut.ab)), (0x22, [0x33]))
        self.assertEqual(dut.tx_drops, 1)
        dut.reset()
        self.assertEqual(dut.tx_drops, 0)
