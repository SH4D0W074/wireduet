# WireDuet formal verification

Add the `bin` directory from [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build/releases/tag/2026-12-16)
to `PATH` for SymbiYosys, Yosys with Slang, `yosys-smtbmc` and Boolector.
From the repository root, run `make -C formal` for all five proofs.

| Command | Checks |
| --- | --- |
| `make -C formal fifo` | FIFO proof and seven cover scenarios |
| `make -C formal gpio` | GPIO and SPI pin protection proof with 11 cover scenarios |
| `make -C formal store` | Program memory, engine speed and SPI guard proof with 19 cover scenarios |
| `make -C formal engine` | Instruction engine proof and 35 cover scenarios |
| `make -C formal pair` | Engine pair, bidirectional queues and abort recovery with 11 cover scenarios |
| `make -C formal prove` | Unbounded safety for all five harnesses by induction |
| `make -C formal cover` | Witness traces for all five harnesses |

Each block has a proof directory and a cover directory under `formal/build/`.
For example, `gpio_cover/PASS` maps scenario names to `engine_0/trace*.vcd`
waveforms. If an assertion fails, inspect the corresponding proof log and
counterexample. CI saves the build directory in the `wireduet-formal` artifact.

## FIFO

Both directions of [the engine pair](../src/bridge_pair.v) use the same
[two-byte FIFO](../src/bridge_fifo.v). The proof checks one instance against
the [queue rules](../bridge/isa.md#clock-and-queue-rules).

The [harness](fifo/fifo_formal.sv) assumes synchronous reset on the first
rising edge only. Push, pop, data and all subsequent resets are unrestricted.
Reset discards queued bytes. The proof leaves the data output unconstrained
while empty.

The model tracks the last two accepted writes. The number still queued
determines which byte must be at the head. Acceptance depends on the model's
pre-edge count, so a DUT flag error cannot change the expected result.
The assertions check capacity, occupancy, both flags and the pending bytes.
The [SBY script](fifo/fifo.sby) exposes `used` and `tail` during verification
so induction can check the second byte even through a long stall.

| Bytes before simultaneous push and pop | Accepted requests | Bytes after |
| --- | --- | --- |
| 0 | Push only | 1 |
| 1 | Pop the old byte and store the new one | 1 |
| 2 | Pop only | 1 |

The cover task searches up to eight steps for these three cases, a blocked
push, a blocked pop, draining two distinct bytes and reset while full.
The proof checks ordering and retention between resets. A reader can stall
indefinitely, so delivery has no deadline.

## GPIO

The [GPIO harness](gpio/gpio_formal.sv) checks all eight pins through the
[chip top level](../src/tt_um_sh4d0w074_wireduet.v) and the
[GPIO module](../src/bridge_gpio.v). For every route, it selects the engine
and lane independently and checks the [pin behaviour](../bridge/host.md#gpio).

| Condition | Required pin behaviour |
| --- | --- |
| Inactive or route disabled | Release the pin (`uio_oe = 0`) |
| Source disabled | Release the pin except for guarded READY |
| Enabled push-pull | Drive the selected source value |
| Enabled open drain, source low | Drive low |
| Enabled open drain, source high | Release the pin |

Open-drain output data must always be zero. Reset, deselection (`ena = 0`)
and faults each disable all outputs immediately. A committed STOP releases
the pins on its clock edge. Only a valid write while stopped can change an
individual route. Reset and deselection clear all routes on the clock edge.

The SPI guard at `0x4e` overrides normal routing on two pins. When enabled,
high CS on UIO0 immediately disables the MISO driver on UIO3 and forces the
READY data output on UIO4 low. While active, UIO4 with route `0x11` keeps its
driver enabled through engine A's restart. The harness checks these rules
against the raw pin level, independently of clock enables and SCK.

The [SBY script](gpio/gpio.sby) keeps the real route registers, command
decoder, run control and pin wiring. It allows arbitrary outputs from the
SPI host, engine pair, capture and CRC blocks. The proof needs no initial
reset. Only the covers require a sampled reset. Within ten steps they show
two pins sharing a source at both levels, both engines driving separate pins,
a disabled route, a disabled source and the four causes of release. Two
more witnesses show CS suppressing active MISO and READY requests and
READY remaining driven low when A drops its enable.

These traces illustrate the GPIO interface. The proof does not establish
which SPI frames or programs produce those signals, or how external pull-ups
and pad delays affect the physical pins.

## Program memory

The [store harness](store/store_formal.sv) checks both 32 × 16-bit
[program stores](../src/bridge_store.v) through the
[engine pair](../src/bridge_pair.v) and the host
[command decoder](../src/tt_um_sh4d0w074_wireduet.v).
On the first rising edge it assumes reset and samples an arbitrary
five-bit offset. It tracks that offset in both banks from then on.
Since every offset is possible, the proof covers all 64 words.

The reference model uses [host commands](../bridge/host.md#wire-format)
to track the run request, the last accepted word in each bank and whether
that word is valid. It checks the stored state even when neither program
counter selects the watched offset.

| Operation | Required behaviour |
| --- | --- |
| Stopped WRITE | Only the addressed bank and word can change. Writing zero sets the valid bit. |
| Stopped READ | Return the last accepted word, or zero if invalid, before the frame commits. |
| Running | Each PC selects its own bank. Check validity and every bit of each valid instruction. Host program reads return zero. |
| WRITE or ERASE while running | Preserve both programs, including after an execution fault until STOP. |
| STOP | Retain both programs and allow inspection. |
| Reset, deselection or valid stopped ERASE | Invalidate both banks on the clock edge. Raw RAM data may remain. |

The [SBY script](store/store.sby) uses Slang to inspect memory without
changing the RTL. It checks the SPI and engine port connections, then lets
host commands, program counters and engine fault signals vary freely.
A second instance tests the parallel write guard with the host filter
bypassed. The proof ends at the instruction and valid signals. SPI framing
and execution of the fetched instruction are outside its scope.

Eleven memory covers include distinct words at the same offset, independent
PCs, a written zero beside an invalid word, a running read, an overwrite,
a rejected write followed by STOP and readback, a faulted write attempt,
a rejected ERASE and all three ways to invalidate the stores.

### Engine speeds

The same harness tracks the two speed bits at `0x4d` from host commands.
Only a stopped write with all reserved bits zero can change them. Invalid
writes set the command error flag. Reads return the setting even during a
run. Reset or deselection clears it, while STOP and ERASE preserve it.

An independent countdown checks the enable at each engine port. Both
engines tick on the first running edge. Each selected engine then skips
five system edges between ticks. A stop, reset or execution fault clears
both engines even during a pause and rearms the shared phase.
Four additional covers show each mixed speed, two slow
engines resuming together, and readback after a rejected live write.

### SPI guard

The harness models the enable bit at `0x4e` independently of the decoder.
The same write protection, reset and retention rules apply as for engine
speeds. A separate history of UIO0 samples checks the rising CS edge after
two synchroniser stages. The guarded edge resets A and suppresses its
instruction tick. B keeps its normal tick and shared reset. Four covers
show rejected live and reserved-bit writes and an abort on either an
enabled or a skipped A tick. This harness checks the engine inputs while
abstracting the engine outputs.

## Instruction engine

The [engine harness](engine/engine_formal.sv) checks the
[RTL](../src/bridge_engine.v) for both idle control values used by the
pair. It assumes reset on the first clock edge. Every subsequent reset,
instruction word, validity bit, synchronised pin value and FIFO input
is unrestricted. The tick input can change on any system edge, including
during reset.

The reference model decodes the [instruction encodings](../bridge/isa.md#binary-format)
independently, including the reserved bits and the separate JMP, CALL
and RET forms. It checks transfer strobes and fault causes on the issuing
edge, then compares the resulting state on the next cycle.

| Area | What the proof checks |
| --- | --- |
| Control flow | PC and link wrap, both branch outcomes, nested calls, returns and loop counts from 1 to 16 |
| Data and pins | Input and output bit order, byte loads, controls, output enables and DRIVE updates |
| FIFO | Blocked operations hold state. PUSH and PULL transfer once on acceptance. WAITRX leaves the byte queued. |
| PUSHNB | A ready FIFO receives one write. A full FIFO causes one drop pulse. Both outcomes advance the PC, preserve the byte and apply the programmed delay. |
| Paused engine | A skipped edge suppresses transfers, drops and new faults. State and pin outputs hold unless reset takes priority. |
| Timing | Delay ticks suppress issue and fetch faults. Only missed pin samples spend a wait budget. |
| Faults | Unloaded words, bad encodings, inactive LOOP and expired waits park outputs. Reset clears the latched fault. |

The model counts missed samples upward and checks the RTL countdown
against the remaining budget on every cycle. A zero limit disables expiry.
For a repeated WAIT, matching on the last sample reloads the limit.
Missing on that sample raises the timeout, even when reset clears the
engine on the same edge.

The cover task searches up to 12 steps for short examples, including both
outcomes of a two-sample wait and the first decrement from 4095. It also
shows a paused offer, pull and expiring wait resuming, and a reset releasing
driven pins on a skipped edge. The inductive proof applies to all delay
and timeout lengths. The traces drive
the instruction port directly. They do not establish that a particular
program reaches each state or that a stalled peripheral eventually responds.
The [pair](../src/bridge_pair.v) handles fault propagation between engines
outside this proof. Pair-level CRC updates and sticky drop flags in the
top level are checked separately in simulation.

## Engine pair

The [pair harness](pair/pair_formal.sv) checks both engines and both FIFOs
together. It assumes reset on the first edge. The [SBY script](pair/pair.sby)
replaces only the program stores with arbitrary instruction words and valid
bits. This lets the proof consider any stream, including invalid fetches.
The store proof separately checks program loading and fetch.

Independent queue models check acceptance, capacity, head and tail order,
delivery into each engine's shift register and the A-to-B CRC event.
The harness checks that a fault cancels both offers and clears both queues,
that STOP clears the latched cause and that execution can restart.

For the SPI target it reconstructs CS edges from the pin samples. It tracks
an accepted request through completion or cancellation. A rising CS restarts
A and flushes the reply FIFO. While waiting for a canceled reply, A cannot
push a fresh byte or read a stale one. B can finish the committed operation.
The witnesses include a reply coincident with deselection and a late reply
followed by a fresh push. These are safety checks. A response from the
external UART peer and the firmware's one-reply contract are outside the proof.
