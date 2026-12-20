"""Public-port tests for the two-engine RTL or its synthesised netlist."""

from itertools import chain, repeat
import os
from pathlib import Path
from random import Random
import unittest

from bridge.assembler import assemble
from bridge.contract import check_spi, uart_stimulus
from bridge.demo import Bridge
from bridge.model import Pair
from bridge.rtl_sim import HAS_ICARUS, simulate
from bridge.test_programs import uart_frames


RESET = 1 << 32
RUN = 1 << 31
WRITE = 1 << 30
FAULT = 1 << 8
IDLE = 0x04  # {A controls, A data, B controls, B data}


def write(address, word):
    return WRITE | (address << 24) | (word << 8)


def load(a, b):
    return ([RESET] + [write(i, w) for i, w in enumerate(a)]
            + [write(32 + i, w) for i, w in enumerate(b)])


def run_pair(vectors, *, waves=None):
    netlist = os.environ.get("BRIDGE_NETLIST")
    if netlist:
        models = os.environ.get("BRIDGE_CELL_MODELS", "").split(os.pathsep)
        sources = [str(Path(p).resolve()) for p in [*models, netlist] if p]
    else:
        sources = ["../src/bridge_engine.v", "../src/bridge_fifo.v",
                   "../src/bridge_store.v", "../src/bridge_pair.v"]
    text = "".join(f"{v:09x}\n" for v in vectors)
    rows = simulate("pair_tb", [*sources, "tb/pair_tb.v"], text, waves=waves)
    if len(rows) != len(vectors):
        raise AssertionError(f"{len(rows)} outputs for {len(vectors)} input clocks")
    return [int(row, 16) for row in rows]


@unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
class PairRTLTests(unittest.TestCase):
    def run_uart(self, levels, *, waves=None):
        # None drops run for one edge, without reloading either program.
        ref = Bridge()
        setup = load(*ref.pair.programs)
        vectors = [0 if bit is None else RUN | 0xfe | bit for bit in levels]
        rows = run_pair(setup + vectors, waves=waves)
        self.assertEqual(rows[:len(setup)], [IDLE] * len(setup))
        outputs = rows[len(setup):]
        for tick, (bit, actual) in enumerate(zip(levels, outputs)):
            cs, sck, mosi = ref.step(bit, reset=bit is None)
            expected = (cs << 2) | (sck << 1) | mosi
            if actual != expected:
                self.fail(f"tick {tick}: expected {expected:#05x}, got {actual:#05x}")
        return outputs

    def test_uart_to_spi(self):
        outputs = self.run_uart(uart_stimulus(), waves=os.environ.get("BRIDGE_VCD"))
        check_spi([(v >> 2, (v >> 1) & 1, v & 1) for v in outputs])

    def test_256_consecutive_bytes(self):
        levels = list(chain(repeat(1, 20), uart_frames(range(256)), repeat(1, 1000)))
        outputs = self.run_uart(levels)
        # Independently sample MOSI on each rising edge while CS_n is asserted.
        bits = [now & 1 for prev, now in zip(outputs, outputs[1:])
                if (now & 6) == 2 and not (prev & 2)]
        self.assertEqual(bits, [int(b) for byte in range(256) for b in f"{byte:08b}"])

    def test_errors_and_restart_during_transfer(self):
        bad = list(chain(repeat(1, 20), repeat(0, 25), repeat(1, 100),
                         uart_frames([0xff], stop=0), repeat(0, 1800), repeat(1, 1000)))
        stimulus = uart_stimulus()
        prefix = bad + stimulus[:860]  # first SCK high
        outputs = self.run_uart(prefix + [None] + stimulus)
        self.assertEqual(outputs[:len(bad)], [IDLE] * len(bad))
        self.assertEqual(outputs[len(prefix) - 1] & 6, 2)
        self.assertEqual(outputs[len(prefix)], IDLE)
        check_spi([(v >> 2, (v >> 1) & 1, v & 1) for v in outputs[-len(stimulus):]])

    def test_bidirectional_backpressure(self):
        # Each block lasts 18 ticks. Third push retries at offsets 7..10,
        # then succeeds at 11. Fourth push and third pull coincide at 14.
        send = """
            SET 0 [1]
            IN 0 LSB
            PUSH
            IN 1 LSB
            PUSH
            IN 0 LSB
            PUSH
            SET 5
            IN 1 LSB
            PUSH
            SET 6 [2]
        """
        receive = "SET 7 [9]\n" + "".join(f"PULL\nOUT MSB {i}\n" for i in range(1, 5))
        swap = "IN {} LSB\nPUSH\nPULL\nOUT MSB 7\nJMP start"
        a = assemble("start:\n" + send + receive + swap.format(0))
        b = assemble("start:\n" + receive + send + swap.format(1))
        rng = Random(19)
        pins = [rng.randrange(256) for _ in range(41 * 50)]
        setup = load(a, b)
        for slow in range(4):
            with self.subTest(slow=slow):
                ref = Pair(a, b, idle_controls=(0, 2), slow=slow)
                rows = run_pair(setup + [(slow << 33) | RUN | p for p in pins])
                for tick, (p, actual) in enumerate(zip(pins, rows[len(setup):])):
                    ref.step(p)
                    expected = ((ref.a.controls << 5) | (ref.a.data << 4)
                                | (ref.b.controls << 1) | ref.b.data)
                    self.assertEqual(actual, expected, f"tick {tick}")

    def test_peer_fault_and_phase_restart(self):
        # B faults on its second instruction. Even when A is paused its
        # driven value must park on the fault edge. STOP always resets phase.
        setup = load(assemble("SET 3\nhold: JMP hold"), assemble("SET 7"))
        slow_a, both = 1 << 33, 3 << 33
        run = RUN | both
        vectors = [RUN | slow_a] * 2 + [both]
        expected = [0x6e, FAULT | IDLE, IDLE]
        for length in range(1, 8):
            vectors += [run] * length + [both]
            expected += [0x6e] * min(length, 6) + [FAULT | IDLE] * (length // 7) + [IDLE]
        self.assertEqual(run_pair(setup + vectors)[len(setup):], expected)

    def test_guard_discards_delayed_reply(self):
        # A sends one bit as a byte. B echoes it after a long delay. Abort
        # the zero request and select again with a one before B can answer.
        a = assemble("WAIT 0 1\nWAIT 0 0\nIN 1 LSB\nPUSH\nPULL\nOUT MSB 3\nhold: JMP hold")
        b = assemble("echo: PULL [80]\nPUSH\nJMP echo")
        setup = load(a, b)
        pins = [1] * 24 + [0] * 36 + [1] * 24 + [2] * 1100 + [1] * 24
        for slow in range(4):
            with self.subTest(slow=slow):
                ref = Pair(a, b, slow=slow, idle_controls=(0, 2), spi_guard=True)
                guard_run = RUN | (1 << 35) | slow << 33
                rows = run_pair(setup + [guard_run | p for p in pins])[len(setup):]
                for tick, (p, actual) in enumerate(zip(pins, rows)):
                    ref.step(p)
                    expected = (ref.a.controls << 5) | (ref.a.data << 4) | IDLE
                    self.assertEqual(actual, expected, f"tick {tick}")
                self.assertEqual(set(rows), {IDLE, 0x74})  # Only the new reply can drive.
                self.assertEqual(rows[-1], IDLE)
                self.assertFalse(ref.pending or ref.draining or ref.ab or ref.ba)

    def test_load_protection_fault_and_reset(self):
        a = assemble("SET 3\nJMP parked\nparked: JMP parked")
        b = assemble("SET 7")  # second fetch is deliberately missing
        setup = load(a, b)
        # A running write cannot patch B. Both outputs park on B's fault.
        vectors = [RUN | write(33, 0xa000), RUN, RUN, RUN, 0,
                   write(33, 0xa000), RUN, RUN, RUN, RESET, RUN]
        rows = run_pair(setup + vectors)[len(setup):]
        parked = FAULT | IDLE
        self.assertEqual(rows, [0x6e, parked, parked, parked, IDLE,
                                IDLE, 0x6e, 0x6e, 0x6e, IDLE, parked])

    def test_stop_with_full_fifo(self):
        # A blocks on the third push. Restart with B as a reader and A
        # parked. If even one byte survived, B would immediately change CS.
        setup = load(assemble("PUSH\nPUSH\nPUSH\nSET 7"),
                     assemble("hold: JMP hold"))
        patch = [write(0, 0xa000), write(32, 0x7000), write(33, 0x9000)]
        vectors = setup + [RUN] * 6 + patch + [RUN] * 6
        self.assertEqual(run_pair(vectors), [IDLE] * len(vectors))
