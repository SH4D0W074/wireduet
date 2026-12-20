"""A cooperating sender spends one UIO4 grant per complete UART frame."""

from itertools import chain, groupby, repeat
import unittest

from bridge.assembler import assemble
from bridge.contract import PAYLOAD
from bridge.host import Cmd, Status, image
from bridge.model import Pair
from bridge.rtl_sim import HAS_ICARUS
from bridge.test_chip_rtl import Bench, EXPECT_CRC, TARGET, i2c_frames, stretch
from bridge.test_programs import uart_frames


GRANT, GRANT_OE = 1 << 4, 1 << 28


class GrantTests(unittest.TestCase):
    def test_full_fifo_holds_one_more_frame(self):
        config = image("uart-spi", grant=True, system_mhz=10)
        receiver = [config[i] for i in sorted(config) if i < 32]
        dut = Pair(receiver, assemble("WAIT 7 0\nPULL\nend: JMP end"))
        dut.step(0xff)
        for byte in PAYLOAD[:3]:
            self.assertTrue(dut.a.drive_oe & dut.a.data)
            for rx in uart_frames([byte]):
                dut.step(0xfe | rx)
        # Two bytes queued, one held in A. No new grant until B makes room.
        for _ in range(3000):
            self.assertEqual((dut.a.drive_oe, dut.a.data), (1, 0))
            dut.step(0xff)
        self.assertEqual(bytes(dut.ab), PAYLOAD[:2])
        self.assertEqual(dut.a.shift, PAYLOAD[2])
        for _ in range(10):
            dut.step(0x7f)
        self.assertEqual(bytes([dut.b.shift, *dut.ab]), PAYLOAD[:3])
        self.assertTrue(dut.a.drive_oe & dut.a.data)
        self.assertEqual(dut.tx_drops, 0)

    @unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
    def test_reactive_sender_under_stretch(self):
        bus = Bench()
        config = image("uart-i2c", grant=True, system_mhz=10)
        log = bus.program(config)
        first = len(bus.steps)
        bus.target = TARGET | stretch(1600)
        starts = []
        for byte, latency in zip(PAYLOAD, (19, 0, 7, 13)):
            # The bench takes fixed vectors. Probe the next grant on the
            # actual pins, then replace the unused idle tail with this frame.
            window = bus.hold(500)
            bus.run()
            grant = next((i for i in range(window.start, window.stop)
                          if bus.trace[i] & GRANT_OE and bus.trace[i] & GRANT), None)
            self.assertIsNotNone(grant)
            if byte == PAYLOAD[3]:
                self.assertGreater(grant, window.start)
            del bus.steps[grant + 1:]
            bus.hold(latency)
            starts.append(bus.uart(uart_frames([byte])).start)
            bus.target = TARGET
        end = bus.hold(3000).stop
        status = bus.command(Cmd.STATUS)
        crc = bus.command(Cmd.READ, 0x4a)
        bus.run()
        bus.verify(config, log)
        rows = bus.trace[first:end]
        edges = [i for i in range(1, len(rows)) if (rows[i] ^ rows[i - 1]) & 4]
        self.assertEqual(edges[:2], [882, 882 + 1616])
        self.assertTrue(all(row & GRANT_OE for row in rows))
        for start, stop in zip(starts, starts[1:] + [end]):
            levels = (bool(row & GRANT) for row in bus.trace[start - 1:stop])
            self.assertEqual([v for v, _ in groupby(levels)], [True, False, True])
        self.assertEqual(i2c_frames(rows), [f"101000000{b:08b}0" for b in PAYLOAD])
        self.assertEqual(bus.read(crc), 0x4b if EXPECT_CRC else 0)
        self.assertEqual(bus.read(status) & (Status.RUNNING | Status.TX_DROP_A), Status.RUNNING)

    @unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
    def test_restart_discards_blocked_frame(self):
        bus = Bench()
        bus.target = TARGET
        config = image("uart-i2c", grant=True, system_mhz=10)
        config[0x20] = assemble("WAIT 7 0")[0]  # Park B before it consumes anything.
        bus.program(config)
        bus.uart(uart_frames(PAYLOAD[:3]))
        blocked = bus.hold(100)
        bus.command(Cmd.STOP)
        parked = bus.hold(10)
        bus.command(Cmd.START)
        released = bus.hold(20, 0x7f)
        fresh = bus.uart(chain(uart_frames([0x53]), repeat(1, 1500)))
        bus.run()
        self.assertTrue(all(row & GRANT_OE and not row & GRANT for row in bus.trace[blocked]))
        self.assertFalse(any(row >> 24 for row in bus.trace[parked]))
        self.assertTrue(bus.trace[released.stop - 1] & GRANT_OE)
        self.assertTrue(bus.trace[released.stop - 1] & GRANT)
        self.assertEqual(i2c_frames(bus.trace[released.start:fresh.stop]), ["101000000010100110"])
