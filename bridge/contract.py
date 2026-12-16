"""Pin-level acceptance test for the first pair of programmable engines."""

CLOCK_HZ = 10_000_000
BAUD = 115_200
PAYLOAD = bytes.fromhex("96 00 FF 53")
IDLE_TICKS = 20
MAX_LATENCY = 32
FRAME_TICKS = 85


def uart_stimulus():
    """Return RX levels sampled at the chip clock, with no gaps between bytes."""
    bits = []
    for byte in PAYLOAD:
        bits.extend([0, *((byte >> i) & 1 for i in range(8)), 1])
    # Keep fractional bit timing across the entire burst, including byte boundaries.
    ticks = (len(bits) * CLOCK_HZ + BAUD - 1) // BAUD
    burst = [bits[t * BAUD // CLOCK_HZ] for t in range(ticks)]
    return [1] * IDLE_TICKS + burst + [1] * (MAX_LATENCY + FRAME_TICKS + IDLE_TICKS)


def stop_centre(index):
    """First sample at or after bit 9.5 of the indexed 8N1 frame."""
    numerator = (20 * index + 19) * CLOCK_HZ
    return IDLE_TICKS + (numerator + 2 * BAUD - 1) // (2 * BAUD)


def check_spi(samples):
    """Check a whole burst of (CS_n, SCK, MOSI) samples, one per chip tick."""
    if len(samples) != len(uart_stimulus()):
        raise AssertionError("Capture one SPI sample per UART stimulus tick")

    index = 0
    start = None
    for tick, (cs_n, sck, mosi) in enumerate(samples):
        if start is None:
            if cs_n == 1 and sck == 0:
                continue
            if cs_n != 0 or index >= len(PAYLOAD):
                raise AssertionError(f"tick {tick}: unexpected SPI activity")
            latency = tick - stop_centre(index)
            if not 0 <= latency <= MAX_LATENCY:
                raise AssertionError(f"byte {index}: CS_n latency {latency} ticks")
            start = tick

        offset = tick - start
        if offset == FRAME_TICKS:
            if (cs_n, sck) != (1, 0):
                raise AssertionError(f"tick {tick}: expected idle after byte {index}")
            index += 1
            start = None
            continue
        if (cs_n, sck) != (0, (offset // 5) % 2):
            raise AssertionError(f"tick {tick}: incorrect CS_n or SCK on byte {index}")
        if offset < 80:
            bit = 7 - offset // 10
            if mosi != (PAYLOAD[index] >> bit) & 1:
                raise AssertionError(f"tick {tick}: incorrect MOSI on byte {index}, bit {bit}")

    if index != len(PAYLOAD):
        raise AssertionError(f"expected {len(PAYLOAD)} complete SPI frames, got {index}")
