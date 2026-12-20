# WireDuet transaction trace experiment

This software prototype observes the existing [cycle model](model.py) running
the UART receiver and I²C writer with a 10 MHz system clock and no
division. These traces retain the original timebase. The binary format is a proposal.
Hardware recording, storage depth and host register addresses remain open.

## Record and replay

Run these commands from the repository root with Python 3.10 or newer.

```sh
python3 -m bridge.replay record /tmp/clean.trace
python3 -m bridge.replay verify /tmp/clean.trace
python3 -m bridge.replay record /tmp/stretch.trace --stretch 1600
python3 -m bridge.replay dump /tmp/stretch.trace
python3 -m bridge.replay verify /tmp/stretch.trace
```

The last command intentionally exits with status 1. It reproduces every recorded
event, then reports loss of the third byte. At 10 MHz the extra
1,600 ticks hold SCL low for another 160 µs on the first address bit.

| UART byte and start tick | TX_DROP | Accepted PUSH | PULL | I²C data | STOP |
| --- | ---: | --- | --- | --- | ---: |
| 96 @ 20 | | 96 @ 849 | 96 @ 2716 | 96 | 2984 |
| 00 @ 889 | | 00 @ 1718 | 00 @ 3252 | 00 | 3520 |
| FF @ 1757 | 2586 | | | | |
| 53 @ 2625 | | 53 @ 3454 | 53 @ 3788 | 53 | 4056 |

At tick 2586 both FIFO slots are occupied. A's PUSHNB reports TX_DROP and
leaves the queue unchanged. It can then receive the fourth start on time.
The original blocking receiver still reproduces the silent substitution
of EA for 53 in the negative control.

Other `record` options include `--nack address` or `--nack data` for the first
write, `--stretch 3000` to exercise a timeout and `--capacity 10` to force
trace overflow. The Python [record function](trace_capture.py) accepts an
iterable of RX levels. Use `None` between bursts to reset execution with the
same programs. The reset boundary consumes no sample.

## What verification checks

1. [Decode](trace_codec.py) validates framing and expands timestamps. `dump`
   lists absolute ticks, event names, decimal sources and hexadecimal data.
2. [Replay](replay.py) feeds only external drive changes and reset boundaries
   into a fresh model through the exclusive end tick. The recorded pad levels,
   output enables, FIFO operations and protocol events must all match.
3. The checker independently decodes 115,200 baud 8N1 at ideal bit centres,
   follows the A→B FIFO in order and samples SDA on SCL rises. It checks writes
   to address 0x50, distinguishes both NACK phases and excludes the final
   SCL rise that prepares STOP. It pairs valid UART frames with transfers in
   order within each epoch. TX_DROP accounts for a frame without enqueueing it.

Exit 0 means the trace and translation agree, including correctly handled
rejections. Exit 1 flags a reproduced fault, incomplete transfer or translation
error. Exit 2 flags invalid input, overflow or a replay mismatch. Replay
requires the same firmware and routes. The stream has no embedded program
image or integrity checksum.

## Proposed version 1 words

Each big-endian word holds a 16-bit tick delta, 4-bit kind, 4-bit source
and 8-bit data, in that order. Unused fields are zero.

| Kind | Event | Source | Data |
| ---: | --- | --- | --- |
| 0 | EPOCH | 0 | Version 1, reset execution |
| 1 | WRAP | 0 | 0, advance to the next multiple of 65,536 ticks |
| 2 | PIN | 0 external before edge, 1 resolved pads after edge, 2 output enables after edge | Eight pin levels or enables |
| 3 | BLOCK | 0 A→B, 1 B→A | Byte on first stalled PUSH |
| 4 | PUSH | FIFO direction | Byte enqueued |
| 5 | PULL | FIFO direction | Old head consumed |
| 6 | NACK | 0 address, 1 data | 0 |
| 7 | DROP | FIFO direction | Rejected byte, annotates a same-tick PULL |
| 8 | FAULT | Faulting engine mask, A bit 0 and B bit 1 | Timeout mask |
| 9 | STOP | 0 | 0, I²C STOP on the pins |
| 10 | END | 0 | 0, first tick outside the capture |
| 11 | OVERFLOW | 0 | 0, capture invalid |
| 12 | TX_DROP | FIFO direction | Byte refused by PUSHNB on a full queue |

An EPOCH starts at tick zero and recurs on reset. Ticks stay monotonic.
WRAP has delta zero, preserves FIFO state and repeats across long idle gaps.
Each epoch begins with a complete pin snapshot. Further PIN words record
changes. Same-tick words carry zero additional delta. External inputs precede
A and B events, then DROP, pad and enable changes, then wire events.

Both engines use pre-edge FIFO occupancy. A simultaneous PULL reads the old
head. Full blocks PUSH even if PULL succeeds, and empty blocks PULL even if
PUSH succeeds. A retry emits a single PUSH on acceptance. A full queue
rejects PUSHNB even on a simultaneous PULL. Fault cancels
both issues and clears the queues. The stock reject branch identifies DROP
by the committed PULL's program counter. A data NACK causes no second PULL.

The recorder reserves its last word for END or a sticky OVERFLOW marker.
When full it ignores further events while both engines keep running.
The decoder rejects the entire overflowed stream, including a partial group
of simultaneous events. Any hardware proposal should likewise keep trace
capacity and host readout out of engine control and FIFO handshakes.

## Tests

```sh
python3 -m unittest bridge.test_replay -v
```

With Icarus Verilog on PATH the [tests](test_replay.py) also compare every
pad and output-enable sample against the existing package bench, starting
at the first execution edge. Its target applies external drives before each
edge and logs after it. The stretch timing here follows that convention.
FIFO commits come from the model. The package bench observes public pins only.
