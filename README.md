# WireDuet

[![Verify WireDuet](https://github.com/SH4D0W074/wireduet/actions/workflows/test.yaml/badge.svg?branch=main)](https://github.com/SH4D0W074/wireduet/actions/workflows/test.yaml)
[![Datasheet](https://github.com/SH4D0W074/wireduet/actions/workflows/docs.yaml/badge.svg?branch=main)](https://github.com/SH4D0W074/wireduet/actions/workflows/docs.yaml)

**A programmable two-engine protocol emulator in Verilog.** WireDuet can receive the next UART byte while it is still clocking out the previous one. Change the transmit program and GPIO routing over the host SPI port to switch from SPI to I²C on the same hardware.

[Architecture and results](bridge/README.md) · [Instruction set](bridge/isa.md) · [Host SPI guide](bridge/host.md) · [Pinout and wiring](docs/info.md)

## Select the two engine rates

WireDuet uses one 60 MHz clock. Each engine can advance on every clock or every sixth clock. The host, pin synchronisers and timestamp counter stay at the system rate. The loader selects both speeds before START and checks them by readback.

| Host command | Engine A | Engine B | Transfer |
| --- | ---: | ---: | --- |
| `python3 -m bridge.host uart-i2c` | 10 MHz | 10 MHz | 115,200 baud to I²C with a 200 µs pin wait |
| `python3 -m bridge.host uart-spi --b-mhz 60` | 10 MHz | 60 MHz | 115,200 baud to 6 MHz SPI |
| `python3 -m bridge.host uart-i2c --a-mhz 60` | 60 MHz | 10 MHz | Retimed UART receiver and the same I²C timing |
| `python3 -m bridge.host uart-spi --a-mhz 60 --b-mhz 60 --baud 1000000` | 60 MHz | 60 MHz | 1 Mbaud to 6 MHz SPI |

These commands print frames for a host SPI adapter. For a board supplying 10 MHz, add `--system-mhz 10` and use 10 MHz engines. See the [host guide](bridge/host.md) for compatible firmware.

## One byte through two engines

Send `0x96` at 115,200 baud. Engine A samples the UART data bits in the order `01101001`, checks the stop bit and queues the byte. Engine B reads it once and sends `10010110` on SPI, most significant bit first. In the original 10 MHz model below, chip select falls seven ticks after the UART stop-bit centre. The host is idle throughout.

![Simulated SPI transfer of 0x96. Chip select stays low for 85 ticks. Eight rising SCK edges sample MOSI as 10010110.](docs/uart-spi.svg)

The [waveform generator](bridge/waveform.py) plots the checked model trace. The [full-chip test](bridge/test_chip_rtl.py) loads both programs through the package pins, checks the SPI burst, stops the engines and reloads them for I²C without resetting the chip.

| Program | Engine | Words used | What it does at 10 MHz |
| --- | --- | ---: | --- |
| [UART receiver](bridge/programs/uart_rx.asm) | A | 10 / 32 | Receives 8N1 and rejects short starts and bad stops |
| [SPI transmitter](bridge/programs/spi_tx.asm) | B | 9 / 32 | Sends one byte per mode-0 transaction at 1 MHz |
| [I²C controller](bridge/programs/i2c_tx.asm) | B | 31 / 32 | Writes one byte to address `0x50`, checks ACKs and handles clock stretching |

## Hardware

```mermaid
flowchart LR
    Host[Host SPI] --> Loader[Loader and readback]
    Loader --> A[Engine A]
    Loader --> B[Engine B]
    Loader --> Rates[Engine enables at register 0x4D]
    Rates -.-> A
    Rates -.-> B
    RX[UART RX] --> Sync[Input synchroniser]
    Sync --> A
    Sync --> B
    Sync --> Capture[Edge timestamp]
    A --> AB[Two-byte FIFO]
    AB --> B
    B --> BA[Two-byte FIFO]
    BA --> A
    AB --> CRC[CRC-8]
    A --> GPIO[GPIO routing]
    B --> GPIO
    GPIO --> Bus[SPI or I²C]
```

Both engines execute the same instruction set from independent 32 × 16-bit stores. Each can read all eight pins and change its four output values and enables in a single instruction. The routing registers select which engine drives each pin and whether a high bit drives the line or releases it.

A blocked pin wait can fault both engines and release all outputs. The I²C example sets a 200 µs timeout per wait. If the two-byte FIFO fills, the default receiver drops the incoming byte and sets `TX_DROP_A` in STATUS. A sender that can observe UIO4 can use [one grant per frame](bridge/host.md#uart-flow-control-and-loss) to wait for space.

The default UART presets require `PUSHNB`. The earlier [routed design](docs/physical-design.md) faults on this instruction. Its original presets and the grant program use blocking `PUSH`.

The [peripheral example](bridge/programs/peripheral/README.md) demonstrates a programmable SPI endpoint. Its optional [abort recovery](bridge/programs/peripheral/README.md#abort-and-recovery) releases MISO on deselection and prevents an old response from reaching a new transaction. A request already queued for B still takes effect. The [software trace experiment](bridge/trace.md) records and replays model events, including dropped bytes.

## Try it

The cycle model, assembler and host frame generator need Python 3.10 or newer. Run these from the repository root.

```sh
python3 -m bridge.demo
python3 -m unittest bridge.test_i2c -v
python3 -m bridge.host uart-i2c
```

The first command reports SPI timing for `96 00 FF 53`. The second runs a simulated I²C target. The third prints the four-byte host frames needed to load the I²C preset. For a physical SPI adapter, see [verified loading](bridge/host.md).

Install GNU Make and Icarus Verilog to run the RTL suite. Add Yosys for the synthesised pair and cocotb for the Tiny Tapeout test.

```sh
make -C bridge test
make -C bridge chip-waves
make -C bridge gates
python3 -m pip install -r test/requirements.txt
make -C test
```

## Silicon and verification status

WireDuet targets the [Jane Street protocol emulator competition](https://blog.janestreet.com/protocol-emulator-asic-competition/) using the [Tiny Tapeout IHP template](https://github.com/TinyTapeout/ttihp-verilog-template/tree/3b87b05b738e62103995470f655c4d218d6407fb). The design requests 8 × 4 tiles on IHP CMOS5L with a 16.666 ns clock period.

| Check | Result |
| --- | --- |
| Model, assembler, host and RTL suite | 108 tests passed |
| [Engine rates](bridge/test_engine_rates.py) | Four rate combinations, 1 and 6 MHz SPI, UART grant, and I²C timeout boundaries |
| [FIFO formal verification](formal/README.md#fifo) | Unbounded safety proof passed, all 7 cover scenarios reached |
| [GPIO and SPI pin protection](formal/README.md#gpio) | Unbounded safety proof passed, all 11 cover scenarios reached |
| [Program memory and configuration](formal/README.md#program-memory) | Unbounded safety proof passed, all 19 cover scenarios reached |
| [Instruction engine formal verification](formal/README.md#instruction-engine) | Unbounded safety proof passed for both idle settings, all 35 cover scenarios reached |
| [Engine pair and SPI recovery](formal/README.md#engine-pair) | Unbounded safety proof passed, all 11 cover scenarios reached |
| Generic engine-pair netlist | 8 tests passed, including backpressure and canceled replies at all rates |
| [Tiny Tapeout cocotb test](test/README.md) | RTL smoke test at 60 MHz with both engines at 10 MHz |

### Previous physical build

These results apply to the [clock-fixed build](docs/physical-design.md) before `PUSHNB` and the engine enables. The updated design needs a new full GDS run and precheck before release.

| Check | Result |
| --- | --- |
| Tiny Tapeout cocotb test | Passed on the routed netlist with its original receiver |
| Routed netlist, extended local checks | 7 tests passed with the build's IHP models |
| [Physical layout](docs/physical-design.md) | GDS generated. Routing, Magic DRC, antenna checks and LVS passed. |
| Post-route setup and hold | Passed at 10 MHz in all three reported corners |
| [Clock tree](docs/physical-design.md#clock-fanout-fix) | Zero fanout, slew and capacitance violations in all three corners |
| [Tiny Tapeout precheck](https://github.com/SH4D0W074/wireduet/actions/runs/49823448774/job/153559124973) | All 10 checks passed, including KLayout DRC |

![Placement of the two instruction stores, registers and logic in the second physical build](bridge/placement.svg)

The layout uses **15.36% of the core** before filler. Four intermediate clock buffers reduced the root's fanout from 16 to 4. The [build report](docs/physical-design.md) compares the two layouts and their timing margins. See [how the tests work](docs/verification.md) and [synthesis commands](bridge/README.md#verification-and-synthesis).

The [verification workflow](.github/workflows/test.yaml) runs on pushes to `main` and pull requests. It saves the pin traces as downloadable artifacts.

### Fast physical check

The [diagnostic workflow](.github/workflows/physical.yaml) runs on pull requests that change `src/`, `info.yaml`, the checker or its workflow. It also supports manual dispatch. It routes the chip, extracts parasitics and checks setup, hold, fanout, slew and capacitance at all three corners. The job summary names violating pins. The artifact contains the routed netlist, DEF, reports and metrics, including diagnostic files when a check fails.

To repeat the [checks](tools/check_physical.py), extract the physical artifact or the full build's `GDS_logs` and run this from the repository root.

```sh
python3 tools/check_physical.py /path/to/extracted/runs/wokwi
```

For release candidates, run the [full GDS workflow](.github/workflows/gds.yaml) manually on the same revision. The fast check stops before GDS generation, Magic DRC, LVS, Tiny Tapeout precheck and gate-level simulation.

## License

[Apache License 2.0](LICENSE).
