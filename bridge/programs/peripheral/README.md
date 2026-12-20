# SPI+READY exchange register

Send a byte and read back the **previous** byte, initially `A5`. The same
[22-word SPI target](spi_ready.asm) on engine A and the same pin routes
serve both images. Only the program on B changes.

| Image | Engine B | Where the previous byte lives |
| --- | --- | --- |
| `relay` | [18-word UART relay](uart_relay.asm) | An external 115200 baud 8N1 peer |
| `local` | [8-word exchange register](exchange.asm) | B's shift register, with both UART pins released |

## Reproduce the comparison

From the repository root, use Python 3.10+ with `iverilog` and `vvp` on PATH.
Leave `BRIDGE_CHIP` unset for RTL.

```sh
python3 -m bridge.tests.peripheral --waves bridge/build
python3 -m unittest bridge.tests.peripheral.test_peripheral -v
```

The first command sends `96 00 FF 53` and gets `A5 96 00 FF` in both runs.
It compares 8,740 controller ticks. Omit `--waves bridge/build` to skip the
VCDs. Align `relay.vcd` and `local.vcd` on the first falling `cs_n` after
loading. The shorter image finishes loading earlier. Inspect `sck`, `mosi`,
`miso`, `miso_oe` and `ready`. Only the relay exchanges frames on `uart_tx`
and `rx`.

The [tests](../../tests/peripheral/test_peripheral.py) shuffle all 256
commands with seed 20261216 and repeat the first command to read back the
last write. They compare UIO 0–4 levels and output enables on all 561,545
ticks, verify the expected replies and UART transmissions, and check host
inactivity. The negative controls change the seed to `A4` and delay the local
response by one tick. The latter preserves the bytes but shifts MISO
enable and READY. A third control reverses the UART transmit bit order.
The peer then stores `69` for SPI request `96`.

For an existing zero-delay gate netlist, set `BRIDGE_CHIP` and the
colon-separated `BRIDGE_CELL_MODELS` as in the [chip tests](../../test_chip_rtl.py).
The comparison then uses eight fixed commands. Set `BRIDGE_EXPECT_CRC=0`
if the chip omits CRC. These simulations do not measure pad or silicon timing.

## Load and drive

The [image builder](__init__.py) returns register values for the existing
[host loader](../../host.md). Select one image per run. Loading erases the
old programs and checks readback before starting both engines. Both
engines use 10 MHz. The loader assumes a 60 MHz system clock, or accepts
`system_mhz=10` to reproduce the original tests below. Both images set
register `0x4E` to one and check its readback. Use hardware with this
register for the abort behaviour described below.

```python
from bridge.host import load
from bridge.programs.peripheral import image

status = load(transfer, image("relay"))  # Or image("local")
```

Use a separate controller on UIO 0–4. Keep its CS high until loading
finishes. The host SPI port then stays deselected throughout the exchanges.

| UIO | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Signal | CS_n | SCK | MOSI | MISO | READY | UART TX | UART RX | Unused |

1. Assert CS low and send eight bits MSB first at 500 kHz, SPI mode 0.
2. Keep CS low and SCK low until READY rises. READY is a custom extension.
3. Clock out eight response bits, sampling MISO on rising edges. Allow
   ten 10 MHz engine ticks after the last falling edge before raising CS,
   then leave CS high for at least ten engine ticks (1 µs), including
   between an aborted command and the next selection.

The [controller](../../tests/peripheral/bench.py) uses a fixed clock schedule
and checks READY against it. This exposes timing differences even when both
responses meet the sampling deadline. Counting from the final command SCK
fall at 10 MHz, the nominal timing is as follows.

| Event | Tick |
| --- | ---: |
| Relay starts transmitting | 6 |
| First sampled low of the peer's reply | 976 |
| MISO output enabled | 1,808 |
| READY high and first bit valid | 1,810 |
| First response SCK rise | 1,855 |
| Final response SCK fall | 2,005 |
| READY low and MISO released | 2,009 |

The [peer](../../tests/peripheral/peripheral_tb.v) samples actual UART TX
at bit centres, validates the stop bit and starts replying 14.5 µs after
the stop centre. It has no SPI input or preloaded command list. Local B
leaves the new request queued during a 1,799-tick delay, pushes its old
value and only then consumes the new byte. The timing match assumes this
peer turnaround and clock phase at a 10 MHz system clock. At 60 MHz with
both engines divided by six, input synchronisation takes a smaller fraction
of an engine tick. The two images can assert READY at slightly different
times. In either case, sample READY before clocking the reply.

## Abort and recovery

Raise CS even if SCK has stopped. The CS input directly disables MISO
and holds READY low without waiting for SCK or an engine tick. This is
a combinational path with a finite physical delay. The two-stage input
synchroniser delivers the rising edge to the state logic on the third
system edge counting the first sample. Keep the system clock running
and respect the 1 µs CS-high gap. Very short pulses can escape sampling.

| When CS rises | Result |
| --- | --- |
| Before A commits its `PUSH` | A abandons the partial request and starts again at word zero. |
| While A waits for B | B finishes the accepted request. The old reply is discarded, even if it arrives on the abort edge or after reselection. |
| During the reply | MISO releases and the rest of that reply is abandoned. B keeps the new register value. |

Select again and send a complete new command. An earlier accepted write
still updates the exchange register. For example, after an accepted
`96` followed by an abort, a new command `53` returns `96`, then the
next command returns `53`. A new request can wait at `PUSH` while B
finishes the canceled exchange. **Wait for a fresh READY** before
clocking the reply. The fixed gap in the clean-frame test is too short
for some retries. The UART relay allows 60 engine ticks after its reply
for the external peer to finish the stop bit.

The guard assumes exactly one response per committed request. A selected
controller that stops SCK can still time out on A. A missing UART response
can still time out on B. The 4,095-tick limit applies to each pin `WAIT`.
`PULL` itself has no timeout. On a fault, inspect STATUS, issue STOP,
let any external reply finish, then START. STOP/START clears both FIFOs
and reseeds local B to `A5`. The external peer retains its own state.
