"""Run the bridge programs against an I²C target reacting only to pin edges."""

from itertools import chain, repeat
import unittest

from bridge.assembler import assemble
from bridge.demo import PROGRAMS
from bridge.model import Pair, WaitTimeout
from bridge.test_programs import uart_frames


def bits(byte):
    return [int(bit) for bit in f"{byte:08b}"]


class I2CTargetTests(unittest.TestCase):
    def run_bus(self, payload, *, nack=(), stretch=0):
        """nack selects (transaction index, byte index), 0 for address or 1 for data."""
        dut = Pair(*(assemble((PROGRAMS / name).read_text())
                     for name in ("uart_rx.asm", "i2c_tx.asm")))
        self.dut = dut
        self.stretched = 0
        frames, stops, pulses = [], [], []
        frame = None
        ack = False
        prev_sda = prev_scl = 1
        pulse_start = None
        levels = chain(repeat(1, 20), uart_frames(payload), repeat(1, 3000))
        for tick, rx in enumerate(levels):
            # Resolve wired-AND pull-ups before the next engine clock.
            values = dut.b.data | (dut.b.controls << 1)
            low = dut.b.drive_oe & ~values
            sda = int(not (low & 1 or ack))
            scl = int(not (low & 2))
            if scl and frame == [] and not prev_scl and self.stretched < stretch:
                scl = 0  # hold the first bit low after the controller releases SCL
                self.stretched += 1

            if values & dut.b.drive_oe & 4:
                if pulse_start is None:
                    pulse_start = tick
            elif pulse_start is not None:
                pulses.append((len(frames), tick - pulse_start))
                pulse_start = None

            if scl != prev_scl:
                self.assertEqual(sda, prev_sda, f"SDA changed at SCL edge {tick}")
                self.assertIsNotNone(frame, f"clock outside a transaction at {tick}")
                if scl:
                    if len(frame) in (8, 17):
                        self.assertFalse(low & 1, "controller must release SDA for ACK")
                    frame.append(sda)
                else:
                    # Drive ACK during the low interval before each ninth clock.
                    ack = len(frame) in (8, 17) and (len(frames), len(frame) // 9) not in nack
            elif scl and prev_sda != sda:
                if not sda:
                    self.assertIsNone(frame, f"unexpected START at {tick}")
                    frame = []
                else:
                    self.assertIsNotNone(frame, f"unexpected STOP at {tick}")
                    frames.append(frame)
                    stops.append(tick)
                    frame = None

            prev_sda, prev_scl = sda, scl
            dut.step(0xF8 | (scl << 2) | (sda << 1) | rx)

        self.assertIsNone(frame, "missing STOP")
        self.assertIsNone(pulse_start, "NACK output stuck high")
        self.assertEqual((prev_sda, prev_scl), (1, 1))
        self.assertEqual(len(frames), len(payload))
        for i, byte in enumerate(payload):
            expected = bits(0x50 << 1) + [int((i, 0) in nack)]
            if (i, 0) not in nack:
                expected += bits(byte) + [int((i, 1) in nack)]
            # Raising SCL with SDA low prepares the STOP after the last ACK.
            self.assertEqual(frames[i], expected + [0], f"transaction {i}")
        self.assertEqual(pulses, [(i, 10) for i, _ in nack])
        return stops

    def test_all_bytes_back_to_back(self):
        self.run_bus(range(256))

    def test_address_then_data_nack_then_recovery(self):
        self.run_bus([0x96, 0x00, 0x53], nack=((0, 0), (1, 1)))

    def test_stretch_delays_stop(self):
        normal = self.run_bus([0x96])
        stretched = self.run_bus([0x96], stretch=73)
        self.assertEqual(stretched[0] - normal[0], 73)

    def test_stuck_clock_times_out_and_releases_pins(self):
        with self.assertRaises(WaitTimeout):
            self.run_bus([0x96], stretch=3000)
        self.assertEqual(self.stretched, 2000)
        self.assertTrue(self.dut.fault and self.dut.timeout)
        self.assertEqual((self.dut.a.drive_oe, self.dut.b.drive_oe), (0, 0))
