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


def frame(cmd, addr=0, data=0) -> bytes:
    """Encode one request. Only WRITE carries data."""
    cmd = Cmd(cmd)
    if not 0 <= addr <= 0x4C or not 0 <= data <= 0xFFFF:
        raise ValueError("register address or data out of range")
    if cmd == Cmd.WRITE:
        if addr > 0x49:
            raise ValueError("read-only register")
        if 0x40 <= addr <= 0x48 and data > 0x1F:
            raise ValueError("reserved configuration bits")
    elif data or (cmd != Cmd.READ and addr):
        raise ValueError(f"unexpected operands for {cmd.name}")
    return bytes((cmd, addr)) + data.to_bytes(2, "big")


def image(preset="uart-spi", *, grant=False) -> dict[int, int]:
    """Assemble both programs and explicitly configure all eight GPIOs."""
    if preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}")
    registers = {}
    receiver = "uart_rx_grant.asm" if grant else "uart_rx.asm"
    for base, name in [(0, receiver), (DEPTH, PRESETS[preset])]:
        registers.update(enumerate(assemble((PROGRAMS / name).read_text()), base))
    # GPIO0 is RX. GPIO1..3 carry B.data, B.control0 and B.control1.
    od = 0x08 if preset == "uart-i2c" else 0
    # Optional UIO4 = A.data, one launch per grant.
    routes = (0, 0x14 | od, 0x15 | od, 0x16, 0x10 if grant else 0, 0, 0, 0)
    registers.update(enumerate(routes, 0x40))
    registers[0x48] = 0       # Capture disabled
    registers[0x49] = 0x07    # CRC seed 0, polynomial 0x07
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
    args = parser.parse_args(argv)
    for request in sequence(image(args.preset, grant=args.grant)):
        print(request.hex())


if __name__ == "__main__":
    main()
