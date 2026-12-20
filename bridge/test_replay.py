"""Trace invariants, negative controls and comparisons with the package bench."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bridge.assembler import assemble
from bridge.contract import PAYLOAD
from bridge.host import image
from bridge.model import Pair
from bridge.replay import main, replay
from bridge.rtl_sim import HAS_ICARUS
from bridge.test_chip_rtl import Bench, TARGET, i2c_frames
from bridge.test_programs import uart_frames
from bridge.trace_capture import (AB, ADDRESS, BA, DATA, OE, PADS, PULSE, SCL,
                                  PairProbe, record)
from bridge.trace_codec import Event, Kind, Recorder, decode


def burst(payload=PAYLOAD):
    return [1] * 20 + list(uart_frames(payload)) + [1] * 4000


def outputs(blob):
    """Expand the post-edge samples exactly once per tick."""
    tick = 0
    pins = {}
    for event in decode(blob):
        while tick < event.tick:
            yield pins[PADS], pins[OE]
            tick += 1
        if event.kind == Kind.PIN:
            pins[event.source] = event.data


class FormatTests(unittest.TestCase):
    def test_wrap_with_simultaneous_events_and_idle_periods(self):
        recorder = Recorder()
        recorder.emit(65535, Kind.PUSH, AB, 0x80)
        recorder.emit(65536, Kind.PUSH, AB, 0xff)
        recorder.emit(65536, Kind.PULL, AB, 0x80)
        blob = recorder.finish(3 * 65536 + 7)
        self.assertEqual(blob.hex(" ", 4), "00000001 ffff4080 00001000 000040ff "
                         "00005080 00001000 00001000 0007a000")
        self.assertEqual([e.tick for e in decode(blob)], [0, 65535, 65536, 65536, 196615])
        with self.assertRaises(ValueError):
            recorder.finish(196616)

    def test_overflow_and_truncation_fail_closed(self):
        good = record(burst())
        count = len(good) // 4
        self.assertEqual(record(burst(), capacity=count), good)
        for capacity in (1, 2, count - 1):
            blob = record(burst(), capacity=capacity)
            self.assertEqual(len(blob), 4 * capacity)
            with self.assertRaisesRegex(ValueError, "overflow"):
                replay(blob)
        for invalid in (b"", good[:-1], good[:-4], good + good):
            with self.assertRaises(ValueError):
                replay(invalid)
        for empty in ([], [None, 1], [1, None]):
            with self.assertRaises(ValueError):
                record(empty)

    def test_changed_handshake_pin_or_timestamp_fails_replay(self):
        blob = record(burst())
        events = decode(blob)
        for kind, source, offset in ((Kind.PUSH, AB, 3), (Kind.PIN, OE, 3),
                                     (Kind.PIN, PADS, 3), (Kind.STOP, 0, 1)):
            word = next(i for i, e in enumerate(events) if (e.kind, e.source) == (kind, source))
            bad = bytearray(blob)
            bad[4 * word + offset] ^= 1
            with self.assertRaisesRegex(ValueError, "replay mismatch"):
                replay(bad)


class ProbeTests(unittest.TestCase):
    def test_stall_simultaneous_transfers_and_overflow_do_not_change_execution(self):
        # A PULL from full at 7 cannot give the third PUSH same-tick credit.
        # At 8 the reader sees the old head and the writer appends a new byte.
        send = assemble("LDI 1\nPUSH\nLDI 2\nPUSH\nLDI 3\nPUSH\nend: JMP end")
        read = assemble("SET 0 [6]\nPULL\nPULL\nPULL\nend: JMP end")
        for a, b, direction in ((send, read, AB), (read, send, BA)):
            ref = Pair(a, b)
            full, limited = Recorder(), Recorder(2)
            probes = [PairProbe(Pair(a, b), r) for r in (full, limited)]
            for tick in range(12):
                ref.step(255)
                for probe in probes:
                    probe.step(tick, 255)
                    self.assertEqual(vars(probe.pair), vars(ref))
            events = decode(full.finish(12))[1:-1]
            simultaneous = [(8, Kind.PUSH, 3), (8, Kind.PULL, 2)]
            if direction == BA:
                simultaneous.reverse()  # A's event is serialized first.
            self.assertEqual([(e.tick, e.kind, e.data) for e in events], [
                (1, Kind.PUSH, 1), (3, Kind.PUSH, 2), (5, Kind.BLOCK, 3),
                (7, Kind.PULL, 1), *simultaneous, (9, Kind.PULL, 3)])
            self.assertEqual({e.source for e in events}, {direction})
            self.assertTrue(limited.overflow)

    def test_empty_has_no_bypass_and_fault_cancels_other_issue(self):
        for reader, expected in (("PULL\nPULL", [Kind.PUSH, Kind.PUSH, Kind.PULL]),
                                 ("SET 0", [Kind.PUSH, Kind.FAULT])):
            pair = Pair(assemble("PUSH\nPUSH"), assemble(reader))
            recorder = Recorder()
            probe = PairProbe(pair, recorder)
            for tick in range(2):
                probe.step(tick, 255)
            events = decode(recorder.finish(2))[1:-1]
            self.assertEqual([e.kind for e in events], expected)
            if pair.fault:
                self.assertFalse(pair.ab)
                self.assertEqual(events[-1], Event(1, Kind.FAULT, 2, 0))


class ReplayTests(unittest.TestCase):
    def test_cli_round_trip_and_translation_exit_status(self):
        with TemporaryDirectory() as work, redirect_stdout(StringIO()) as out:
            path = str(Path(work) / "burst.trace")
            self.assertEqual(main(["record", path]), 0)
            self.assertEqual(main(["verify", path]), 0)
            self.assertEqual(main(["record", path, "--stretch", "1600"]), 0)
            self.assertEqual(main(["dump", path]), 0)
            self.assertIn("2586  TX_DROP", out.getvalue())
            self.assertEqual(main(["verify", path]), 1)
            self.assertIn("UART FF lost at tick 2586", out.getvalue())

    def test_all_bytes_across_counter_wrap(self):
        payload = bytes(range(256))
        report, = replay(record(burst(payload)))
        self.assertEqual(list(report.errors()), [])
        self.assertEqual(bytes(b for _, b in report.uart), payload)
        self.assertEqual(bytes(tx.wire for tx in report.transfers), payload)
        self.assertGreater(report.transfers[-1].stop.tick, 3 * 65536)

    def test_faithful_replay_can_still_be_a_bad_translation(self):
        # Negative control using the original blocking receiver.
        def blocking(source):
            return assemble(source.replace("PUSHNB", "PUSH"))

        with patch("bridge.trace_capture.assemble", blocking):
            report, = replay(record(burst(), stretch=1600))
        self.assertIsNone(report.fault)
        self.assertEqual(bytes(b for _, b in report.uart), PAYLOAD)
        tx = report.transfers
        self.assertEqual(bytes(t.wire for t in tx), bytes.fromhex("96 00 FF EA"))
        self.assertEqual((tx[2].block.tick, tx[0].pull.tick, tx[2].push.tick), (2586, 2716, 2717))
        self.assertEqual((tx[-1].push.data, tx[-1].pull.data), (0xea, 0xea))
        self.assertEqual(list(report.errors()), ["frame 4 UART 53 differs from PUSH EA at tick 3714"])

    def test_one_tick_stretch_boundary(self):
        for stretch in (1469, 1470, 1600):
            report, = replay(record(burst(), stretch=stretch))
            self.assertEqual(bytes(b for _, b in report.uart), PAYLOAD)
            tx = report.transfers
            if stretch == 1469:
                self.assertEqual(bytes(t.wire for t in tx), PAYLOAD)
                self.assertEqual(list(report.errors()), [])
                continue
            if stretch == 1470:
                self.assertEqual(tx[0].pull.tick, tx[2].tx_drop.tick)
            self.assertEqual(tx[2].tx_drop, Event(2586, Kind.TX_DROP, AB, 0xff))
            self.assertFalse(any((tx[2].block, tx[2].push, tx[2].pull, tx[2].stop)))
            self.assertEqual([t.wire for t in tx], [0x96, 0, None, 0x53])
            self.assertEqual(list(report.errors()),
                             ["frame 3 UART FF lost at tick 2586, FIFO full (offered FF)"])

    def test_address_and_data_rejection_then_recovery(self):
        blob = record(burst(), nack={(0, ADDRESS), (1, DATA)})
        report, = replay(blob)
        self.assertFalse(list(report.errors()))
        addr, data, good, _ = report.transfers
        self.assertEqual(addr.nack.source, ADDRESS)
        self.assertIsNone(addr.wire)
        self.assertEqual(addr.drop, Event(addr.pull.tick, Kind.DROP, AB, 0x96))
        self.assertEqual(data.nack.source, DATA)
        self.assertEqual(data.wire, 0)
        self.assertIsNone(data.drop)
        self.assertIsNone(good.nack)
        self.assertEqual(good.wire, 0xff)
        pulses = [bool(pads & oe & PULSE) for pads, oe in outputs(blob)]
        for tx in (addr, data):
            self.assertEqual(sum(pulses[tx.nack.tick:tx.stop.tick]), 10)
        self.assertEqual(sum(pulses), 20)

    def test_interrupted_rejection_is_not_a_drop(self):
        report, = replay(record(burst()[:1110], nack={(0, ADDRESS)}))
        tx, = report.transfers
        self.assertEqual(tx.nack.source, ADDRESS)
        self.assertIsNone(tx.drop)
        self.assertIsNone(tx.pull)
        self.assertTrue(list(report.errors()))

    def test_timeout_release_and_restart(self):
        blob = record(burst() + [None] + burst(), stretch=3000)
        failed, recovered = replay(blob)
        self.assertEqual(failed.fault, Event(2898, Kind.FAULT, 2, 2))
        self.assertTrue(list(failed.errors()))
        self.assertFalse(any(t.stop for t in failed.transfers))
        self.assertEqual(list(outputs(blob))[failed.fault.tick][1], 0)
        self.assertEqual(list(recovered.errors()), [])
        self.assertEqual(bytes(t.wire for t in recovered.transfers), PAYLOAD)

    @unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
    def test_package_pins_match_every_tick_including_full_queue(self):
        for stretch in (0, 1600):
            bus = Bench()
            bus.target = TARGET
            log = bus.program(image("uart-i2c", system_mhz=bus.system_mhz))
            levels = burst()
            stream = bus.uart(levels)
            if stretch:
                fall = stream.start + 882
                for tick in range(fall + 1, fall + 16 + stretch):
                    bus.steps[tick] &= ~SCL
            bus.run()
            # START commit through the host's status read precedes the burst.
            first = log[-2][1][-1] + 9
            blob = record([1] * (stream.start - first) + levels, stretch=stretch)
            rows = bus.trace[first:stream.stop]
            self.assertEqual(list(outputs(blob)), [(v & 255, v >> 24) for v in rows])
            report, = replay(blob)
            actual = bytes(int(bits[9:17], 2) for bits in i2c_frames(rows))
            self.assertEqual(bytes(t.wire for t in report.transfers if not t.tx_drop), actual)
            self.assertEqual(actual, bytes.fromhex("96 00 53") if stretch else PAYLOAD)
