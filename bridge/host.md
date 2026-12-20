# Loading and inspecting the bridge

The [chip wrapper](../src/tt_um_sh4d0w074_wireduet.v) uses the Tiny Tapeout port names.
The SPI host port stays available while the engines run on the eight UIO pins.
The presets assume a 60 MHz board clock and start both engines at 10 MHz.
The chip uses one physical clock. Each engine has its own clock enable.

## Package connections

| Pin | Function |
| --- | --- |
| `ui_in[0]`, `[1]`, `[2]` | Host MOSI, SCK and active-low CS respectively |
| `ui_in[7:3]` | Unused, tie low |
| `uo_out[0]` | Host MISO, driven low when deselected |
| `uo_out[1]`, `[2]`, `[3]` | Running, execution fault, either engine timed out |
| `uo_out[4]`, `[5]`, `[6]`, `[7]` | Capture valid, capture overrun, command error, zero |
| `uio[7:0]` | Eight synchronised protocol inputs with programmable drive and routing |

Hold `rst_n=0` through a rising edge to invalidate both programs, clear
configuration and reset execution. Dropping `ena` has the same effect.
Either condition gates the output enables off immediately. After enabling
and releasing reset, leave host CS high and SCK low for at least five clocks.
The loader ignores the tail of a frame interrupted by reset.

## Loading a preset

From the repository root, `python3 -m bridge.host uart-i2c` prints one
four-byte request per line. Replace `uart-i2c` with `uart-spi` for SPI output.
Printing frames alone cannot check a device. To check responses, supply
a board-specific `transfer(request)` that returns all four received bytes.

```python
from bridge.host import Cmd, Status, frame, image, load

registers = image("uart-i2c")
registers[0x48] = 0x10   # Capture the first falling edge on UART RX.
status = load(transfer, registers)
assert status & Status.RUNNING

# After sending UART traffic, inspect the first edge and the running CRC.
status = Status(int.from_bytes(transfer(frame(Cmd.STATUS))[2:], "big"))
if status & Status.CAPTURE_VALID:
    tick = int.from_bytes(transfer(frame(Cmd.READ, 0x4b))[2:], "big")
if status & Status.CRC_PRESENT:
    crc = transfer(frame(Cmd.READ, 0x4a))[3]
```

[load()](host.py) stops execution, clears diagnostics, invalidates old
programs, writes both images and all configuration, then checks every written
word and the stopped status. It raises `OSError` on a mismatch before issuing
START. It also checks status once after START. Subsequent traffic runs without
host intervention. Both presets disable capture by default.

### Selecting engine speeds

Set the board clock separately. The loader's `--system-mhz` option describes
the supplied clock. The loader selects a UART program for A and writes the
engine enables for A and B. Python callers can pass `system_mhz`, `a_mhz`,
`b_mhz` and `baud` to [image()](host.py).

| Command after `python3 -m bridge.host` | A | B | UART RX | Output |
| --- | ---: | ---: | ---: | --- |
| `uart-spi` | 10 MHz | 10 MHz | 115,200 baud | 1 MHz SPI |
| `uart-spi --b-mhz 60` | 10 MHz | 60 MHz | 115,200 baud | 6 MHz SPI |
| `uart-i2c --a-mhz 60` | 60 MHz | 10 MHz | 115,200 baud | I²C with 200 µs per pin wait |
| `uart-spi --a-mhz 60 --b-mhz 60 --baud 1000000` | 60 MHz | 60 MHz | 1 Mbaud | 6 MHz SPI |

With a 10 MHz board clock use `--system-mhz 10`. Both engines then run
on every system edge. Use the matching loader from an older revision
for hardware that lacks either `0x4D` or `0x4E`.

At 60 MHz, A uses the [115,200 baud](programs/uart_rx_60mhz.asm) or
[1 Mbaud](programs/uart_rx_60mhz_1m.asm) receiver. The 1 Mbaud option
requires the SPI preset. The grant receiver requires A at 10 MHz.
The I²C preset requires B at 10 MHz to preserve bus timing and the
2,000-tick timeout. With a 60 MHz system clock, the loader adds two
post-match ticks to the SCL waits for data, ACK and STOP. This compensates
for earlier input synchronisation and keeps the data loop at about 385 kHz.
At a 60 MHz engine rate a single `WAIT` can time out after at
most 68.25 µs (4,095 ticks).

An **engine tick** advances instructions, delays and pin wait timeouts.
A **system tick** advances the host, input synchronisers and running capture
counter. Both engines get their first tick on the first running edge.
An engine set to divide by six then runs on every sixth edge. A FIFO
transfer happens once on the issuing engine's tick, and the reader sees
the new byte on its next tick. STOP and faults clear both engines even
between divided ticks.

### UART flow control and loss

Keep RX high until START completes and begin with a fresh 8N1 frame.
Quiesce the sender before restarting. A level-sensitive start detector can
mistake a low data bit for a start if enabled halfway through a frame.

**Ordinary UART** is the default. At each valid stop the receiver offers
the byte once with [PUSHNB](isa.md). If the two-byte queue is full it
discards that arriving byte, sets `Status.TX_DROP_A` and continues sampling
on time. Earlier queued bytes keep their order. A simultaneous read only
frees space for the next tick. Read STATUS after a burst and before CLEAR
or START. A set bit means one or more losses. It gives no byte count.

**Per-frame grant** is opt-in for either preset. Use
`image("uart-i2c", grant=True)` or `python3 -m bridge.host uart-i2c --grant`.
Route `0x44 = 0x10` connects A.data to UIO4 as a push-pull output.

1. Wait for RUNNING and UIO4 high, then launch **one** UART frame.
2. Observe UIO4 low during that frame. Finish its entire stop bit.
3. Require a fresh high before the next start. A high can arrive during
   the stop bit. Never queue an extra launch against a previous high.

The receiver can hold one validated byte in its shift register while the
two FIFO slots are full. It waits for space with grant low. A grant says
nothing about the target's eventual ACK. An ordinary terminal that ignores
UIO4 can still corrupt data in this mode. Use a pull-down on UIO4 to keep
released pins from looking ready. Cancel pending launches on STOP, reset
or fault. These events flush queued and held bytes.

The ordinary images need RTL with PUSHNB support. The earlier routed
design faults on `0x61xx` at the first valid byte. The grant image uses
the original blocking instruction and requires the handshake above.

## Wire format

Use SPI mode 0, MSB first. Hold CS low for exactly 32 rising SCK edges.
Allow at least five system ticks for each SCK half-period, CS setup, CS hold
after the final falling edge and the deselected gap between frames. At 60 MHz
this means at least 83⅓ ns per interval and at most 6 MHz host SCK.
At 10 MHz the limits are 500 ns and 1 MHz. Engine speeds have no effect on
host SPI timing.
The [host interface](../src/bridge_spi.v) samples its inputs through two flops.

| Byte | 0 | 1 | 2 | 3 |
| --- | --- | --- | --- | --- |
| MOSI | Command | Address | Write data high | Write data low |
| MISO | 0 | 0 | Reply high | Reply low |

READ and STATUS snapshot the reply on the synchronised 16th falling SCK edge.
Sample MISO on rising SCK edges in the same frame. Changes commit on
synchronised CS deassertion. Short and overlong frames are silently dropped.
An illegal complete request sets a sticky command error. Because the response
precedes commit, check errors with a subsequent STATUS.

| Hex | Command | Effect |
| --- | --- | --- |
| 01 | WRITE | Write one word or configuration register while stopped. |
| 02 | READ | Return a register or stopped program word. Send zero data. |
| 03 | START | From stopped, restart both programs at word zero, reseed the CRC and clear both TX drop flags. |
| 04 | STOP | Release pins, clear faults and timeout flags, reset engines and FIFOs. Keep code and configuration. |
| 05 | STATUS | Return the status bits below. |
| 06 | CLEAR | Clear command error, captured edge, capture overrun and TX drop flags. Leave the clock counter and execution faults alone. |
| 07 | ERASE | Invalidate both program stores while stopped. Keep routing and configuration. |

Send zero address and data for commands 03–07. After a fault, inspect STATUS
before STOP. The run request remains set until STOP, which is required before
reloading or restarting. For example, `02 20 00 00` reads B's first word when
stopped and `05 00 00 00` requests status at any time.

## Register map

All addresses are hexadecimal. Configure only while stopped. Unused write
bits must be zero. Unwritten program words read as zero and fault on fetch.

| Address | Access | Meaning |
| --- | --- | --- |
| 00–1F | Stopped R/W | Engine A words 0–31 |
| 20–3F | Stopped R/W | Engine B words 0–31 |
| 40–47 | R/W | Route for UIO 0–7 respectively |
| 48 | R/W | Bit 4 falling, bit 3 rising, bits 2–0 input pin. Both edges disabled at reset. |
| 49 | R/W | CRC seed in high byte and polynomial in low byte. Reset value `0x0007`. |
| 4A | Read | Current CRC in low byte. Returns zero when CRC is absent. |
| 4B | Read | First captured tick. Check capture valid before using it. |
| 4C | Read | Current system tick counter during execution |
| 4D | R/W | Bit 0 divides A by six, bit 1 divides B by six. Bits 15–2 must be zero. |
| 4E | R/W | Bit 0 enables SPI+READY abort recovery. Bits 15–1 must be zero. |

Register `0x4D` resets to zero, so both engines start at full speed unless
configured. Read it at any time. Writes while running or with reserved bits
set leave the value unchanged and set command error. STOP and ERASE preserve
the setting. Custom images should explicitly include
`registers[0x4D] = speed_bits(system_mhz, a_mhz, b_mhz)` from `bridge.host`.
For 10 MHz A and 60 MHz B on a 60 MHz board, send `01 4D 00 01` while
stopped and verify the reply to `02 4D 00 00` before START.

Register `0x4E` resets to zero. Only write it while stopped. STOP and
ERASE retain the selection, so each preset writes it explicitly. The
UART input presets use zero. The [SPI peripheral](programs/peripheral/README.md#abort-and-recovery)
uses one with UIO0 as CS_n, UIO3 as MISO and UIO4 as READY. This is
independent of the host SPI port. Use one request and one response per
selection, with one blocking PUSH followed by a PULL on A.

While enabled, high CS_n masks the MISO output enable and READY value
directly. A running push-pull READY route `0x11` stays enabled through
the restart. The synchronised rising edge restarts A and drops the old
reply. B finishes any request that A already queued. Wait at least 1 µs
with CS high and wait for READY again after sending the new command.

| STATUS bit | Meaning |
| --- | --- |
| 0 | Running |
| 1 | Execution fault |
| 2, 3 | Pin wait timeout in A, B respectively |
| 4, 5, 6 | Capture valid, capture overrun, level after the captured edge |
| 7 | CRC hardware present |
| 8 | Command error |
| 9 | Run requested |
| 10, 11 | TX_DROP_A (A→B), TX_DROP_B (B→A). A nonblocking offer found the FIFO full. |
| 15–12 | Zero |

TX drop flags persist through STOP and faults. Reset, START or CLEAR
clears them. A simultaneous loss wins over CLEAR. Capture overrun (bit 5),
I²C rejection (UIO3) and a blocked ordinary PUSH are independent of these flags.

### GPIO

Bit 4 enables the route, bit 3 selects open drain and bits 2–0 select one
of eight output sources. Sources 0–3 are A's data and controls 0–2, sources
4–7 are B's data and controls 0–2. A source may feed multiple pins. Every
physical input remains readable, including a driven pin.

A pin is high impedance unless execution is active, its route is enabled
and its source is enabled by [DRIVE](isa.md). In open-drain mode a logical
one releases the pin and zero pulls it low. Use external pull-ups. The SPI
preset routes B's data to UIO 1 with `0x14`. The I²C preset changes this
route to `0x1c` for open-drain SDA.

### Edge capture and CRC

START resets the 16-bit counter and capture flags. The first instruction
executes at tick zero. The counter uses system ticks and wraps every
1.09227 ms at 60 MHz or 6.5536 ms at 10 MHz. The first three running
system ticks prime the synchroniser and establish a baseline. Capture
timestamps the synchronised edge two system ticks after the raw sample
in simulation. A divided engine can miss a pulse between its ticks. A later
matching edge sets overrun and preserves the first timestamp and level.
CLEAR takes priority over an edge on the same tick. STOP and faults freeze
the counter and captured result. Capture overrun concerns edges only.

The optional CRC-8 logic processes each accepted A-to-B PUSH or PUSHNB
once, MSB first, with no reflection or final XOR. It ignores stalls and
rejected offers. The default seed and polynomial give `0xf4` for ASCII
`123456789`. STOP retains
the result. This is a host-readable checksum of queued bytes, including
payloads the I²C target subsequently rejects. The transmitter sends no
extra checksum byte.
