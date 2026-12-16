# WireDuet physical build 2

[GitHub Actions run 49823448774](https://github.com/SH4D0W074/wireduet/actions/runs/49823448774) built [commit 51ccf3b](https://github.com/SH4D0W074/wireduet/tree/51ccf3b8bfaedcbe4ae6b00d582259baff56012f) on 16 December 2026. Both builds used the CRC-enabled design, the 8 × 4 floorplan, LibreLane 3.1.0rc1 and [IHP CMOS5L revision e73adb4](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/e73adb4045731ddec21634146d536380057f6a26). These results come from layout analysis and simulation. No silicon measurements are available.

## Clock fanout fix

The [first build](https://github.com/SH4D0W074/wireduet/blob/b6b5ceafcdf78131fe90fb6d264c884fced50947/docs/physical-design.md) passed Tiny Tapeout precheck, but OpenSTA reported one fanout violation at all three corners. The root output `clkbuf_0_clk/X` drove 16 loads on `clknet_0_clk`. The effective limit on that output was 8, stricter than the design-wide setting of 10.

The only change to the resolved configuration was [`CTS_DISTANCE_BETWEEN_BUFFERS`](../src/config.json). Setting the [OpenROAD buffer spacing](https://openroad.readthedocs.io/en/latest/main/openroad/cts/README.html) to 200 µm added four intermediate buffers. Each one drives four of the original branches. The RTL, clock period and electrical limits stayed the same.

![Before and after clock routing. The root now drives four intermediate buffers, each connected to four original branches.](../bridge/clock-fanout.svg)

The diagram shows routed metal centerlines from both final DEF files at the same scale. Symbols are enlarged for readability. The length in amber covers only the wire driven directly by the root. Including the four new branches in green, the displayed wiring increased from 1.615 mm to 1.772 mm.

| Post-route measurement | [Build 1](https://github.com/SH4D0W074/wireduet/actions/runs/49796689799) | Build 2 |
| --- | ---: | ---: |
| Direct loads on the root buffer | 16 | 4 |
| Most loads on any clock buffer | 16 | 8 |
| Clock buffers | 230 | 234 |
| Flip-flops clocked | 1,443 | 1,443 |
| Fanout violations per corner | 1 | 0 |
| Worst hold slack | +31.6 ps | +112.0 ps |
| Worst setup slack | +57.674 ns | +57.650 ns |
| Routed wire length | 437.09 mm | 438.42 mm |

The final DEF and gate-level netlist agree on all 234 clock subnets. The three timing reports also show zero maximum capacitance and maximum slew violations.

## Placement

![WireDuet final placement. Program store B sits left of store A, with most other registers above them.](../bridge/placement.svg)

The map shows the final location of each cell in the DEF file. Register output names in the routed netlist identify each engine's instruction storage. Each store accounts for 544 flip-flops, including 32 that track which words have been loaded. Together the two stores use 1,088 of the chip's 1,443 flip-flops. The plot omits wiring, filler and decoupling cells. Use the run's `gds_render` artifact to inspect the routed layout.

| Quantity | Reported result |
| --- | ---: |
| Macro footprint | 1,724.16 × 710.64 µm |
| Core area | 1.20817 mm² |
| Non-fill standard-cell area | 0.185541 mm² |
| Core utilization before filler | 15.36% |
| Non-fill instances | 10,875 |
| Sequential cells | 1,443 |
| Filler and decoupling cells | 86,423 |
| Routed wire length | 438.42 mm |
| Vias | 64,075 |

The layout has room for more logic. Local routing, clock distribution and hold timing still need to be checked after any change. The total instance area after filling nearly equals the entire core by construction. The utilization figure uses the standard-cell area excluding filler.

## Timing

The delivered design targets **10 MHz**. Post-route static timing analysis used the template's default constraints, a 100 ns period, 20 ns input and output delays and 0.25 ns clock uncertainty. All three reported corners used nominal extracted interconnect. Setup and hold each had zero violating endpoints.

| Corner | Worst setup slack | Worst hold slack | Estimated internal clock limit |
| --- | ---: | ---: | ---: |
| Slow, 1.08 V, 125 °C | +57.650 ns | +0.6282 ns | 70.56 MHz |
| Typical, 1.20 V, 25 °C | +58.440 ns | +0.3034 ns | 110.64 MHz |
| Fast, 1.32 V, −40 °C | +58.898 ns | +0.1120 ns | 166.46 MHz |

The worst setup path runs from `rst_n` to `uio_oe[6]`. OpenSTA's clock limit covers internal paths. It does not guarantee operation through the external interface at that frequency. A faster design would require new constraints, a new physical run and retimed firmware.

### Other warnings

The five disconnected inputs are the unused host pins `ui_in[7:3]`. No critical pin is disconnected. The two RTL lint warnings refer to the intentionally unconnected registered `fault` outputs on the engines. The pair handles `fault_now` on the offending clock edge.

## Verification

The first attempt timed out downloading the process kit before synthesis. The retry used the same commit and configuration and took 1 h 37 min 51 s. Precheck and gate-level simulation ran in parallel once the layout was ready.

- [GDS generation](https://github.com/SH4D0W074/wireduet/actions/runs/49823448774/job/153514588042) passed in 56 min 32 s. Magic's design-rule check accounted for 40 min 34 s. The final reports show zero routing violations, Magic DRC errors, layout-versus-schematic errors and antenna violations.
- [Tiny Tapeout precheck](https://github.com/SH4D0W074/wireduet/actions/runs/49823448774/job/153559124973) passed all 10 checks in 41 min 9 s. KLayout's SG13CMOS5L design-rule check took 39 min 13 s.
- [Gate-level simulation](https://github.com/SH4D0W074/wireduet/actions/runs/49823448774/job/153559124844) passed in 42 s. The cocotb test loads the routed netlist through SPI, reads back configuration, verifies a four-byte UART-to-SPI burst and checks pin release on STOP.
- The [seven full-chip tests](../bridge/test_chip_rtl.py) also passed locally on the submission netlist and matching PDK models. They cover protocol switching, I²C ACK and NACK, stretching and timeout recovery, GPIO mapping, capture, rollover and CRC. Functional simulations use zero cell delays. The timing figures above come from static timing analysis.

## Inspect this build

Download `tt_submission`, `GDS_logs` and `precheck_reports` from the successful attempt while the artifacts are available. Extract each into a directory with the same name. The top-level GDS file is `tt_submission/tt_submission/tt_um_sh4d0w074_wireduet.gds`. Its SHA-256 digest is `1f8422f331fae76609f6fe1f6c5453226c94c0323e7145d89d4ac2aa13f2a052`. The individual checks and their durations are in `precheck_reports/results.xml`.

Use the submission artifact to check fanout independently of the workflow status. The first command should show zero violations overall and in each corner. The second should show the four buffer inputs connected directly to the root output.

```sh
grep '^design__max_fanout_violation__count' tt_submission/tt_submission/stats/metrics.csv
grep -F '.A(clknet_0_clk)' tt_submission/tt_submission/tt_um_sh4d0w074_wireduet.v
```

The table lists the key files under `GDS_logs/runs/wokwi/`.

| File | What it shows |
| --- | --- |
| `final/metrics.csv` | Counts, area, timing, wiring and physical checks |
| `final/def/*.def` | Routed connections on each clock subnet |
| `35-openroad-cts/cts.rpt` | Clock buffer count and cell types |
| `55-openroad-stapostpnr/summary.rpt` | Per-corner timing slack |
| `55-openroad-stapostpnr/frequencies.rpt` | Estimated internal clock limits |
| `55-openroad-stapostpnr/<corner>/checks.rpt` | Fanout, capacitance and slew violation counts |
| `62-magic-drc/runtime.txt` | Duration of the full Magic check |
| `72-misc-reportmanufacturability/manufacturability.rpt` | Antenna, LVS and DRC summary |

To regenerate the placement map, run the following command from the repository root with Python 3.10 or newer. Adjust the path if you extracted the artifacts elsewhere. The [generator](../bridge/placement.py) checks the cell count and area against the final metrics before writing `bridge/placement.svg`.

```sh
python3 -m bridge.placement GDS_logs/runs/wokwi/final
```

To repeat the extra functional tests, set `IHP_STDCELL` to the pinned PDK's `ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell` directory. Run from the repository root with Icarus Verilog and Python on the path.

```sh
export BRIDGE_CHIP="$PWD/tt_submission/tt_submission/tt_um_sh4d0w074_wireduet.v"
export BRIDGE_CELL_MODELS="$IHP_STDCELL/verilog/sg13cmos5l_udp.v:$IHP_STDCELL/verilog/sg13cmos5l_stdcell.v"
BRIDGE_EXPECT_CRC=1 python3 -m unittest bridge.test_chip_rtl -v
```
