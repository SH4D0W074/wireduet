"""Private SPI+READY images for use with bridge.host.load or sequence."""

from pathlib import Path

from bridge.assembler import DEPTH, assemble
from bridge.host import SPEED_REG, SPI_GUARD_REG, speed_bits


def image(mode: str, *, system_mhz=60) -> dict[int, int]:
    """Keep A and the pin routes fixed. Select only the program for B."""
    programs = {"relay": "uart_relay.asm", "local": "exchange.asm"}
    if mode not in programs:
        raise ValueError(f"unknown peripheral mode {mode!r}")
    registers = {}
    for base, name in [(0, "spi_ready.asm"), (DEPTH, programs[mode])]:
        words = assemble(Path(__file__).with_name(name).read_text())
        registers.update(enumerate(words, base))
    # MISO = A.data, READY = A.control0, TX = B.data.
    registers.update(enumerate((0, 0, 0, 0x10, 0x11, 0x14, 0, 0), 0x40))
    registers[0x48] = 0       # Disable capture
    registers[0x49] = 0x07    # CRC seed 0, polynomial 0x07
    registers[SPEED_REG] = speed_bits(system_mhz)
    registers[SPI_GUARD_REG] = 1  # UIO0 CS_n, UIO3 MISO, UIO4 READY
    return registers
