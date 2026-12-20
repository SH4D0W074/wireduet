## How it works

WireDuet runs two independent programs on one clock. Each engine has 32
16-bit instruction words and can sample, shift and drive pins. A two-byte
FIFO in each direction lets the engines exchange data without host polling.
All eight bidirectional pins have programmable routing.

On a 60 MHz system clock the host can select 10 or 60 MHz per engine.
While stopped, write register 0x4D with bit 0 set to divide A by six and
bit 1 set to divide B by six. The presets set both bits by default.
The host and capture counter continue at 60 MHz.

Register 0x4E enables abort recovery for the separate SPI+READY target
on the bidirectional pins. Leave it at zero for both UART input examples.

In both examples, engine A receives UART bytes while engine B sends the
previous byte over SPI or I2C. The host can read a CRC-8 of bytes queued
by A and capture the time of a selected pin edge. By default the receiver drops
an incoming byte if the queue is full. Read STATUS bit 10 before CLEAR
or START to detect one or more drops. The default programs require PUSHNB.

With a cooperating sender, add `--grant` to either UART preset and use
a pull-down on `uio[4]`. While running, send one frame per high grant.
Observe low during the frame, finish the stop bit and require a fresh high
before sending the next frame. Cancel pending sends on STOP, reset or fault.

## How to test

For simulation, install Python 3.10 or newer and Icarus Verilog, then run
`make -C bridge test` from the repository root.

1. Select the design and supply a continuous 60 MHz clock. Hold `rst_n`
   low through a rising clock edge. Reset or deselection invalidates both
   programs and releases the bidirectional pins.
2. Connect host MOSI, SCK and active-low CS to `ui[0]`, `ui[1]` and `ui[2]`.
   Read MISO on `uo[0]`. Use SPI mode 0, MSB first. Allow at least five clocks
   for each SCK half-period, CS setup, hold and idle, including initial idle
   after reset.
3. Run `python3 -m bridge.host uart-spi`. Send each printed hex line as four
   binary bytes under one CS assertion. For automatic readback verification,
   use `load(transfer, image("uart-spi"))` from `bridge.host` with a board
   SPI callback. Check that `uo[1]` is high and `uo[2]` is low.
4. Send byte `0x96` to `uio[0]` at 115200 baud, 8N1, idle high. Expect one
   1 MHz mode-0 SPI transfer. Sample MOSI on `uio[1]` at the eight rising
   edges of `uio[2]` while `uio[3]` is low. The bits should be `10010110`.
   Repeat with `uart-spi --b-mhz 60` to send the same byte at 6 MHz SPI.
5. For I2C, use the `uart-i2c` preset instead. Expect a write to seven-bit
   address `0x50` on SDA `uio[1]` and SCL `uio[2]`. An acknowledged address
   is followed by the UART byte. A NACK pulses `uio[3]` high.

## External hardware

Use a host SPI controller, a logic-level UART source and a logic analyser.
Use compatible I/O voltages and a common ground. Send STOP (`04 00 00 00`)
to release the pins before changing connections. For I2C add external
pull-ups on SDA and SCL and a compatible target. Disconnect that target
before running the SPI preset, which drives both lines push-pull.
