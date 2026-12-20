# WireDuet pin-level smoke test

The same cocotb test drives the Tiny Tapeout pins in RTL and gate-level
simulation. It uses a 16.666 ns system clock and the host SPI port to program
both engines. It reads back the divide-by-six settings, a word from each
engine and a GPIO route, then sends four continuous UART bytes
with the host deselected. The [pin checker](../bridge/contract.py) verifies
SPI timing and bit order. The test also checks the output enables before
START, during the burst and after STOP.

Run from the project root with Icarus Verilog and GNU Make on your path.

```sh
python3 -m pip install -r test/requirements.txt
make -C test
```

For a functional gate-level run, set `PDK_ROOT` to the parent of the
`ihp-sg13cmos5l` directory. The Tiny Tapeout workflow supplies
`test/gate_level_netlist.v`. To use a different netlist, pass an absolute
path with `GATE_LEVEL_NETLIST`.

```sh
make -C test -B GATES=yes
```

For a local unplaced Yosys netlist with no I/O cells, point `CELL_DIR` at
the standard-cell Verilog directory and set `IO_MODEL=` to omit the pad models.

```sh
make -C test -B GATES=yes IO_MODEL= CELL_DIR="$IHP_STDCELL/verilog" \
  GATE_LEVEL_NETLIST="$PWD/bridge/build/chip-1.v"
```

The simulator writes `test/results.xml` and a public-pin waveform in
`test/tb.fst`. These functional tests do not verify timing closure.
