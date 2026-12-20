"""Drive the SPI controller and host through separate sets of package pins."""

import os
from pathlib import Path

from bridge.host import Cmd
from bridge.programs.peripheral import image
from bridge.rtl_sim import ROOT, simulate
from bridge.test_chip_rtl import Bench


CS_N, SCK, MOSI, MISO, READY, TX, RX = (1 << i for i in range(7))
HALF_BIT = 10                 # 500 kHz mode 0 with a 10 MHz chip clock
REPLY_GAP = 1845              # Fixed controller schedule, including READY margin
BYTE_TICKS = 16 * HALF_BIT


def compare_pins(relay, local):
    """Compare every controller tick and give the first mismatch a useful location."""
    for tick, (a, b) in enumerate(zip(relay, local, strict=True)):
        if a != b:
            raise AssertionError(f"controller tick {tick}: relay {a:08x}, local {b:08x}")


class PeripheralBench(Bench):
    def __init__(self, mode, *, extra_ticks=0, patch=None, system_mhz=10):
        super().__init__(system_mhz=system_mhz)
        self.mode = mode
        self.extra_ticks = extra_ticks
        # Protocol durations are in 10 MHz engine ticks. Trace indices and
        # host SPI commands always use the actual system clock.
        self.divider = system_mhz // 10
        self.half_bit = HALF_BIT * self.divider
        self.reply_gap = (REPLY_GAP + extra_ticks) * self.divider
        self.registers = image(mode, system_mhz=self.system_mhz)
        if patch:
            self.registers.update(patch)
        self.log = self.program(self.registers)
        self.idle = self.hold(20 * self.divider, CS_N)

    def shift(self, byte, bits=8):
        for bit in range(7, 7 - bits, -1):
            mosi = MOSI if byte & (1 << bit) else 0
            self.hold(self.half_bit, mosi)
            self.hold(self.half_bit, mosi | SCK)

    def response(self):
        self.shift(0)
        self.hold(self.half_bit, 0)
        self.hold(self.half_bit, CS_N)

    def exchange(self, byte):
        self.shift(byte)
        # Index zero for all response timing is the last command SCK fall.
        fall = len(self.steps)
        self.hold(self.reply_gap, 0)
        self.response()
        return fall

    def run(self, waves=None):
        self.end = len(self.steps)
        status = self.command(Cmd.STATUS)
        chip = os.environ.get("BRIDGE_CHIP")
        if chip:
            models = os.environ.get("BRIDGE_CELL_MODELS", "").split(os.pathsep)
            sources = [Path(p).resolve() for p in [*models, chip] if p]
        else:
            sources = sorted((ROOT.parent / "src").glob("*.v"))
        text = f"{self.extra_ticks}\n" + "".join(f"{v:x}\n" for v in self.steps)
        args = ("+clock60",) if self.system_mhz == 60 else ()
        rows = simulate("peripheral_tb", [*sources, "tests/peripheral/peripheral_tb.v"],
                        text, waves=waves, plusargs=args)
        if len(rows) != len(self.steps):
            raise AssertionError("Incomplete peripheral pin trace")
        self.trace = [int(row, 16) for row in rows]
        self.verify(self.registers, self.log)
        self.status = self.read(status)

    def read_reply(self, fall):
        return self.read_response(fall + self.reply_gap)

    def read_response(self, start):
        """Sample MISO on rising SCK and check stability across each high phase."""
        end = start + BYTE_TICKS * self.divider
        for tick in range(start, end):
            row = self.trace[tick]
            if not row & READY or not (row >> 24) & MISO:
                raise AssertionError(f"Missing READY or MISO drive at tick {tick}")
        value = 0
        for edge in range(start + self.half_bit, end, 2 * self.half_bit):
            bit = self.trace[edge] & MISO
            if any(row & MISO != bit for row in self.trace[edge - 1:edge + self.half_bit]):
                raise AssertionError(f"MISO unstable across SCK rise at tick {edge}")
            value = (value << 1) | bool(bit)
        return value

    def controller_trace(self):
        """UIO 0..4 levels and enables, including the final idle gap."""
        return [row & 0x1f00001f for row in self.trace[self.idle.stop:self.end]]
