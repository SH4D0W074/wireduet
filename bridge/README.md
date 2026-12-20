# Programmable two-engine protocol bridge

Two independent engines translate UART into **SPI or I²C on the same
hardware**. A separate SPI host port loads and verifies both programs, selects
the pin routes and starts execution. The host can then stay idle.

The [WireDuet top level](../src/tt_um_sh4d0w074_wireduet.v) exposes Tiny Tapeout
ports. [The project configuration](../info.yaml) targets an 8×4 tile
allocation at 60 MHz. The [physical build report](../docs/physical-design.md) covers an earlier 10 MHz layout.

```text
Host SPI ──► loader ──► program A, program B, GPIO routes, capture and CRC settings

                                   ┌──► CRC-8
                                   │
UART RX ──► synchroniser ──► A ────┴──► FIFO ──► B ──► GPIO ──► SPI or I²C
                             ▲                   │
                             └──────── FIFO ◄────┘

All eight UIO inputs ──► shared synchroniser ──► both engines and edge capture
```

Each engine has 32 words of 16-bit program memory and four logical outputs.
There are two independent two-byte queues. The [instruction set](isa.md)
controls frame timing, shift order, output enables and pin waits. The
[host guide](host.md) documents the register map, loading sequence, GPIO
routing, timeout flags, edge timestamps and CRC configuration.

Both engines share one clock. In register `0x4D` a set bit enables
the corresponding engine every sixth clock. With a 60 MHz input the
loader defaults to 10 MHz on A and B. Use `--b-mhz 60` for 6 MHz SPI,
or `--a-mhz 60` for the retimed UART receiver. Only the engine steps
slow down. Pin synchronisation, host access and capture run at full rate.

## Run the demos

From the repository root, use Python 3.10 or newer. The model and offline
host tool use only the standard library.

```sh
python3 -m bridge.demo
python3 -m unittest bridge.test_i2c -v
python3 -m bridge.host uart-spi
python3 -m bridge.host uart-i2c
```

The first command reports UART-to-SPI latency. The second simulates a
reactive I²C target. The last two print host request frames in hex. For
verified loading on a board, connect a transport to [load()](host.py).

With Icarus Verilog (`iverilog` and `vvp` on PATH), run the full suite and
generate traces of the public pins.

```sh
make -C bridge test
make -C bridge chip-waves
make -C bridge waves
```

* **Full-chip trace** (`bridge/build/uart_i2c.vcd`) shows the host loading the SPI
  preset, four UART frames translated into SPI, STOP, reprogramming through
  the same host pins and the same four frames translated into I²C. The
  [test](test_chip_rtl.py) checks the returned host words and decodes both
  output streams. View `chip_tb.cs_n`, `sck`, `mosi` and `miso` for host
  traffic. View `uart_rx`, `pads[3:1]` and `oe` for the translated traffic.
  The `target` signal switches the testbench to the I²C target.
  Find the first falling edge of SPI chip select or the first I²C START
  after `target` rises. Both transactions carry `0x96`. This reference
  trace uses a 10 MHz system clock. The [rate tests](test_engine_rates.py)
  exercise all four engine settings on a 60 MHz system clock.
* **Engine-pair trace** (`bridge/build/uart_spi.vcd`) bypasses the serial loader
  and shows the original parallel-loading test. View `pair_tb.uart_rx`,
  `cs_n`, `sck` and `mosi`. Zoom to 87.25–95.75 µs for the first byte.
  The next UART start at 90.9 µs overlaps SPI activity.

Both traces are generated locally in `build/`. Direct unittest discovery
skips the RTL tests if Icarus is missing. The Makefile requires it.

## Programs and pin assignments

The default [UART receiver](programs/uart_rx.asm) uses 10 words in engine A.
At 10 MHz it samples 115,200 baud, 8N1, LSB first. It verifies the start
and stop levels before publishing a byte. The two engine B programs are
[9 words for SPI](programs/spi_tx.asm) and [31 words for I²C](programs/i2c_tx.asm).

| UIO pin | UART to SPI | UART to I²C |
| --- | --- | --- |
| 0 | UART RX, idle high | UART RX, idle high |
| 1 | MOSI | SDA, open drain |
| 2 | SCK | SCL, open drain |
| 3 | Active-low chip select | Active-high NACK pulse |
| 4 | High impedance or per-frame grant | High impedance or per-frame grant |
| 5–7 | High impedance | High impedance |

The firmware selects the output protocol. When testing physical devices,
connect the appropriate peripheral for each preset. The SPI preset actively
drives both levels on pins that the I²C preset uses with external pull-ups.

### SPI timing

At the default 10 MHz engine rate, each accepted UART byte generates one
mode-0 transaction at 1 MHz, MSB first.
The [original checker](contract.py) requires chip select within 32 ticks of
the first tick at or after the ideal stop-bit centre. Chip select stays low
for 85 ticks. SCK rises at offsets 5, 15, …, 75 and falls at 10, 20, …, 80.
The first data bit appears at chip select assertion. The next seven appear
on successive falling SCK edges. One tick is 100 ns.

| UART byte | Stop centre tick | CS falls | CS rises | Latency in ticks |
| --- | ---: | ---: | ---: | ---: |
| `96` | 845 | 852 | 937 | 7 |
| `00` | 1713 | 1721 | 1806 | 8 |
| `FF` | 2581 | 2589 | 2674 | 8 |
| `53` | 3449 | 3457 | 3542 | 8 |

### I²C behaviour

Each queued UART byte initiates a single-byte write to seven-bit address `0x50`.
Engine B waits for a queued byte and idle lines, sends START and address
byte `0xa0`, checks ACK and sends the payload if accepted. A NACK on either
byte consumes that payload once, pulses pin 3 for ten ticks and generates
STOP. The next UART byte starts a new transaction.

With ideal pull-ups and no stretching, the data loop takes 26 ticks per
bit, about 385 kHz. The controller waits for the observed SCL level. Each
pin wait times out after 2,000 missed samples (200 µs at 10 MHz). Both
engines then stop and all UIO pins release. Read STATUS, resolve the stalled
bus and issue STOP then START to run the same programs again.

This is a single-controller write demo. It omits reads, arbitration and
multi-byte writes.

### When the queue fills

The ordinary receiver offers each validated byte once. If the FIFO is
full the new byte is lost, STATUS bit 10 latches and sampling stays on
time. For a sender that can wait for permission before every start, the
12-word [grant receiver](programs/uart_rx_grant.asm) holds a third byte
until space opens. Select it with `--grant` and follow the
[UIO4 handshake](host.md#uart-flow-control-and-loss).

The [package tests](test_chip_rtl.py) extend the first address bit by
160 µs with the target acknowledging every write. At 115,200 baud the
ordinary burst `96 00 FF 53` delivers `96 00 53` with TX_DROP_A set.
The [cooperating sender](test_uart_grant.py) delivers all four in order.
The earlier routed hardware predates PUSHNB. Its timing and layout
reports only cover the original instruction set.

## Verification and synthesis

On 16 December 2026, **71 tests passed** with Python 3.14 and Icarus 13.0.
The [engine tests](test_engine_rtl.py) compare cycle state against the model,
including 1,024 seeded random instructions and timeout boundaries. The
[pair tests](test_pair_rtl.py) check every output tick of a 256-byte SPI
burst, bidirectional transfers, stalls, resets and faults. The
[I²C model tests](test_i2c.py) cover all 256 payloads, both NACK cases,
clock stretching and a stuck clock. The [SPI port tests](test_spi_rtl.py)
exercise frame lengths, timing and interrupted transfers.

To reproduce the netlists, install Yosys or pass `YOSYS=yowasp-yosys`.
Set `IHP_STDCELL` to the
[pinned IHP standard-cell directory](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell)
containing `lib/` and `verilog/`.

```sh
export IHP_STDCELL=/path/to/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell
make -C bridge gates ihp-gates
make -C bridge compare chip-gates chip-gates-no-crc
```

The following measurements predate the independent engine enables.
Yosys 0.72 passed `check -assert`. All six pair tests passed on each of
the generic and IHP pair netlists. The full-chip suite passed for both IHP
netlists with 12 package tests and one grant model test, covering timeout
recovery, GPIO remapping, timestamp wrap and CRC presence checks.

| Full chip, nominal 1.20 V and 25 °C | Flip-flops | Summed cell area | Estimated register path including setup |
| --- | ---: | ---: | ---: |
| CRC omitted | 1,437 | 128,914 µm² | 67.257 ns |
| CRC enabled | 1,445 | 131,187 µm² | 66.874 ns |

CRC is enabled by default. The mapped area difference is 2,273 µm² (1.76%).
Mapping reoptimises the entire netlist, so the shorter estimated path with
CRC does not establish a speed advantage. With [ABC buffering and sizing](ihp.constr),
the nominal summed sink pin capacitances stayed within the library limits.

[The timing comparison](timing.py) uses maximum delay entries from nominal
Liberty tables on register paths and an ideal clock. The historical target
was 100 ns. The current Makefile uses 16.666 ns. This estimate
omits wiring, clock skew, hold, I/O paths and process corners. Gate
simulations use zero delays. Icarus warns about unsupported timing paths
and an implicit wire in the IHP models. The [physical build](../docs/physical-design.md)
used the same PDK before the PUSHNB change. Its routed timing and clock
tree apply to that earlier revision.
