# Loading and inspecting the bridge

The [chip wrapper](../src/tt_um_sh4d0w074_wireduet.v) uses the Tiny Tapeout port names.
The SPI host port stays available while the engines run on the eight UIO pins.
All state uses the chip clock. The presets assume 10 MHz.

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
Allow at least five chip clocks for each SCK half-period, CS setup, CS hold
after the final falling edge and the deselected gap between frames. At 10 MHz
this means at least 500 ns for each interval and at most 1 MHz host SCK.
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
| 4C | Read | Current execution tick counter |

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
executes at tick zero. One tick is 100 ns at 10 MHz and the counter wraps
every 6.5536 ms. The first three execution ticks prime the synchroniser and
establish a baseline. Capture timestamps the same synchronised edge seen
by the engines, two ticks after the raw sample in simulation. A later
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
