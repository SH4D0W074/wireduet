"""Build host SPI frames offline or use load() with a board-specific transport.

Transfer one four-byte frame per CS assertion, mode 0, MSB first. Allow at
least five chip clocks for each SCK phase, CS setup, hold and inactive time,
including the initial idle interval after reset. The transport owns timing.
"""

import argparse
from enum import IntEnum, IntFlag
from pathlib import Path

from .assembler import DEPTH, assemble


class Cmd(IntEnum):
    WRITE = 1
    READ = 2
    START = 3
    STOP = 4
    STATUS = 5
    CLEAR = 6
    ERASE = 7


class Status(IntFlag):
    RUNNING = 1 << 0
    FAULT = 1 << 1
    TIMEOUT_A = 1 << 2
    TIMEOUT_B = 1 << 3
    CAPTURE_VALID = 1 << 4
    OVERRUN = 1 << 5
    CAPTURE_LEVEL = 1 << 6
    CRC_PRESENT = 1 << 7
    COMMAND_ERROR = 1 << 8
    RUN_REQUESTED = 1 << 9
    TX_DROP_A = 1 << 10
    TX_DROP_B = 1 << 11


PROGRAMS = Path(__file__).with_name("programs")
PRESETS = {"uart-spi": "spi_tx.asm", "uart-i2c": "i2c_tx.asm"}
SPEED_REG = 0x4D
SPI_GUARD_REG = 0x4E
RECEIVERS = {
    # Engine A MHz, baud, per-frame grant
    (10, 115_200, False): "uart_rx.asm",
    (10, 115_200, True): "uart_rx_grant.asm",
    (60, 115_200, False): "uart_rx_60mhz.asm",
    (60, 1_000_000, False): "uart_rx_60mhz_1m.asm",
}


def frame(cmd, addr=0, data=0) -> bytes:
    """Encode one request. Only WRITE carries data."""
    cmd = Cmd(cmd)
    if not 0 <= addr <= SPI_GUARD_REG or not 0 <= data <= 0xFFFF:
        raise ValueError("register address or data out of range")
    if cmd == Cmd.WRITE:
        if 0x4A <= addr <= 0x4C:
            raise ValueError("read-only register")
        if ((0x40 <= addr <= 0x48 and data > 0x1F)
                or (addr == SPEED_REG and data > 3)
                or (addr == SPI_GUARD_REG and data > 1)):
            raise ValueError("reserved configuration bits")
    elif data or (cmd != Cmd.READ and addr):
        raise ValueError(f"unexpected operands for {cmd.name}")
    return bytes((cmd, addr)) + data.to_bytes(2, "big")


def speed_bits(system_mhz=60, a_mhz=10, b_mhz=10) -> int:
    """Encode the engine enables for a board already supplying system_mhz."""
    if system_mhz not in (10, 60):
        raise ValueError("system clock must be 10 or 60 MHz")
    if a_mhz not in (10, system_mhz) or b_mhz not in (10, system_mhz):
        raise ValueError(f"engine rates must be 10 or 60 MHz and cannot exceed {system_mhz} MHz")
    return int(a_mhz != system_mhz) | (int(b_mhz != system_mhz) << 1)


def image(preset="uart-spi", *, grant=False, system_mhz=60, a_mhz=10, b_mhz=10,
          baud=115_200) -> dict[int, int]:
    """Assemble both programs and configure GPIOs and engine rates in MHz."""
    if preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}")
    slow = speed_bits(system_mhz, a_mhz, b_mhz)
    if preset == "uart-i2c" and (b_mhz != 10 or baud != 115_200):
        raise ValueError("uart-i2c requires B at 10 MHz and UART at 115200 baud")
    if grant and a_mhz != 10:
        raise ValueError("per-frame grant requires A at 10 MHz")
    receiver = RECEIVERS.get((a_mhz, baud, grant))
    if receiver is None:
        raise ValueError("use 115200 baud, or 1000000 baud with A at 60 MHz")
    registers = dict(enumerate(assemble((PROGRAMS / receiver).read_text())))
    tx = assemble((PROGRAMS / PRESETS[preset]).read_text())
    if preset == "uart-i2c" and slow & 2:
        # On /6, the full-rate synchronizer returns SCL high on the next
        # engine tick instead of the third. Keep the data, ACK and STOP
        # high intervals unchanged, without moving the first WAIT sample.
        delays = dict(zip(assemble("WAIT 2 1 [5]\nWAIT 2 1 [8]"),
                          assemble("WAIT 2 1 [7]\nWAIT 2 1 [10]")))
        tx = tuple(delays.get(word, word) for word in tx)
    registers.update(enumerate(tx, DEPTH))
    # GPIO0 is RX. GPIO1..3 carry B.data, B.control0 and B.control1.
    od = 0x08 if preset == "uart-i2c" else 0
    # Optional UIO4 = A.data, one launch per grant.
    routes = (0, 0x14 | od, 0x15 | od, 0x16, 0x10 if grant else 0, 0, 0, 0)
    registers.update(enumerate(routes, 0x40))
    registers[0x48] = 0       # Capture disabled
    registers[0x49] = 0x07    # CRC seed 0, polynomial 0x07
    registers[SPEED_REG] = slow  # STOP and ERASE retain the previous selection.
    registers[SPI_GUARD_REG] = 0  # Pin 0 carries UART RX in these presets.
    return registers


def sequence(registers):
    """Validate before emitting any requests. Call load() to check replies."""
    if 0 not in registers or DEPTH not in registers:
        raise ValueError("both programs need an entry point")
    writes = [frame(Cmd.WRITE, a, word) for a, word in registers.items()]
    yield frame(Cmd.STOP)
    yield frame(Cmd.CLEAR)
    yield frame(Cmd.ERASE)
    yield from writes
    for addr in registers:
        yield frame(Cmd.READ, addr)
    yield frame(Cmd.STATUS)
    yield frame(Cmd.START)
    yield frame(Cmd.STATUS)


def load(transfer, registers) -> Status:
    """Call transfer(request) for each frame. Expect four same-frame reply bytes."""
    registers = dict(registers)
    expected_run = Status(0)
    for request in sequence(registers):
        cmd, addr = request[:2]
        reply = bytes(transfer(request))
        if len(reply) != 4 or reply[:2] != b"\x00\x00":
            raise OSError("invalid four-byte SPI reply")
        value = int.from_bytes(reply[2:], "big")
        if cmd == Cmd.READ and value != registers[addr]:
            raise OSError(f"readback at {addr:#04x}: expected {registers[addr]:#06x}, got {value:#06x}")
        if cmd == Cmd.START:
            expected_run = Status.RUNNING | Status.RUN_REQUESTED
        if cmd == Cmd.STATUS:
            status = Status(value)
            mask = Status.RUNNING | Status.RUN_REQUESTED | Status.COMMAND_ERROR | Status.FAULT
            if status & mask != expected_run:
                raise OSError(f"unexpected bridge status {value:#06x}")
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print one host SPI frame per line in hex.")
    parser.add_argument("preset", choices=PRESETS, nargs="?", default="uart-spi")
    parser.add_argument("--grant", action="store_true",
                        help="require the sender to wait for a new UIO4 grant per frame")
    parser.add_argument("--system-mhz", type=int, choices=(10, 60), default=60,
                        help="clock supplied by the board (default 60 MHz)")
    parser.add_argument("--a-mhz", type=int, choices=(10, 60), default=10,
                        help="UART engine rate (default 10 MHz)")
    parser.add_argument("--b-mhz", type=int, choices=(10, 60), default=10,
                        help="output engine rate (default 10 MHz, I2C requires 10)")
    parser.add_argument("--baud", type=int, choices=(115_200, 1_000_000), default=115_200,
                        help="UART input baud (default 115200, 1000000 requires uart-spi and A at 60 MHz)")
    args = parser.parse_args(argv)
    try:
        registers = image(**vars(args))
    except ValueError as exc:
        parser.error(str(exc))
    for request in sequence(registers):
        print(request.hex())


if __name__ == "__main__":
    main()
