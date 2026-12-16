"""Self-tests with synthetic pin traces. These do not run RTL."""

import unittest

from bridge.contract import PAYLOAD, check_spi, stop_centre, uart_stimulus


def example_trace(delay=10):
    samples = [(1, 0, 0)] * len(uart_stimulus())
    for n, byte in enumerate(PAYLOAD):
        frame = []
        for bit in f"{byte:08b}":
            frame.extend([(0, 0, int(bit))] * 5)
            frame.extend([(0, 1, int(bit))] * 5)
        frame.extend([(0, 0, 0)] * 5)
        start = stop_centre(n) + delay
        samples[start:start + len(frame)] = frame
    return samples


class BridgeContract(unittest.TestCase):
    def test_uart_centres(self):
        rx = uart_stimulus()
        for n, byte in enumerate(PAYLOAD):
            centres = [20 + round((10 * n + bit + 0.5) * 10_000_000 / 115_200)
                       for bit in range(10)]
            self.assertEqual([rx[t] for t in centres],
                             [0] + [int(b) for b in f"{byte:08b}"[::-1]] + [1])

    def test_accept_latency_limits(self):
        for delay in (0, 32):
            check_spi(example_trace(delay))

    def test_reject_early_or_late(self):
        for delay in (-1, 33):
            with self.assertRaisesRegex(AssertionError, "latency"):
                check_spi(example_trace(delay))

    def test_reject_uart_bit_order_on_spi(self):
        trace = example_trace()
        start = stop_centre(0) + 10
        for i, bit in enumerate("01101001"):
            for tick in range(start + i * 10, start + (i + 1) * 10):
                cs_n, sck, _ = trace[tick]
                trace[tick] = (cs_n, sck, int(bit))
        with self.assertRaisesRegex(AssertionError, "MOSI"):
            check_spi(trace)

    def test_reject_pin_faults(self):
        first_rise = stop_centre(0) + 15
        for pin in range(3):
            with self.subTest(pin=pin):
                trace = example_trace()
                sample = list(trace[first_rise])
                sample[pin] ^= 1
                trace[first_rise] = tuple(sample)
                with self.assertRaises(AssertionError):
                    check_spi(trace)

    def test_reject_missing_or_extra_transaction(self):
        trace = example_trace()
        trace[-10] = (0, 0, 0)
        with self.assertRaisesRegex(AssertionError, "unexpected"):
            check_spi(trace)
        last = stop_centre(3)
        trace[last:] = [(1, 0, 0)] * (len(trace) - last)
        with self.assertRaisesRegex(AssertionError, "got 3"):
            check_spi(trace)
