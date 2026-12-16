"""Compare a single RTL engine with Engine.issue one edge at a time."""

from collections import deque
from random import Random
from typing import NamedTuple
import unittest

from bridge.assembler import DEPTH, Opcode
from bridge.model import Engine, FIFO_DEPTH
from bridge.rtl_sim import HAS_ICARUS, simulate


IDLE = 0b101
RESET_STATE = (0, 0, 0, 0, IDLE, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)


class Cycle(NamedTuple):
    word: int
    pins: int = 0
    rx_valid: int = 1
    rx_data: int = 0x96
    tx_ready: int = 1
    instr_valid: int = 1
    reset: int = 0


def run_engine(cycles):
    text = "".join(" ".join(f"{x:x}" for x in cycle) + "\n" for cycle in cycles)
    rows = simulate("engine_tb", ["../src/bridge_engine.v", "tb/engine_tb.v"], text)
    return [tuple(map(int, row.split())) for row in rows]


def instructions(engine):
    # Explicit stalls, both branch outcomes, PC wrap from 31 and count limits.
    yield Cycle(0x1F00)                    # WAIT 7 1
    yield Cycle(0x1F00, pins=0x80)
    yield Cycle(0x2F1F)                    # BR 7 1 31, untaken
    yield Cycle(0x2F1F, pins=0x80)         # taken
    yield Cycle(0x3000)                    # COUNT 1 at PC 31
    yield Cycle(0x501F)                    # LOOP exits
    yield Cycle(0x3F00)                    # COUNT 16
    for _ in range(16):
        yield Cycle(0x5002)
    yield Cycle(0x7000, rx_valid=0)
    yield Cycle(0x7000)
    yield Cycle(0x6000, tx_ready=0)
    yield Cycle(0x6000)
    yield Cycle(0x6101, tx_ready=0)       # full: report drop and honour delay
    yield Cycle(0x6100, tx_ready=0)
    yield Cycle(0x6100)
    yield Cycle(0x4F00, pins=0x80)
    yield Cycle(0x4000)
    yield Cycle(0x8B00)
    yield Cycle(0x8100)
    yield Cycle(0xA01A)
    yield Cycle(0xA200)                    # reset link = 0
    yield Cycle(0xA11F)                    # CALL 31
    yield Cycle(0xA107)                    # nested CALL, link wraps to 0
    yield Cycle(0xA200)
    yield Cycle(0xA109)
    yield Cycle(0xA200)                    # return to PC 1
    yield Cycle(0xC002)
    yield Cycle(0xE000, rx_valid=0)
    yield Cycle(0xE000, rx_valid=0)
    yield Cycle(0xE000)
    yield Cycle(0xD0A1)
    yield Cycle(0x1F00)
    yield Cycle(0x1F00, pins=0x80)         # final sample wins
    yield Cycle(0x1F00)
    yield Cycle(0x1F00, pins=0x80)         # previous success reloaded limit
    yield Cycle(0xC000)
    yield Cycle(0xBAFF)
    for _ in range(15):
        yield Cycle(0x8100)
    yield Cycle(0x8100)                    # OUT and SET preserve OE
    yield Cycle(0x97FF)                    # SET 7 [255]
    for _ in range(255):
        yield Cycle(0x7000, instr_valid=0)  # no fetch or pop during delay

    rng = Random(0xB012)
    for _ in range(1024):
        op = rng.choice(tuple(Opcode))
        if op == Opcode.LOOP and not engine.count:
            op = Opcode.COUNT
        arg = 0
        if op in (Opcode.WAIT, Opcode.BR, Opcode.IN, Opcode.OUT, Opcode.COUNT, Opcode.DRIVE):
            arg = rng.randrange(16)
        elif op == Opcode.SET:
            arg = rng.randrange(8)
        elif op == Opcode.JMP:
            arg = rng.randrange(3)
        elif op == Opcode.PUSH:
            arg = rng.randrange(2)
        branch = op in (Opcode.BR, Opcode.JMP, Opcode.LOOP)
        low = rng.randrange(DEPTH if branch else 5)
        if op == Opcode.JMP and arg == 2:
            low = 0
        elif op in (Opcode.LDI, Opcode.DRIVE):
            low = rng.randrange(256)
        elif op == Opcode.TIMEOUT:
            low = rng.randrange(64, 4096)  # exercise expiry separately
        word = op << 12 | arg << 8 | low
        pc = engine.pc
        while True:
            branch_issues = branch and not engine.delay
            yield Cycle(word, rng.randrange(256), rng.randrange(2),
                        rng.randrange(256), rng.randrange(2))
            if engine.pc != pc or branch_issues:
                break


@unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
class EngineRTLTests(unittest.TestCase):
    def test_issue(self):
        model = Engine((), IDLE)
        cycles = [Cycle(0x6000, reset=1)]
        expected = [RESET_STATE]
        for cycle in instructions(model):
            cycles.append(cycle)
            # Drive the instruction port directly. The PC is checked independently.
            model.program = (cycle.word,) * DEPTH if cycle.instr_valid else ()
            rx = deque([cycle.rx_data] if cycle.rx_valid else [])
            tx = deque([] if cycle.tx_ready else [0] * FIFO_DEPTH)
            op = model.issue(cycle.pins, rx, tx)
            push = op == Opcode.PUSH
            expected.append((op == Opcode.PULL, push, model.shift if push else 0,
                             0, model.controls, model.data, model.pc, model.delay,
                             model.count, model.shift, model.drive_oe, model.timeout_limit,
                             model.wait_left, 0, 0, model.link, model.tx_drop))
        rows = run_engine(cycles)
        self.assertEqual(len(rows), len(expected))
        for tick, (actual, want) in enumerate(zip(rows, expected)):
            self.assertEqual(actual, want, f"tick {tick}: {cycles[tick]}")

    def test_sticky_fault_and_reset(self):
        reset = Cycle(0x7000, reset=1)
        # Unloaded fetch, unknown opcode, inactive LOOP, then reserved bits.
        invalid = [Cycle(0x6000, instr_valid=0), Cycle(0xF000), Cycle(0x5000)]
        invalid += [Cycle(word) for word in (0x2020, 0x5100, 0x6200, 0x6300, 0x7100, 0x9800,
                                             0xA020, 0xA120, 0xA201, 0xA300, 0xD100, 0xE100)]
        for bad in invalid:
            with self.subTest(bad=bad):
                # A live count isolates the reserved-bit check on LOOP.
                setup = Cycle(0x3000 if bad.word == 0x5100 else 0x9000)
                rows = run_engine([reset, setup, Cycle(0x7000), Cycle(0xB1F0), bad,
                                   Cycle(0x7000), Cycle(0x6000), reset, Cycle(0x9100)])
                self.assertEqual(len(rows), 9)
                self.assertEqual(rows[3][3:6], (0, 0, 1))
                self.assertEqual(rows[3][10], 15)
                self.assertEqual(rows[4][13:15], (0, 1))
                for row in rows[4:7]:
                    self.assertEqual(row[:6], (0, 0, 0, 1, IDLE, 0))
                    self.assertEqual(row[10], 0)
                self.assertEqual(rows[7], RESET_STATE)
                self.assertEqual(rows[8][3:7], (0, 1, 0, 1))

    def test_wait_timeout_boundaries(self):
        reset = Cycle(0x7000, reset=1)
        wait = Cycle(0x1100)
        for limit in (1, 2, 256, 4095):
            with self.subTest(limit=limit):
                setup = [reset, Cycle(0xB1F0), Cycle(0xC000 | limit)]
                rows = run_engine(setup + [wait] * limit + [wait, reset])
                self.assertEqual(len(rows), limit + 5)
                for row in rows[2:-3]:
                    self.assertEqual((row[3], row[10], *row[13:15]), (0, 15, 0, 0))
                self.assertEqual(rows[-3][3:6], (1, IDLE, 0))
                self.assertEqual(rows[-3][10], 0)
                self.assertEqual(rows[-3][13:15], (1, 1))
                self.assertEqual(rows[-2][3], 1)
                self.assertEqual(rows[-2][13], 0)
                self.assertEqual(rows[-1], RESET_STATE)

    def test_expiry_visible_even_with_synchronous_clear(self):
        rows = run_engine([Cycle(0x7000, reset=1), Cycle(0xC001),
                           Cycle(0x1100, reset=1)])
        # The pair drives reset from fault_now on the same edge.
        self.assertEqual(rows[-1][13:15], (1, 1))
        self.assertEqual(rows[-1][:13], RESET_STATE[:13])
