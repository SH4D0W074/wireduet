"""Exercise the loaded programs using only RX, reset and the three SPI pins."""

import unittest
from itertools import chain, repeat

from bridge.contract import BAUD, CLOCK_HZ, check_spi, stop_centre, uart_stimulus
from bridge.demo import Bridge


def uart_frames(payload, stop=1, *, phase=0, clock_hz=CLOCK_HZ, baud=BAUD):
    """Drive continuous 8N1, carrying the fractional bit phase across frames."""
    for byte in payload:
        data = [(byte >> i) & 1 for i in range(8)]
        for level in [0, *data, stop]:
            while phase < clock_hz:
                yield level
                phase += baud
            phase -= clock_hz


class BridgePrograms(unittest.TestCase):
    def test_acceptance_and_latency(self):
        bridge = Bridge()
        trace = [bridge.step(rx) for rx in uart_stimulus()]
        check_spi(trace)

        starts = [t for t in range(1, len(trace))
                  if trace[t - 1][0] == 1 and trace[t][0] == 0]
        latency = [t - stop_centre(i) for i, t in enumerate(starts)]
        self.assertEqual(latency, [7, 8, 8, 8])

    def test_all_bytes_back_to_back(self):
        bridge = Bridge()
        received = []
        prev_cs, prev_sck = 1, 0
        value = count = 0
        # Decode on rising SCK edges, with no assumption about when CS_n falls.
        burst = chain(repeat(1, 20), uart_frames(range(256)), repeat(1, 1000))
        for rx in burst:
            cs, sck, mosi = bridge.step(rx)
            if cs:
                self.assertEqual(sck, 0)
                if not prev_cs:
                    self.assertEqual(count, 8)
                    received.append(value)
                    value = count = 0
            elif sck and not prev_sck:
                value = (value << 1) | mosi
                count += 1
            prev_cs, prev_sck = cs, sck
        self.assertEqual(prev_cs, 1)
        self.assertEqual(received, list(range(256)))

    def assert_idle_then_recover(self, bridge, disturbance):
        # Leave time for a spurious frame to complete before the valid burst.
        for rx in chain(disturbance, repeat(1, 1000)):
            self.assertEqual(bridge.step(rx)[:2], (1, 0))
        check_spi([bridge.step(rx) for rx in uart_stimulus()])

    def test_short_start_pulse(self):
        pulse = chain(repeat(1, 20), repeat(0, 25))
        self.assert_idle_then_recover(Bridge(), pulse)

    def test_bad_stop_and_held_low(self):
        # Keep RX low for two more frame times. Re-arming before RX goes
        # high could turn the end of the break into an extra byte.
        broken = chain(repeat(1, 20), uart_frames([0xFF], stop=0), repeat(0, 1800))
        self.assert_idle_then_recover(Bridge(), broken)

    def test_reset_interrupts_spi(self):
        bridge = Bridge()
        for rx in uart_stimulus():
            if bridge.step(rx)[:2] == (0, 1):
                break
        else:
            self.fail("SPI clock never rose while selected")
        self.assertEqual(bridge.step(1, reset=True)[:2], (1, 0))
        self.assert_idle_then_recover(bridge, ())
