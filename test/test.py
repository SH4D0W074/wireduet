"""Load both engines via the host port, then test UART to SPI at the pads."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

from bridge.contract import check_spi, uart_stimulus
from bridge.host import Cmd, SPEED_REG, frame, image


CS_N = 4
SCK = 2


async def command(dut, cmd, addr=0, data=0):
    """Send one mode-0 request and sample MISO before each rising SCK edge."""
    reply = 0
    for byte in frame(cmd, addr, data):
        for bit in range(7, -1, -1):
            mosi = (byte >> bit) & 1
            dut.ui_in.value = mosi
            await ClockCycles(dut.clk, 5, FallingEdge)
            reply = (reply << 1) | (int(dut.uo_out.value) & 1)
            dut.ui_in.value = mosi | SCK
            await ClockCycles(dut.clk, 5, FallingEdge)
    dut.ui_in.value = 0
    await ClockCycles(dut.clk, 5, FallingEdge)
    dut.ui_in.value = CS_N
    await ClockCycles(dut.clk, 6, FallingEdge)
    return reply


@cocotb.test()
async def uart_to_spi(dut):
    dut.ena.value = 1
    dut.rst_n.value = 0
    dut.ui_in.value = CS_N
    dut.uio_in.value = 0xFF
    Clock(dut.clk, 16_666, unit="ps").start(start_high=False)
    await ClockCycles(dut.clk, 8, FallingEdge)
    assert int(dut.uio_oe.value) == 0
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 6, FallingEdge)

    registers = image("uart-spi")
    for address, value in registers.items():
        await command(dut, Cmd.WRITE, address, value)
    # Both engines use the 10 MHz schedules on the 60 MHz system clock.
    assert registers[SPEED_REG] == 3
    for address in (0, 0x20, 0x41, SPEED_REG):
        assert await command(dut, Cmd.READ, address) == registers[address]
    assert int(dut.uio_oe.value) == 0
    await command(dut, Cmd.START)

    # One sample of the original UART/SPI contract spans six system clocks.
    samples = []
    for rx in uart_stimulus():
        dut.uio_in.value = 0xFE | rx
        await ClockCycles(dut.clk, 6, FallingEdge)
        assert int(dut.uo_out.value) == 0x02, "expected running with no errors"
        assert int(dut.uio_oe.value) == 0x0E, "only SPI outputs may drive"
        pins = int(dut.uio_out.value)
        samples.append(((pins >> 3) & 1, (pins >> 2) & 1, (pins >> 1) & 1))
    check_spi(samples)

    await command(dut, Cmd.STOP)
    assert int(dut.uio_oe.value) == 0
    assert int(dut.uo_out.value) == 0
