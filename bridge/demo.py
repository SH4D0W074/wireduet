"""Run the UART-to-SPI programs against the original pin-level test."""

from pathlib import Path

from .assembler import DEPTH, assemble
from .contract import PAYLOAD, check_spi, stop_centre, uart_stimulus
from .model import Pair


PROGRAMS = Path(__file__).with_name("programs")


class Bridge:
    """Wire external RX to input 0 and engine B to CS_n, SCK and MOSI."""

    def __init__(self):
        rx = assemble((PROGRAMS / "uart_rx.asm").read_text())
        tx = assemble((PROGRAMS / "spi_tx.asm").read_text())
        self.pair = Pair(rx, tx, idle_controls=(0, 0b010))

    def step(self, rx: int, *, reset: bool = False) -> tuple[int, int, int]:
        if reset:
            self.pair.reset()
        else:
            self.pair.step(0xFE | rx)
        b = self.pair.b
        return (b.controls >> 1) & 1, b.controls & 1, b.data


def main():
    bridge = Bridge()
    trace = [bridge.step(rx) for rx in uart_stimulus()]
    check_spi(trace)
    a, b = bridge.pair.programs
    print(f"PASS  UART to SPI   |   RX {len(a)}/{DEPTH} words   |   TX {len(b)}/{DEPTH} words")
    print("Byte   Stop centre   CS fall   CS rise   Latency (ticks)")
    edges = [t for t in range(1, len(trace)) if trace[t - 1][0] != trace[t][0]]
    for i, (start, end) in enumerate(zip(edges[::2], edges[1::2])):
        centre = stop_centre(i)
        print(f"0x{PAYLOAD[i]:02X}   {centre:11}   {start:7}   {end:7}   {start - centre:15}")


if __name__ == "__main__":
    main()
