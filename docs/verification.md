# How WireDuet is verified

## Start at the pins

The [acceptance test](../bridge/contract.py) generates a continuous 115,200 baud burst at a 10 MHz sampling clock. It keeps fractional UART bit times across byte boundaries. Its SPI checker only sees chip select, clock and data. It rejects missing or extra transactions, incorrect bit order, late chip select and misplaced clock edges.

The first byte is `0x96`. Reversing the bit order changes the byte, which makes a shift-direction error visible. The next UART start overlaps the previous SPI transfer. This tests whether the engines actually make progress independently.

Run `python3 -m bridge.demo` to see the tick counts and `python3 -m bridge.waveform` to regenerate the timing plot in the README.

## Compare each layer

| Layer | Stimulus and observation |
| --- | --- |
| [Assembler](../bridge/test_assembler.py) and [host](../bridge/test_host.py) | Check literal word encodings, reject bad operands and stop the loader on a readback mismatch before START. |
| [Engine](../bridge/test_engine_rtl.py) | Compare register state, PC, counters, enables and transfers against the Python model every clock. Directed cases exercise the timeout boundaries. A seeded stream adds 1,024 random instructions. |
| [Engine formal proof](../formal/README.md#instruction-engine) | Check both idle settings against the instruction set for arbitrary instruction streams, including blocking retries, accepted and rejected PUSHNB offers, delays, final-sample timeouts, faults and reset. |
| [Two-byte FIFO](../formal/README.md#fifo) | Prove occupancy, flags and byte order against an independent queue model after reset. Generate seven witness traces for simultaneous requests, stalls, draining and reset. |
| [GPIO](../formal/README.md#gpio) | Prove pin selection, open-drain and push-pull behaviour, route write protection and release on reset, deselection, fault and STOP. The host and engine buses can take arbitrary values. |
| [Program memory](../formal/README.md#program-memory) | Prove write protection, bank isolation, reset and ERASE invalidation, STOP retention, host readback and valid instruction fetches across all 64 words. |
| [Engine pair](../bridge/test_pair_rtl.py) | Load both program stores through the shared parallel port. Compare each output tick during a burst of all 256 byte values. Check simultaneous queue transfers, stalled writes and restarts. |
| [I²C target](../bridge/test_i2c.py) | React to bus edges, acknowledge or reject a byte and hold the clock low. Check every byte value in the model, along with recovery from a rejection or stuck bus. |
| [Host port](../bridge/test_spi_rtl.py) | Vary frame lengths, interrupt a reply with reset and verify the read snapshot on the 16th falling edge. |
| [Complete chip](../bridge/test_chip_rtl.py) | Load both presets through SPI, decode output pins and inspect timestamp wrap, overrun, CRC, open-drain behaviour, timeout release and restart. Repeat on both IHP netlists. |
| [UART grants](../bridge/test_uart_grant.py) | Check a cooperating sender under backpressure and release on restart. |
| [Replay](../bridge/test_replay.py) | Reconstruct model transactions and identify loss or a changed trace. |
| [Tiny Tapeout test](../test/test.py) | Use the same cocotb test at the top-level pins for RTL, mapped cells and the routed netlist. |

Several tests reuse the assembler or firmware. Independent literal encodings and the pin checker's externally defined timings reduce the chance of accepting a mistake shared by the model and RTL. The [checker tests](../bridge/test_contract.py) deliberately corrupt traces to check that failures are detected.

## Independent engine speeds

The [60 MHz pin tests](../bridge/test_engine_rates.py) decode every SPI clock and data level with both engines fast, both divided and either mixed setting. They also check the 1 Mbaud receiver, grant behaviour and CRC. A 100 µs stretch must pass on the divided I²C controller and fault when the test forces full rate. The last two cases check the extra SCL hold boundary at 11,998 and 11,999 system clocks.

The [formal suite](../formal/README.md) covers 83 scenarios across five harnesses. It checks the rate register, divider phase and pause behaviour. The [pair proof](../formal/README.md#engine-pair) uses two real engines and both queues with unconstrained instruction streams. The [pair tests](../bridge/test_pair_rtl.py) also exercise loaded programs at all four rate combinations.

## SPI peripheral aborts

The [peripheral tests](../bridge/tests/peripheral/test_peripheral.py) probe MISO and READY after CS rises and before the next clock edge. They abort partial commands, blocked replies and partial readbacks, then send fresh commands on 10 and 60 MHz system clocks. A sweep around the local reply covers cancellation coincident with the FIFO handoff. A selected controller with a stalled clock and a missing UART response remain separate timeout tests.

## Reproduce the evidence

Run `make -C bridge test` with Icarus Verilog installed. Run `make -C formal` with [OSS CAD Suite](../formal/README.md) to reproduce the proofs and witness traces. See the [synthesis instructions](../bridge/README.md#verification-and-synthesis) for the pinned library, both CRC builds and timing estimates. The [cocotb guide](../test/README.md) covers local gate simulation.

The nominal library comparison uses table maxima on register paths. It excludes interconnect, clock skew, pad timing and hold checks. The simulation uses ideal pull-ups and zero cell delays. Neither demonstrates operation on a fabricated device. The [physical build report](physical-design.md) covers the routed design, timing and open issues.

## Design and AI assistance

The project uses two small engines to separate input sampling from output timing. The UART receiver can resume immediately after it pushes a complete byte. A one-entry return register lets the I²C firmware share the same bit loop between address and payload and fit in 31 words. The CRC unit observes accepted pushes so a stalled producer never counts a byte twice.

OpenAI Codex assisted with architecture exploration, Verilog and Python implementation, firmware, test generation, synthesis comparisons and documentation. The results come from local simulation, synthesis and the linked GitHub Actions jobs. The tests, reference code and build commands are included so the results can be reproduced and independently checked.
