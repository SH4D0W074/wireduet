"""Pin-level checks for the synchronous mode-0 host port."""

import unittest

from bridge.rtl_sim import HAS_ICARUS, simulate


RESET = 1 << 19
IDLE = 1 << 18
SCK = 1 << 17
MOSI = 1 << 16


def frame(word, width=32, low=5, high=5):
    """Send width bits, then hold selected for five clocks and deselect for five."""
    samples = []
    for i in reversed(range(width)):
        data = MOSI if word & (1 << i) else 0
        samples.extend([data] * low)
        samples.extend([data | SCK] * high)
    return samples + [0] * 5 + [IDLE] * 5


def run_spi(vectors):
    text = "".join(f"{v:05x}\n" for v in vectors)
    rows = simulate("spi_tb", ["../src/bridge_spi.v", "tb/spi_tb.v"], text)
    if len(rows) != len(vectors):
        raise AssertionError("Expected one observation per system tick")
    samples = [int(row, 16) for row in rows]
    miso = [v >> 33 for v in samples]
    writes = [(i, v & 0xffffffff) for i, v in enumerate(samples) if v & (1 << 32)]
    return miso, writes


@unittest.skipUnless(HAS_ICARUS, "requires Icarus Verilog")
class SpiRTLTests(unittest.TestCase):
    def test_back_to_back_frames_and_read_snapshot(self):
        vectors = [RESET] + [IDLE] * 5
        expected = [0] * len(vectors)
        commits = []
        for word, low, high in [(0xD24B3C96, 5, 5), (0, 8, 5), (0xffffffff, 5, 9)]:
            period = low + high
            packet = frame(word, low=low, high=high)
            # The testbench XORs the header with a mask that changes for only
            # the synchronised 16th falling edge. All 16 bits must come from it.
            snapshot = 16 * period + 2
            packet[snapshot] |= 0x9a57
            reply = (word >> 16) ^ 0x9a57
            waveform = [0] * len(packet)
            for bit in range(16):
                start = snapshot + bit * period
                waveform[start:start + period] = [(reply >> (15 - bit)) & 1] * period
            expected.extend(waveform)
            vectors.extend(packet)
            commits.append((len(vectors) - 5 + 2, word))
        miso, actual = run_spi(vectors)
        self.assertEqual(actual, commits)
        self.assertEqual(miso, expected)

    def test_reject_wrong_lengths_even_after_counter_wrap(self):
        vectors = [RESET] + [IDLE] * 5
        for width in (0, 1, 15, 16, 17, 31, 33, 64, 96, 160, 288):
            vectors.extend(frame((1 << width) - 1, width))
        vectors.extend(frame(0x0F1255AA))
        miso, actual = run_spi(vectors)
        self.assertEqual(actual, [(len(vectors) - 3, 0x0F1255AA)])
        self.assertFalse(any(value for value, v in zip(miso, vectors) if v & IDLE))

    def test_reset_while_selected_requires_fresh_selection(self):
        vectors = [RESET] + frame(0xFFFFFFFF)  # selected before enable
        initial_end = len(vectors)
        vectors.extend(frame(0xFFFF0000)[:180])  # reset mid-reply with CS still low
        abort = len(vectors)
        vectors.extend([RESET] + frame(0x12345678))
        ignored_end = len(vectors)
        # Reset also cancels a pending commit at the consuming edge.
        pending = frame(0xFFFFABCD)
        pending[-3] |= RESET
        vectors.extend(pending)
        vectors.extend(frame(0x87654321))
        miso, actual = run_spi(vectors)
        self.assertEqual(actual, [(len(vectors) - 3, 0x87654321)])
        self.assertFalse(any(miso[:initial_end]))
        self.assertEqual(miso[abort - 1], 1)
        self.assertFalse(any(miso[abort:ignored_end]))
