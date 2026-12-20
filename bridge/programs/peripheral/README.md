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
`system_mhz=10` to reproduce the original tests below.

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
   then leave CS high for at least ten engine ticks as in the test.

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
peer turnaround and clock phase. Changing UART latency changes relay timing.

## Abort and recovery limits

- A checks CS once after the blocking `PULL`. Holding CS high through
  that check discards the reply, but the register has already changed.
  Reselecting too soon can expose the stale reply without a new command.
- If SCK stops mid-command, A can time out. Deselecting after READY and
  stopping SCK leaves READY high and MISO driven until A times out.
  Avoid sharing MISO with another selected device during recovery.
- The 4,095-tick limit applies to each pin `WAIT`. **`PULL` has no timeout.**
  In the clean-frame test a UART start sampled at tick 4,883 still yields
  READY at 5,717. One tick later, or with no reply, B faults at 4,885 and
  both engines release their pins.
- After an abort, stop controller traffic, inspect STATUS and issue STOP.
  Drain any pending external reply and reset the peer's state if necessary
  before START. STOP/START clears the FIFOs and reseeds local B to `A5`.
  The external peer has its own state.
