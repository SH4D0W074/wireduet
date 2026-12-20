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
    def __init__(self, mode, *, extra_ticks=0, patch=None):
        super().__init__()
        self.mode = mode
        self.extra_ticks = extra_ticks
        self.registers = image(mode, system_mhz=self.system_mhz)
        if patch:
            self.registers.update(patch)
        self.log = self.program(self.registers)
        self.idle = self.hold(20, CS_N)

    def shift(self, byte, bits=8):
        for bit in range(7, 7 - bits, -1):
            mosi = MOSI if byte & (1 << bit) else 0
            self.hold(HALF_BIT, mosi)
            self.hold(HALF_BIT, mosi | SCK)

    def response(self):
        self.shift(0)
        self.hold(HALF_BIT, 0)
        self.hold(HALF_BIT, CS_N)

    def exchange(self, byte):
        self.shift(byte)
        # Index zero for all response timing is the last command SCK fall.
        fall = len(self.steps)
        self.hold(REPLY_GAP + self.extra_ticks, 0)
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
        rows = simulate("peripheral_tb", [*sources, "tests/peripheral/peripheral_tb.v"],
                        text, waves=waves)
        if len(rows) != len(self.steps):
            raise AssertionError("Incomplete peripheral pin trace")
        self.trace = [int(row, 16) for row in rows]
        self.verify(self.registers, self.log)
        self.status = self.read(status)

    def read_reply(self, fall):
        """Sample MISO on rising SCK and check stability across each high phase."""
        start = fall + REPLY_GAP + self.extra_ticks
        value = 0
        for edge in range(start + HALF_BIT, start + BYTE_TICKS, 2 * HALF_BIT):
            bit = self.trace[edge] & MISO
            if any(row & MISO != bit for row in self.trace[edge - 1:edge + HALF_BIT]):
                raise AssertionError(f"MISO unstable across SCK rise at tick {edge}")
            value = (value << 1) | bool(bit)
        return value

    def controller_trace(self):
        """UIO 0..4 levels and enables, including the final idle gap."""
        return [row & 0x1f00001f for row in self.trace[self.idle.stop:self.end]]
