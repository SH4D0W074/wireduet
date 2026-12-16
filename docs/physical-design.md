# WireDuet physical build 1

[GitHub Actions run 49796689799](https://github.com/SH4D0W074/wireduet/actions/runs/49796689799) built [commit 69e4c97](https://github.com/SH4D0W074/wireduet/tree/69e4c97f000bc03eaf192e3bfa1aee0c256c12f6) on 16 December 2026. The build used the default CRC-enabled design, the 8 × 4 floorplan, LibreLane 3.1.0rc1 and [IHP CMOS5L revision e73adb4](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/e73adb4045731ddec21634146d536380057f6a26). This is a digital implementation and simulation result. No silicon measurements are available.

## Placement

![WireDuet final placement. Program store B sits left of store A, with most other registers above them.](../bridge/placement.svg)

The map shows the final location of each cell in the DEF file. Register output names in the routed netlist identify each engine's instruction storage. Each store accounts for 544 flip-flops, including 32 that track which words have been loaded. Together the two stores use 1,088 of the chip's 1,443 flip-flops. The plot omits wiring, filler and decoupling cells. Use the run's `gds_render` artifact to inspect the routed layout.

| Quantity | Reported result |
| --- | ---: |
| Macro footprint | 1,724.16 × 710.64 µm |
| Core area | 1.20817 mm² |
| Non-fill standard-cell area | 0.185424 mm² |
| Core utilization before filler | 15.35% |
| Non-fill instances | 10,871 |
| Sequential cells | 1,443 |
| Filler and decoupling cells | 86,437 |
| Routed wire length | 437.09 mm |
| Vias | 64,107 |

The layout has room for more logic. Local routing, clock distribution and hold timing still need to be checked after any change. The total instance area after filling nearly equals the entire core by construction. The utilization figure uses the standard-cell area excluding filler.

## Timing

The delivered design targets **10 MHz**. Post-route static timing analysis used the template's default constraints, a 100 ns period, 20 ns input and output delays and 0.25 ns clock uncertainty. All three reported corners used nominal extracted interconnect. Setup and hold each had zero violating endpoints.

| Corner | Worst setup slack | Worst hold slack | Estimated internal clock limit |
| --- | ---: | ---: | ---: |
| Slow, 1.08 V, 125 °C | +57.674 ns | +0.6300 ns | 71.06 MHz |
| Typical, 1.20 V, 25 °C | +58.453 ns | +0.2487 ns | 111.97 MHz |
| Fast, 1.32 V, −40 °C | +58.909 ns | +0.0316 ns | 167.28 MHz |

The worst setup path runs from `rst_n` to `uio_oe[7]`. OpenSTA's clock limit covers internal paths. It does not guarantee operation through the external interface at that frequency. A faster design would require new constraints, a new physical run and retimed firmware. The smallest hold margin is about 32 ps.

### Open issue

In all three corners, `clkbuf_0_clk/X` drives 16 clock buffers on `clknet_0_clk`. The effective fanout limit in `checks.rpt` is **8**, stricter than the design-wide setting of 10. This is one distinct fanout violation. Max capacitance and max slew have zero violations. Revisit clock-tree buffering before increasing the clock target. No limits were relaxed for this run.

The five disconnected inputs are the unused host pins `ui_in[7:3]`. No critical pin is disconnected. The two RTL lint warnings refer to the intentionally unconnected registered `fault` outputs on the engines. The pair handles `fault_now` on the offending clock edge.

## Verification

The workflow took **1 h 54 min 55 s** from dispatch to the last job finishing. Precheck and gate-level simulation ran in parallel once the layout was ready.

- [GDS generation](https://github.com/SH4D0W074/wireduet/actions/runs/49796689799/job/153417905832) passed in 57 min 40 s. Magic's full design-rule check accounted for 41 min 33 s. The final reports show zero routing violations, Magic DRC errors, layout-versus-schematic errors and antenna violations.
- [Tiny Tapeout precheck](https://github.com/SH4D0W074/wireduet/actions/runs/49796689799/job/153455417795) passed all 10 checks in 57 min 7 s. KLayout's SG13CMOS5L design-rule check took 53 min 21 s. Its connectivity step produced no new log lines for 48 min 18 s. The other checks covered pin labels, zero-area shapes, layout structure, pins, boundaries, layers, cell names, analog pins and Verilog syntax.
- [Gate-level simulation](https://github.com/SH4D0W074/wireduet/actions/runs/49796689799/job/153455417724) passed in 1 min 3 s. The cocotb test loads the routed netlist through SPI, reads back configuration, verifies a four-byte UART-to-SPI burst and checks pin release on STOP.
- The [seven full-chip tests](../bridge/test_chip_rtl.py) also passed locally on the submission netlist and matching PDK models. They cover protocol switching, I²C ACK and NACK, stretching and timeout recovery, GPIO mapping, capture, rollover and CRC. Functional simulations use zero cell delays. The timing figures above come from static timing analysis.

## Inspect this build

Download `tt_submission`, `GDS_logs` and `precheck_reports` from the linked run while the artifacts are available. Extract each into a directory with the same name. The top-level GDS file is `tt_submission/tt_submission/tt_um_sh4d0w074_wireduet.gds`. Its SHA-256 digest is `8919b18d6d8aed5dca757d80f1d257f1168ff321ed62d413e7f70e860053474c`. The individual checks and their durations are in `precheck_reports/results.xml`.

The table lists the key files under `GDS_logs/runs/wokwi/`.

| File | What it shows |
| --- | --- |
| `final/metrics.csv` | Counts, area, timing, wiring and physical checks |
| `55-openroad-stapostpnr/summary.rpt` | Per-corner timing slack |
| `55-openroad-stapostpnr/frequencies.rpt` | Estimated internal clock limits |
| `55-openroad-stapostpnr/<corner>/checks.rpt` | Pin-level fanout violation |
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
