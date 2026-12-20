"""A/B acceptance and deliberate faults, using package pins alone."""

import os
import random
import unittest

from bridge.assembler import DEPTH, assemble
from bridge.host import Cmd, Status
from bridge.programs.peripheral import image
from bridge.rtl_sim import HAS_ICARUS
from bridge.test_chip_rtl import EXPECT_CRC, IDLE
from bridge.tests.peripheral.bench import (
    BYTE_TICKS, CS_N, HALF_BIT, MISO, READY, REPLY_GAP, RX, SCK, TX, PeripheralBench, compare_pins,
)


CRC = Status.CRC_PRESENT if EXPECT_CRC else 0
RUNNING = Status.RUNNING | Status.RUN_REQUESTED | CRC
FAULT = Status.FAULT | Status.RUN_REQUESTED | CRC


class ImageTests(unittest.TestCase):
    def test_only_engine_b_changes(self):
        relay, local = image("relay"), image("local")
        for regs, size in [(relay, 18), (local, 8)]:
            self.assertEqual({a for a in regs if a < DEPTH}, set(range(22)))
            self.assertEqual({a - DEPTH for a in regs if DEPTH <= a < 2 * DEPTH},
                             set(range(size)))
        self.assertEqual({k: v for k, v in relay.items() if not DEPTH <= k < 2 * DEPTH},
                         {k: v for k, v in local.items() if not DEPTH <= k < 2 * DEPTH})


@unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
class PeripheralTests(unittest.TestCase):
    def check_reply(self, bus, fall, expected, *, skew=0):
        # Same response clocks even for a one-tick mutation. Check data first so
        # the timing test demonstrates that a byte-only comparison would pass.
        start = fall + REPLY_GAP + bus.extra_ticks
        end = start + BYTE_TICKS
        value = bus.read_reply(fall)
        if value != expected:
            self.fail(f"reply at tick {start}: expected {expected:#04x}, got {value:#04x}")

        ready = fall + 1810 + bus.extra_ticks + skew
        idle_oe = READY | (TX if bus.mode == "relay" else 0)
        # Include the command and final idle gap, and check every OE, even
        # for pins whose external idle level could hide an unintended drive.
        for first, last, oe, level in [
            (fall - BYTE_TICKS, ready - 2, idle_oe, 0),
            (ready - 2, ready, idle_oe | MISO, 0),
            (ready, end + 4, idle_oe | MISO, READY),
            (end + 4, end + 2 * HALF_BIT, idle_oe, 0),
        ]:
            self.assertEqual({(r >> 24, r & READY) for r in bus.trace[first:last]},
                             {(oe, level)}, f"OE/READY at ticks {first}..{last - 1}")

    def burst(self, mode, commands, *, patch=None, skew=0, extra_ticks=0):
        bus = PeripheralBench(mode, patch=patch, extra_ticks=extra_ticks)
        falls = [bus.exchange(command) for command in commands]
        bus.run()
        self.assertEqual(bus.status, RUNNING)
        self.assertEqual({v >> 8 for v in bus.steps[bus.idle.start:bus.end]}, {IDLE >> 8})
        self.assertEqual({r >> 8 & 0xff for r in bus.trace[bus.idle.start:bus.end]}, {2})
        idle_oe = READY | (TX if mode == "relay" else 0)
        self.assertEqual({(r >> 24, r & 0x7f) for r in bus.trace[bus.idle]},
                         {(idle_oe, CS_N | TX | RX)})

        previous = 0xa5
        for command, fall in zip(commands, falls):
            self.check_reply(bus, fall, previous, skew=skew)
            previous = command
            stop = fall + REPLY_GAP + extra_ticks + BYTE_TICKS + 2 * HALF_BIT
            rows = bus.trace[fall - BYTE_TICKS:stop]
            if mode == "relay":
                # Check all transmitted bits, including the final probe.
                start = BYTE_TICKS + 6
                bits = [0, *((command >> i) & 1 for i in range(8)), 1]
                frame = [bit * TX for bit in bits for _ in range(87)]
                expected = [TX] * start + frame + [TX] * (len(rows) - start - len(frame))
                self.assertEqual([r & TX for r in rows], expected)
            else:
                self.assertEqual({r & (TX | RX) for r in rows}, {TX | RX})
        return bus.controller_trace()

    def test_relay_matches_local(self):
        if os.environ.get("BRIDGE_CHIP"):
            commands = bytes.fromhex("00 96 ff 53 a5 37 3c 78")
        else:
            commands = list(range(256))
            random.Random(20261216).shuffle(commands)
            commands.append(commands[0])  # Read back the final stored byte.
        relay = self.burst("relay", commands)
        local = self.burst("local", commands)
        self.assertEqual(len(relay), len(commands) * 2185)
        compare_pins(relay, local)

    def test_wrong_seed_changes_first_reply(self):
        wrong = {DEPTH: assemble("LDI 0xa4")[0]}
        with self.assertRaisesRegex(AssertionError, "expected 0xa5, got 0xa4"):
            self.burst("local", [0x96], patch=wrong)

    def test_one_tick_skew_preserves_bytes_but_breaks_timing(self):
        commands = [0x96, 0x53]
        relay = self.burst("relay", commands)
        late = {DEPTH + 2: assemble("COUNT 7 [7]")[0]}
        local = self.burst("local", commands, patch=late, skew=1)
        with self.assertRaisesRegex(AssertionError, "controller tick"):
            compare_pins(relay, local)
        self.assertEqual(sum(a != b for a, b in zip(relay, local)), 2 * len(commands))

    def test_peer_stores_what_it_hears(self):
        # Reverse B's transmit order. Even though SPI sent 0x96, a real
        # LSB-first receiver observes 0x69 and returns it on the next request.
        reverse = {DEPTH + 4: assemble("OUT MSB 0 [85]")[0]}
        bus = PeripheralBench("relay", patch=reverse)
        first, second = bus.exchange(0x96), bus.exchange(0x53)
        bus.run()
        self.assertEqual(bus.status, RUNNING)
        self.check_reply(bus, first, 0xa5)
        self.check_reply(bus, second, 0x69)

    def test_pull_still_waits_at_last_valid_uart_start(self):
        # Start at +4883, sampled by B two ticks later on its 4095th WAIT.
        # A has already spent more than 4095 ticks blocked on PULL.
        self.burst("relay", [0x96, 0x53], extra_ticks=3907)

    def check_timeout(self, bus, tick, engine):
        self.assertEqual(bus.status, FAULT | engine)
        self.assertEqual({r >> 8 & 0xff for r in bus.trace[bus.idle.start:tick]}, {2})
        self.assertEqual({(r >> 24, r >> 8 & 0xff) for r in bus.trace[tick:bus.end]},
                         {(0, 0x0c)})  # All pins released, fault and timeout asserted

    def test_one_tick_too_late_or_missing_uart_reply(self):
        for delay in (3908, -1):
            with self.subTest(extra_ticks=delay):
                bus = PeripheralBench("relay", extra_ticks=delay)
                bus.shift(0x96)
                gap = bus.hold(6000, 0)  # Include the entire late UART frame
                bus.run()
                self.check_timeout(bus, gap.start + 4885, Status.TIMEOUT_B)
                self.assertFalse(any(r & READY or (r >> 24) & MISO for r in bus.trace[gap]))
                self.assertEqual(any(not r & RX for r in bus.trace[gap]), delay >= 0)

    def test_deselect_during_pull_discards_reply_but_advances_state(self):
        for mode in ("relay", "local"):
            with self.subTest(mode=mode):
                bus = PeripheralBench(mode)
                bus.shift(0x96)
                bus.hold(10, 0)
                deselected = bus.hold(2000, CS_N)
                second = bus.exchange(0x53)
                bus.run()
                self.assertEqual(bus.status, RUNNING)
                self.assertFalse(any(r & READY or (r >> 24) & MISO
                                     for r in bus.trace[deselected]))
                self.check_reply(bus, second, 0x96)

    def check_released(self, bus, interval):
        # Check output enables as well as the sampled levels. The external
        # controller drives zero on an undriven READY in these intervals.
        self.assertEqual({((row >> 24) & (READY | MISO), row & READY, (row >> 8) & 0xff)
                          for row in bus.trace[interval]}, {(READY, 0, 2)})

    def test_early_reselect_requires_another_command(self):
        # The old reply arrives while CS is low again, without a fresh SCK.
        for mode in ("relay", "local"):
            with self.subTest(mode=mode):
                bus = PeripheralBench(mode)
                bus.shift(0x96)
                bus.hold(10, 0)
                abort = bus.hold(10, CS_N)
                reselected = bus.hold(2000, 0)
                bus.hold(10, CS_N)
                fresh = bus.exchange(0x53)
                bus.run()
                self.assertEqual(bus.status, RUNNING)
                self.check_released(bus, abort)
                self.check_released(bus, reselected)
                self.check_reply(bus, fresh, 0x96)

    def test_new_request_during_old_reply(self):
        for mhz in (10, 60):
            for mode in ("relay", "local"):
                with self.subTest(mode=mode, system_mhz=mhz):
                    bus = PeripheralBench(mode, system_mhz=mhz)
                    bus.shift(0x96)
                    bus.hold(bus.half_bit, 0)
                    abort = bus.hold(bus.half_bit, CS_N)
                    bus.shift(0x53)
                    # Allow both operations to finish. The first reply
                    # (A5) must never be presented as the reply to 53.
                    pending = bus.hold(2 * bus.reply_gap, 0)
                    bus.response()
                    probe = bus.exchange(0x3c)
                    bus.run()
                    self.assertEqual(bus.status, RUNNING)
                    self.check_released(bus, slice(abort.start, pending.start + 1750 * bus.divider))
                    ready = [bool(row & READY) for row in bus.trace[pending]]
                    self.assertTrue(ready[-1])
                    self.assertFalse(any(not level for level in ready[ready.index(True):]))
                    self.assertEqual(bus.read_response(pending.stop), 0x96)
                    self.assertEqual(bus.read_reply(probe), 0x53)

    def test_sck_stopped_and_deselected_recovers_without_host(self):
        for mhz in (10, 60):
            for mode in ("relay", "local"):
                with self.subTest(mode=mode, system_mhz=mhz):
                    bus = PeripheralBench(mode, system_mhz=mhz)
                    # Cancel a partial command, a reply just after READY,
                    # and a partial reply with SCK stuck high. Stay
                    # deselected beyond the ordinary 4095-tick timeout.
                    checks = []
                    for stage in ("command", "ready", "response"):
                        if stage == "command":
                            bus.shift(0x96, 3)
                        else:
                            bus.shift(0x96)
                            bus.hold(bus.reply_gap, 0)
                            if stage == "response":
                                bus.shift(0, 3)
                        pins = CS_N if stage == "ready" else CS_N | SCK
                        abort = bus.hold(4300 * bus.divider, pins)
                        bus.hold(bus.half_bit, CS_N)
                        checks.append((stage, abort, bus.exchange(0x53)))
                    bus.run()
                    self.assertEqual(bus.status, RUNNING)
                    for stage, abort, fresh in checks:
                        active = stage != "command"
                        before = bus.trace[abort.start - 1]
                        self.assertEqual(bool(before & READY), active)
                        self.assertEqual(bool((before >> 24) & MISO), active)
                        self.check_released(bus, abort)
                        self.assertEqual(bus.read_reply(fresh), 0x96 if active else 0xa5)

    def test_abort_at_reply_handoff(self):
        # Sweep across the B PUSH, A PULL, output enable and READY edges.
        # The next request must receive exactly the most recent command.
        bus = PeripheralBench("local")
        checks = []
        for offset in range(1802, 1811):
            bus.shift(offset & 255)
            bus.hold(offset, 0)
            abort = bus.hold(10, CS_N)
            checks.append((offset, abort, bus.exchange(0x53)))
        bus.run()
        self.assertEqual(bus.status, RUNNING)
        for offset, abort, fresh in checks:
            with self.subTest(offset=offset):
                self.check_released(bus, abort)
                self.check_reply(bus, fresh, offset & 255)

    def test_selected_with_clock_stopped_times_out_on_a(self):
        for mode in ("relay", "local"):
            for bits in (3, 8):
                with self.subTest(mode=mode, command_bits=bits):
                    bus = PeripheralBench(mode)
                    bus.shift(0x96, bits)
                    # A stalled, still-selected frame must retain its timeout.
                    fall = bus.hold(6000, 0).start
                    bus.run()
                    fault = fall + (4098 if bits == 3 else 5905)
                    self.check_timeout(bus, fault, Status.TIMEOUT_A)

    def test_stop_start_recovers_local_after_abort(self):
        bus = PeripheralBench("local")
        bus.shift(0x96)
        bus.hold(1820, 0)
        bus.hold(4300, CS_N)
        after_abort = bus.command(Cmd.STATUS)
        bus.command(Cmd.STOP)
        stopped = bus.command(Cmd.STATUS)
        bus.command(Cmd.START)
        bus.hold(20, CS_N)
        fall = bus.exchange(0x53)
        bus.run()
        self.assertEqual(bus.read(after_abort), RUNNING)
        self.assertEqual(bus.read(stopped), CRC)
        self.assertEqual(bus.status, RUNNING)
        self.check_reply(bus, fall, 0xa5)
