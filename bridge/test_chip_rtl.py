"""Verify reprogramming through the package pins on RTL and mapped cells."""

from itertools import chain, repeat
import os
from pathlib import Path
import unittest

from bridge.assembler import assemble
from bridge.contract import PAYLOAD, check_spi, uart_stimulus
from bridge.host import Cmd, Status, frame, image, load, sequence
from bridge.rtl_sim import HAS_ICARUS, ROOT, simulate
from bridge.test_programs import uart_frames


EN, RESET_N, CS, SCK, MOSI = 0x800, 0x1000, 0x400, 0x200, 0x100
TARGET, NACK_ADDR, NACK_DATA, STRETCH = 0x2000, 0x4000, 0x8000, 0x10000
IDLE = EN | RESET_N | CS | 0xff
EXPECT_CRC = os.environ.get("BRIDGE_EXPECT_CRC", "1") != "0"


class Bench:
    """Build a clock vector and retain the sample indices of host replies."""

    def __init__(self):
        self.steps = [IDLE ^ RESET_N] * 4 + [IDLE] * 6
        self.target = 0

    def hold(self, n, pins=0xff):
        first = len(self.steps)
        self.steps.extend([(IDLE & ~255) | pins | self.target] * n)
        return slice(first, len(self.steps))

    def uart(self, levels):
        first = len(self.steps)
        self.steps.extend((IDLE ^ 1) | bit | self.target for bit in levels)
        return slice(first, len(self.steps))

    def send(self, request, length=32):
        samples = []
        for i in range(length):
            bit = (request[i // 8] >> (7 - i % 8)) & 1
            v = (IDLE ^ CS) | bit * MOSI | self.target
            self.steps.extend([v] * 5 + [v | SCK] * 5)
            samples.append(len(self.steps) - 1)
        self.steps.extend([(IDLE ^ CS) | self.target] * 5)
        self.hold(6)
        return samples

    def command(self, *args):
        return self.send(frame(*args))

    def program(self, registers):
        return [(request, self.send(request)) for request in sequence(registers)]

    def run(self, waves=None):
        chip = os.environ.get("BRIDGE_CHIP")
        if chip:
            models = os.environ.get("BRIDGE_CELL_MODELS", "").split(os.pathsep)
            sources = [str(Path(p).resolve()) for p in [*models, chip] if p]
        else:
            sources = sorted(str(p) for p in (ROOT.parent / "src").glob("*.v"))
        text = "".join(f"{v:x}\n" for v in self.steps)
        rows = simulate("chip_tb", [*sources, "tb/chip_tb.v"], text, waves=waves)
        if len(rows) != len(self.steps):
            raise AssertionError("Incomplete pin trace")
        self.trace = [int(row, 16) for row in rows]

    def read(self, samples):
        reply = 0
        for index in samples:
            # The saved index is the last high tick. A mode-0 controller
            # needs MISO before the rising edge, five chip clocks earlier.
            bit = (self.trace[index - 5] >> 8) & 1
            if any((row >> 8) & 1 != bit for row in self.trace[index - 4:index + 1]):
                raise AssertionError(f"MISO unstable across SCK rise at tick {index - 4}")
            reply = (reply << 1) | bit
        if reply > 0xffff:
            raise AssertionError("MISO active during header")
        return reply

    def verify(self, registers, log):
        # Replay real MISO samples through the same checker used by a host.
        requests = iter(log)

        def transfer(packet):
            request, samples = next(requests)
            if request != packet:
                raise AssertionError("Host packet mismatch")
            return self.read(samples).to_bytes(4, "big")

        return load(transfer, registers)


def i2c_frames(trace):
    """Decode SDA on clock rises from START through STOP, including ACKs."""
    messages = []
    prev_sda = prev_scl = 1
    bits = None
    for row in trace:
        sda, scl = (row >> 1) & 1, (row >> 2) & 1
        if prev_scl and scl and sda != prev_sda:
            if sda:
                if bits is None or bits[-1:] != "0":
                    raise AssertionError("Invalid STOP")
                messages.append(bits[:-1])  # Exclude the STOP setup edge.
                bits = None
            elif bits is None:
                bits = ""
            else:
                raise AssertionError("Unexpected repeated START")
        elif scl and not prev_scl:
            if bits is None:
                raise AssertionError("Clock outside transaction")
            if len(bits) in (8, 17) and (row >> 24) & 2:
                raise AssertionError("SDA not released for ACK")
            bits += str(sda)
        prev_sda, prev_scl = sda, scl
    if bits is not None:
        raise AssertionError("Missing STOP")
    return messages


@unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
class ChipTests(unittest.TestCase):
    def test_protocol_switch(self):
        bus = Bench()
        spi, i2c = image("uart-spi"), image("uart-i2c")
        load_spi = bus.program(spi)
        first = bus.uart(uart_stimulus())
        bus.command(Cmd.STOP)
        parked = bus.hold(10)
        bus.target = TARGET
        load_i2c = bus.program(i2c)
        second = bus.uart(chain(uart_stimulus(), repeat(1, 900)))
        bus.run(os.environ.get("BRIDGE_CHIP_VCD"))
        for program, log in [(spi, load_spi), (i2c, load_i2c)]:
            self.assertTrue(bus.verify(program, log) & Status.RUNNING)
        self.assertEqual({row >> 24 for row in bus.trace[first]}, {0x0e})
        check_spi([((v >> 3) & 1, (v >> 2) & 1, (v >> 1) & 1)
                   for v in bus.trace[first]])
        self.assertFalse(any(row >> 24 for row in bus.trace[parked]))
        self.assertEqual(i2c_frames(bus.trace[second]),
                         [f"101000000{byte:08b}0" for byte in PAYLOAD])
        self.assertFalse(any(row & 8 for row in bus.trace[second]))

    def test_i2c_nack_stretch_and_timeout(self):
        bus = Bench()
        bus.target = TARGET
        bus.program(image("uart-i2c"))
        traces = []
        for mode in (0, STRETCH, NACK_ADDR, NACK_DATA, 0):
            bus.target = TARGET | mode
            traces.append(bus.uart(chain(uart_frames([0x96]), repeat(1, 1100))))
        bus.uart(uart_frames([0xff]))
        stuck = bus.hold(2300, 0xfb)  # SCL forced low during the address
        status = bus.command(Cmd.STATUS)
        bus.command(Cmd.STOP)
        stopped = bus.command(Cmd.STATUS)
        bus.command(Cmd.START)
        recovered = bus.uart(chain(uart_frames([0x53]), repeat(1, 1100)))
        restarted = bus.command(Cmd.STATUS)
        bus.run()
        expected = ["101000000100101100", "101000000100101100",
                    "101000001", "101000000100101101", "101000000100101100"]
        for i, segment in enumerate(traces):
            rows = bus.trace[segment]
            self.assertEqual(i2c_frames(rows), [expected[i]])
            self.assertEqual(sum(bool(x & 8) for x in rows), 10 if i in (2, 3) else 0)
        def last_low(segment):
            return max(i for i, row in enumerate(bus.trace[segment]) if row & 6 != 6)
        self.assertGreater(last_low(traces[1]), last_low(traces[0]) + 50)
        self.assertEqual(bus.trace[stuck][-1] >> 24, 0)
        self.assertEqual(bus.read(status) & 15, Status.TIMEOUT_B | Status.FAULT)
        self.assertEqual(bus.read(stopped) & 15, 0)
        self.assertEqual(bus.read(restarted) & 15, Status.RUNNING)
        self.assertEqual(i2c_frames(bus.trace[recovered]), ["101000000010100110"])

    def test_gpio_mapping_direction_and_protection(self):
        bus = Bench()
        # Reverse the eight source lanes. Change data and direction atomically.
        program = dict(enumerate(assemble("DRIVE 5 15 [8]\nDRIVE 10 10\nend: JMP end")))
        program.update(enumerate(assemble("DRIVE 3 15 [8]\nDRIVE 12 5\nend: JMP end"), 32))
        program.update((0x40 + i, 0x10 | (7 - i)) for i in range(8))
        log = bus.program(program)
        bus.command(Cmd.WRITE, 0x40, 0)
        rejected = bus.command(Cmd.STATUS)
        route = bus.command(Cmd.READ, 0x40)
        bus.command(Cmd.CLEAR)
        cleared = bus.command(Cmd.STATUS)
        bus.command(Cmd.STOP)
        bus.send(frame(Cmd.WRITE, 0, 0xffff), length=31)
        original = bus.command(Cmd.READ, 0)
        bus.command(Cmd.START)
        bus.steps.extend([IDLE ^ EN] * 4)
        bus.hold(6)
        erased = bus.command(Cmd.READ, 0)
        bus.run()
        # Five trailing SCK-low ticks, then CS sync, commit and first issue.
        start = log[-2][1][-1] + 9
        self.assertEqual(bus.trace[start - 1] >> 24, 0)
        states = [v >> 16 for v in bus.trace[start:start + 12]]
        self.assertEqual(states, [0xffac] * 9 + [0x5a53] * 3)
        self.assertEqual(bus.read(route), 0x17)
        self.assertTrue(bus.read(rejected) & Status.COMMAND_ERROR)
        self.assertFalse(bus.read(cleared) & Status.COMMAND_ERROR)
        self.assertEqual(bus.read(original), program[0])
        self.assertEqual(bus.read(erased), 0)
        self.assertEqual(bus.trace[-1] >> 24, 0)

    def test_timestamp_and_overrun(self):
        bus = Bench()
        program = {0: 0xa000, 32: 0xa000, 0x48: 0x18 | 7}
        bus.program(program)
        bus.command(Cmd.STOP)
        bus.command(Cmd.START)
        bus.hold(11)
        bus.hold(30, 0x7f)
        stamp = bus.command(Cmd.READ, 0x4b)
        first = bus.command(Cmd.STATUS)
        bus.command(Cmd.CLEAR)
        empty = bus.command(Cmd.STATUS)
        bus.hold(20, 0x7f)
        second = bus.command(Cmd.STATUS)
        bus.run()
        # Three running ticks in the final CS interval, 11 idle ticks, two sync ticks.
        self.assertEqual(bus.read(stamp), 16)
        self.assertEqual(bus.read(first) & 0x70, Status.CAPTURE_VALID | Status.OVERRUN)
        self.assertEqual(bus.read(empty) & 0x70, 0)
        self.assertEqual(bus.read(second) & 0x70, Status.CAPTURE_VALID | Status.OVERRUN)

    def test_rising_capture_across_wrap_and_stop(self):
        bus = Bench()
        bus.program({0: 0xa000, 32: 0xa000, 0x48: 0x08 | 6})
        bus.command(Cmd.STOP)
        bus.command(Cmd.START)
        bus.hold(65536 + 5, 0xbf)  # Falling edge on pin 6 is masked.
        bus.hold(8)
        bus.command(Cmd.STOP)
        stamp = bus.command(Cmd.READ, 0x4b)
        status = bus.command(Cmd.STATUS)
        ticks = bus.command(Cmd.READ, 0x4c)
        bus.command(Cmd.CLEAR)
        frozen = bus.command(Cmd.READ, 0x4c)
        bus.run()
        # Three ticks after START, five after wrap, two for synchronisation.
        self.assertEqual(bus.read(stamp), 10)
        self.assertEqual(bus.read(status) & 0x71, Status.CAPTURE_VALID | Status.CAPTURE_LEVEL)
        self.assertEqual(bus.read(ticks), 3 + 5 + 8 + 327)
        self.assertEqual(bus.read(frozen), bus.read(ticks))

    def test_crc8(self):
        bus = Bench()
        results = []
        for cfg in (0x0007, 0xff1d):
            program = image()
            program[0x49] = cfg
            bus.program(program)
            bus.uart(chain(uart_frames(b"123456789"), repeat(1, 200)))
            results.append(bus.command(Cmd.READ, 0x4a))
        status = bus.command(Cmd.STATUS)
        bus.run()
        self.assertEqual(bool(bus.read(status) & Status.CRC_PRESENT), EXPECT_CRC)
        self.assertEqual([bus.read(r) for r in results], [0xf4, 0xb4] if EXPECT_CRC else [0, 0])

    def test_crc_does_not_count_a_stalled_push(self):
        bus = Bench()
        source = assemble("LDI 49\nPUSH\nLDI 50\nPUSH\nLDI 51\nPUSH\nend: JMP end")
        bus.program({**dict(enumerate(source)), 32: 0xa000})
        crc = bus.command(Cmd.READ, 0x4a)
        bus.run()
        # CRC-8 of ASCII 12, with 3 still blocked.
        self.assertEqual(bus.read(crc), 0x72 if EXPECT_CRC else 0)
