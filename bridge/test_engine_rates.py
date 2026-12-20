"""Exercise both engine enables using only the 60 MHz chip's package pins."""

from itertools import groupby, product
import unittest

from bridge.contract import BAUD, PAYLOAD
from bridge.host import Cmd, SPEED_REG, Status, image
from bridge.rtl_sim import HAS_ICARUS
from bridge.test_chip_rtl import Bench, EXPECT_CRC, TARGET, i2c_frames
from bridge.test_programs import uart_frames


SYSTEM_MHZ = 60
CLOCK_HZ = SYSTEM_MHZ * 1_000_000
STARTED = Status.RUN_REQUESTED | (Status.CRC_PRESENT if EXPECT_CRC else 0)


@unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
class EngineRateTests(unittest.TestCase):
    def test_uart_to_spi(self):
        for a, b in product((10, 60), repeat=2):
            for baud in ((BAUD, 1_000_000) if a == 60 else (BAUD,)):
                with self.subTest(a_mhz=a, b_mhz=b, baud=baud):
                    self.check_spi(a, b, baud)

    def test_grant_receiver_and_fast_spi(self):
        bus = Bench(system_mhz=60)
        config = image("uart-spi", grant=True, b_mhz=60)
        log = bus.program(config)
        frames = []
        for byte in PAYLOAD:
            bus.hold(20)
            frames.append(bus.uart(uart_frames([byte], clock_hz=CLOCK_HZ)))
        bus.hold(100)
        status = bus.command(Cmd.STATUS)
        crc = bus.command(Cmd.READ, 0x4a)
        bus.run()
        bus.verify(config, log)
        for frame in frames:
            rows = bus.trace[frame.start - 1:frame.stop]
            self.assertTrue(all(r & (1 << 28) for r in rows))
            levels = [grant for grant, _ in groupby(bool(r & 16) for r in rows)]
            self.assertEqual(levels, [True, False, True])
        self.assertEqual(bus.read(status), STARTED | Status.RUNNING)
        self.assertEqual(bus.read(crc), 0x4b if EXPECT_CRC else 0)

    def check_spi(self, a, b, baud):
        bus = Bench(system_mhz=SYSTEM_MHZ)
        config = image("uart-spi", system_mhz=SYSTEM_MHZ, a_mhz=a, b_mhz=b, baud=baud)
        log = bus.program(config)
        begin = bus.uart(uart_frames(PAYLOAD, clock_hz=CLOCK_HZ, baud=baud)).start
        end = bus.hold(600).stop  # Enough time for the last 1 MHz frame.
        status = bus.command(Cmd.STATUS)
        crc = bus.command(Cmd.READ, 0x4a)
        bus.run()
        bus.verify(config, log)
        self.assertEqual(bus.read(status), STARTED | Status.RUNNING)
        self.assertEqual(bus.read(crc), 0x4b if EXPECT_CRC else 0)

        rows = bus.trace[begin:end]
        self.assertEqual({r >> 24 for r in rows}, {0x0e})
        self.assertFalse(any(r & 4 for r in rows if r & 8))  # SCK idle low
        self.assertTrue(rows[0] & rows[-1] & 8)  # CS high at both ends
        frames = [[(r >> 1) & 3 for r in group]
                  for cs, group in groupby(rows, key=lambda r: r & 8) if not cs]
        self.assertEqual(len(frames), len(PAYLOAD))
        # Compare SCK and MOSI on every system clock, including the final hold.
        half = 5 * (SYSTEM_MHZ // b)
        for byte, frame in zip(PAYLOAD, frames):
            expected = []
            for shift in range(7, -1, -1):
                bit = (byte >> shift) & 1
                expected.extend([bit] * half + [2 | bit] * half)
            expected.extend([byte & 1] * half)
            self.assertEqual(frame, expected)

    def test_i2c_stretch(self):
        # At /6 the 2,000th WAIT sample occurs 12,000 clocks after release.
        # The pin synchronizer must see SCL high two system clocks before it.
        for a, b, extra, timeout in ((10, 60, 0, False), (10, 60, 6000, True),
                                     (10, 10, 0, False), (10, 10, 6000, False),
                                     (60, 10, 6000, False),
                                     (10, 10, 11998, False), (10, 10, 11999, True)):
            with self.subTest(a_mhz=a, b_mhz=b, extra_clocks=extra):
                self.check_stretch(a, b, extra, timeout)

    def check_stretch(self, a, b, extra, timeout):
        bus = Bench(system_mhz=SYSTEM_MHZ)
        config = image("uart-i2c", system_mhz=SYSTEM_MHZ, a_mhz=a, b_mhz=10)
        if b == 60:
            config[SPEED_REG] &= ~2  # Negative control, bypass the preset's speed guard.
        log = bus.program(config)
        divider = SYSTEM_MHZ // b
        low = 16 * divider
        bus.target = TARGET
        if extra:
            # The bench counts ticks after the falling edge. 6,000 extra = 100 µs.
            bus.target |= (low + extra - 1) << 16
        begin = bus.uart(uart_frames([0x96], clock_hz=CLOCK_HZ)).start
        end = bus.hold(extra + 4000).stop
        status = bus.command(Cmd.STATUS)
        bus.run()
        bus.verify(config, log)
        rows = bus.trace[begin:end]
        edges = [i for i in range(1, len(rows)) if (rows[i] ^ rows[i - 1]) & 4]
        self.assertGreaterEqual(len(edges), 2)
        self.assertEqual(edges[1] - edges[0], low + extra)
        if timeout:
            self.assertEqual(bus.read(status), STARTED | Status.FAULT | Status.TIMEOUT_B)
            fault = next(i for i, row in enumerate(rows) if row & (1 << 10))
            self.assertEqual(fault - edges[0] - low, 2000 * divider)
            self.assertFalse(any(row >> 24 for row in rows[fault:]))
        else:
            self.assertEqual(bus.read(status), STARTED | Status.RUNNING)
            self.assertEqual(i2c_frames(rows), ["101000000100101100"])
            if b == 10:
                # Ignore the first (possibly stretched) low and the ACK gaps.
                # Both the address and data loops must retain 16 + 10 ticks.
                for bit in (*range(1, 8), *range(9, 17)):
                    fall, rise, next_fall = edges[2 * bit:2 * bit + 3]
                    self.assertEqual((rise - fall, next_fall - rise), (96, 60))
