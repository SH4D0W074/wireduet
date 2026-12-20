# Two programs, one instruction set

Each engine has a private 32 × 16-bit program store and issues at most one
instruction per enabled tick. The engines exchange bytes through two FIFOs, one
per direction. See [the examples](README.md) for pin timing and the
[host interface](host.md) for loading, routing and diagnostics.

## Example programs

**Engine A — [receive UART](programs/uart_rx.asm)**

```text
repeat:
    wait for RX low
    check again half a bit later
    if RX is high, restart                         # short pulse
    sample eight data bits, one bit apart, LSB first
    check the stop bit one bit later
    if RX is low, wait for high and restart       # discard bad frame
    offer the byte once, flag a loss if the queue is full
```

**Engine B — [send SPI](programs/spi_tx.asm)**

```text
hold CS_n high and SCK low
repeat:
    take one byte from the other engine, waiting if empty
    for each bit, MSB first:
        drive CS_n low, SCK low and the next data bit together
        after five ticks raise SCK, keeping data stable
        spend the next five ticks holding SCK high and looping
    lower SCK, hold CS_n low for five more ticks, then release CS_n
```

**Engine B alternative — [send I²C](programs/i2c_tx.asm)**

```text
set a 2,000-tick limit on each pin wait
repeat:
    release SDA and SCL, wait for a queued payload and an idle bus
    load the address byte 0xa0 and generate START
    call send, then check the address ACK
    consume one queued payload
    if the address was accepted, call send again and check the data ACK
    pulse the NACK output on either rejection
    generate STOP

send:
    send eight bits MSB first, waiting for SCL high on each bit
    release SDA, clock the ACK bit and return with SCL high
```

## What the loops require

| Requirement | Mechanism |
| --- | --- |
| Find a start bit, reject glitches and check the stop bit | `WAIT` stalls on an input level. `BR` tests it once. |
| Visit exactly eight bits with predictable timing | `COUNT` and `LOOP` use a local counter. `JMP` repeats the frame. |
| Assemble and serialise a byte in different bit orders | `IN` and `OUT` share one 8-bit shift register per engine. |
| Change MOSI and SCK together while keeping CS_n asserted | `OUT` changes data and controls on the same edge. `SET` changes only controls. |
| Transfer each complete byte exactly once | `PUSH` and `PULL` stall on full and empty queues. Queue occupancy provides the wake-up event. |
| Maintain sampling time behind a stalled consumer | `PUSHNB` attempts once. A rejected offer sets a sticky flag for the host. |
| Change direction and value on the same clock | `DRIVE` updates all four values and enables together. |
| Preserve a queued payload while sending the I²C address | `WAITRX` waits without consuming. `LDI` supplies the address. |
| Share a byte sender between address and data | `CALL` and `RET` use one return register. |
| Recover from stuck pins | `TIMEOUT` limits pin waits. The host can restart after a fault. |

Each engine has a 5-bit PC, a 5-bit return address, one loop counter, a
delay counter, a pin-wait limit and countdown, one byte register and
four output values with individual enables. Both engines fetch in parallel.

## Binary format

Bits 15–12 hold the opcode. The usual format has a four-bit argument
in bits 11–8 and an eight-bit delay or destination in bits 7–0. The table
specifies the exceptions. Destinations are word addresses 0–31. Unused
bits must be zero. Opcodes 0 and F are illegal. The [assembler](assembler.py)
accepts whitespace-separated operands, `#` comments and case-sensitive
labels naming the next instruction. An optional trailing `[extra_ticks]`
sets a delay of 0–255 on WAIT, COUNT, IN, PUSH, PUSHNB, PULL, OUT, SET and WAITRX.
DRIVE accepts 0–15 extra ticks. All other instructions take no delay.

| Hex | Assembly | Argument | Behaviour on the issuing tick |
| --- | --- | --- | --- |
| 1 | `WAIT pin level` | `2 × pin + level` | Advance only when the synchronised input matches. |
| 2 | `BR pin level label` | `2 × pin + level` | Jump if the sampled input matches, otherwise advance. |
| 3 | `COUNT n` | `n − 1` | Load 1 to 16 iterations. |
| 4 | `IN pin order` | `2 × pin + lsb` | Shift one sampled bit into the byte register. |
| 5 | `LOOP label` | 0 | Decrement the count and branch if the result is nonzero. |
| 6 | `PUSH` | 0 | Enqueue the byte for the other engine, preserving the register. |
| 6 | `PUSHNB` | 1 | Enqueue if ready, otherwise report a drop. Advance and apply the delay in either case. Preserve the byte register. |
| 7 | `PULL` | 0 | Consume the oldest incoming byte into the register. |
| 8 | `OUT order controls` | `8 × lsb + controls` | Drive a bit and all three control outputs, then shift with zero fill. |
| 9 | `SET controls` | `controls` | Set all three controls and hold the data output. |
| A | `JMP label` | 0 | Jump unconditionally. |
| A | `CALL label` | 1 | Save PC + 1 modulo 32 and jump. A nested call overwrites the return address. |
| A | `RET` | 2 | Jump to the return register. Bits 7–0 must be zero. |
| B | `DRIVE values enables` | `values` | Set output values and enables together. Bits 7–4 hold enables and bits 3–0 hold delay. Preserve the byte register. |
| C | `TIMEOUT n` | Part of `n` | Bits 11–0 set the per-WAIT limit, 0–4095 ticks. Zero disables it. |
| D | `LDI byte` | 0 | Load bits 7–0 into the byte register. |
| E | `WAITRX` | 0 | Advance only when the incoming FIFO has data. Leave it queued. |

Pins index the eight synchronised inputs. The order flag is 1 for `LSB`
and 0 for `MSB`. For LSB-first input, shift right and insert at bit 7.
For LSB-first output, drive bit 0 and shift right. MSB-first reverses
those directions. For example, `OUT MSB 0b000 [4]` encodes as `0x8004`.

Output bit 0 is data. Bits 1–3 are controls 0–2. `SET` and `OUT` preserve
the enables. For example, `DRIVE 3 7` encodes as `0xb370`, enables the
lowest three outputs, sets data and control 0 high and sets control 1 low.
With the I²C routes this releases both bus lines and deasserts NACK.

## Clock and queue rules

* Both engines tick on the first running edge. Each set bit of register
  `0x4D` makes the corresponding engine tick every sixth system edge after
  that. A clear bit selects every edge. STOP resets the shared phase.
* An enabled engine sees the external input from two **system clocks**
  earlier and the queue state before the edge. The synchronisers, host and
  timestamp counter use the full clock. Short pulses can fall between engine ticks.
* Between engine ticks, instructions, output values, enables, delays and
  wait budgets hold. Transfer and drop strobes stay low. A reset, STOP or
  peer fault still clears execution on that system edge.
* An instruction with delay `d` commits its effects at issue and the next
  instruction can issue at `t + 1 + d`. Both outcomes of any branch cost
  one tick. A stalled instruction retries every tick, with no effects or delay
  until it succeeds. There is no branch penalty in this model.
* Each direction has an independent two-byte FIFO. A push to an empty queue
  becomes readable on the reader's next tick. A full queue stalls PUSH and rejects PUSHNB
  even if a pull frees space that tick. A queue with one byte can accept
  both transfers together. The rejected PUSHNB raises `tx_drop` for that
  edge without a FIFO write or CRC update. [STATUS bits 10 and 11](host.md)
  retain these events. A fault on the same edge cancels both offers.
* The optional [SPI+READY guard](programs/peripheral/README.md#abort-and-recovery)
  reserves one reply per request. After A commits a PUSH, its next PUSH
  waits for B to send the response. A synchronised CS rising edge restarts
  A, clears the B-to-A queue and discards any outstanding response. It
  leaves B and the A-to-B queue running. Use blocking PUSH in this mode.
* A nonzero `TIMEOUT n` persists until changed or execution is reset.
  Each `WAIT` starts with the full budget. A match on sample `n` succeeds.
  A miss on that sample faults. Post-match delays and FIFO stalls on
  `PUSH`, `PULL` or `WAITRX` do not spend that budget.
* Runtime reset (`run=0` on the pair) empties queues, clears the PC, link,
  counters, timeout limit, byte and output enables, primes the input
  synchroniser high and restores idle values. It retains programs.
  Cold reset also invalidates both program stores.
* Unloaded fetches, unsupported opcodes, nonzero reserved bits, inactive
  `LOOP` and expired waits fault. The pair synchronously clears both engines
  and queues on that edge and releases the pins. The execution fault and
  any timeout flags stay high until STOP or reset. The model raises
  `WaitTimeout` for a timeout and `RuntimeError` for other execution errors.

## Timing budget at 10 MHz

**UART.** One bit is about 86.806 ticks. Take the first synchronised low as
tick 0. The start check issues at 43. `COUNT 8 [85]` at 44 puts the first
sample at 130. Each `IN [85]` plus `LOOP` costs 87 ticks, so sample eight
is at 739 and the stop check is at 826. `PUSHNB` issues at 827. With an idle
consumer, `PULL` issues at 828, `COUNT` at 829 and the first `OUT` at 830.
Allow two system clocks for input synchronisation and up to five more
before the next divided engine tick. The instruction offsets above assume
both engines advance together.
The ordinary receiver is back at WAIT by tick 829 even when full, before
the next nominal start at 868 or 869. For a continuous full interval of
`T` clock ticks this bounds lost valid frames by `ceil(T / 868)` at the
specified baud rate. Each loss corresponds to exactly one rejected offer.
Sustained overload has no fixed total bound. These bounds exclude frames
discarded on an execution fault, reset, STOP or downstream NACK.

The [grant receiver](programs/uart_rx_grant.asm) shortens the initial
WAIT delay to 41 and deasserts grant at tick 42. The sample offsets stay
the same. A blocking PUSH holds the byte until space is available. Only
then does A issue the next [per-frame grant](host.md#uart-flow-control-and-loss).

**SPI.** Relative to the first `OUT`, each ten-tick bit uses five ticks
for `OUT [4]`, four for `SET [3]` and one for `LOOP`. The eighth loop exits
on tick 79. The final `SET [4]` lowers SCK on tick 80 and the idle `SET`
releases CS_n on tick 85. There is no FIFO access inside a transaction.

**I²C.** In the data loop, `SET 0 [2]` takes three ticks and `OUT MSB 0 [12]`
takes thirteen. SCL stays low for sixteen ticks. `SET 1` releases SCL.
With ideal pull-ups and a 10 MHz system clock, `WAIT 2 1` sees high three
ticks after release. With a 60 MHz clock and B divided by six, it sees
high on the next engine tick. The [loader](host.py) increases the data and
ACK delays from five to seven ticks and the STOP delay from eight to ten.
The data loop retains ten high ticks and sixteen low ticks. Stretching
extends the period. The first wait sample and the 2,000-sample budget
stay unchanged.
ACK, START and STOP have separate schedules.

Simulation checks these schedules. The [earlier routed design](../docs/physical-design.md)
predates PUSHNB and the TX drop flags.
