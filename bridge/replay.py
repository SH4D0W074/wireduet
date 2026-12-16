"""Record or verify a software-only trace of the stock UART-to-I²C demo."""

import argparse
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from itertools import groupby, zip_longest
from pathlib import Path

from .contract import BAUD, CLOCK_HZ, uart_stimulus
from .model import FIFO_DEPTH
from .trace_capture import ADDRESS, DATA, EXTERNAL, PADS, RX, SCL, SDA, Capture, record
from .trace_codec import Event, Kind, decode


def _verify_model(events):
    """Replay just external drives and resets. Compare every resulting event."""
    sim = Capture()
    external = None
    for event in events:
        while sim.tick < event.tick:
            if external is None:
                raise ValueError(f"missing external levels at tick {sim.tick}")
            sim.step(external)
        if event.kind == Kind.EPOCH:
            sim.reset()
            external = None
        elif event.kind == Kind.PIN and event.source == EXTERNAL:
            external = event.data

    for expected, actual in zip_longest(events, decode(sim.finish())):
        if expected != actual:
            raise ValueError(f"replay mismatch, recorded {expected}, reproduced {actual}")


def _uart(events, end):
    """Decode valid 8N1 frames at ideal bit centres, independently of engine A."""
    times, levels = [], []
    for event in events:
        if (event.kind == Kind.PIN and event.source == EXTERNAL
                and (not levels or levels[-1] != event.data & RX)):
            times.append(event.tick)
            levels.append(event.data & RX)
    available = 0
    for start, level in zip(times, levels):
        if level or start < available:
            continue
        centres = [start + (2 * n + 1) * CLOCK_HZ // (2 * BAUD) for n in range(10)]
        if centres[-1] >= end:
            break
        bits = [levels[bisect_right(times, t) - 1] for t in centres]
        if not bits[0]:
            available = centres[-1] + 1
            if bits[-1]:
                yield start, sum(bit << n for n, bit in enumerate(bits[1:9]))


@dataclass
class Transfer:
    block: Event | None = None
    push: Event | None = None
    pull: Event | None = None
    nack: Event | None = None
    drop: Event | None = None
    wire: int | None = None
    stop: Event | None = None
    tx_drop: Event | None = None


@dataclass
class Report:
    uart: list[tuple[int, int]]
    transfers: list[Transfer]
    fault: Event | None

    def errors(self):
        if self.fault:
            cause = "timeout" if self.fault.data else "execution fault"
            yield f"{cause} at tick {self.fault.tick}, engine mask {self.fault.source}"
        for n, (rx, tx) in enumerate(zip_longest(self.uart, self.transfers), 1):
            if rx and tx and tx.tx_drop:
                yield (f"frame {n} UART {rx[1]:02X} lost at tick {tx.tx_drop.tick}, "
                       f"FIFO full (offered {tx.tx_drop.data:02X})")
                continue
            if rx is None or tx is None or tx.push is None:
                yield f"frame {n} has no matching UART/PUSH pair"
                continue
            if rx[1] != tx.push.data:
                yield (f"frame {n} UART {rx[1]:02X} differs from PUSH "
                       f"{tx.push.data:02X} at tick {tx.push.tick}")
            if not tx.stop:
                yield f"frame {n} did not reach STOP"
            elif not tx.drop and tx.wire != tx.push.data:
                yield f"frame {n} I²C data differs from PUSH"


def _analyse(events, end):
    """Correlate one execution epoch, including rejected and unfinished writes."""
    transfers = []
    queue = deque()
    blocked = active = fault = None
    pads = 0xff
    bits = None
    for tick, group in groupby(events, lambda event: event.tick):
        used = len(queue)  # Both engines see the pre-edge occupancy.
        for e in group:
            if e.kind == Kind.BLOCK:
                if used != FIFO_DEPTH or blocked:
                    raise ValueError(f"unexpected BLOCK at tick {tick}")
                blocked = Transfer(block=e)
                transfers.append(blocked)
            elif e.kind == Kind.TX_DROP:
                if used != FIFO_DEPTH or blocked:
                    raise ValueError(f"unexpected TX_DROP at tick {tick}")
                # Keep this UART frame aligned without changing the queue.
                transfers.append(Transfer(tx_drop=e))
            elif e.kind == Kind.PUSH:
                if used == FIFO_DEPTH or (blocked and blocked.block.data != e.data):
                    raise ValueError(f"invalid PUSH at tick {tick}")
                if blocked is None:
                    blocked = Transfer()
                    transfers.append(blocked)
                blocked.push = e
                queue.append(blocked)
                blocked = None
            elif e.kind == Kind.PULL:
                if not used or active or queue[0].push.data != e.data:
                    raise ValueError(f"FIFO mismatch at tick {tick}")
                active = queue.popleft()
                active.pull = e
            elif e.kind == Kind.DROP:
                if not active or active.pull.tick != tick or active.pull.data != e.data:
                    raise ValueError(f"DROP without matching PULL at tick {tick}")
                active.drop = e
            elif e.kind == Kind.PIN and e.source == PADS:
                if pads & e.data & SCL and pads & SDA and not e.data & SDA:
                    bits = ""
                elif bits is not None and e.data & SCL and not pads & SCL:
                    bits += "1" if e.data & SDA else "0"
                pads = e.data
            elif e.kind == Kind.NACK:
                # WAITRX leaves the address-phase payload at the queue head.
                target = active
                if e.source == ADDRESS:
                    target = queue[0] if queue else None
                if not target:
                    raise ValueError(f"NACK without payload at tick {tick}")
                target.nack = e
            elif e.kind == Kind.STOP:
                # The last SCL rise prepares SDA low for STOP. A rejected
                # address has no data phase. A rejected data byte is on wire.
                if not active or not bits:
                    raise ValueError(f"STOP without payload at tick {tick}")
                rejected = active.nack is not None and active.nack.source == ADDRESS
                ack = "1" if active.nack else "0"
                if (bool(active.drop) != rejected
                        or not bits.startswith("10100000" + str(int(rejected)))
                        or len(bits) != (10 if rejected else 19) or bits[-2:] != ack + "0"):
                    raise ValueError(f"invalid I²C transaction at tick {tick}")
                active.wire = None if rejected else int(bits[9:17], 2)
                active.stop = e
                active = bits = None
            elif e.kind == Kind.FAULT:
                fault = e
                queue.clear()
    return Report(list(_uart(events, end)), transfers, fault)


def replay(blob: bytes) -> list[Report]:
    """Reject incomplete or non-reproducible captures before reporting translation."""
    events = decode(blob)
    _verify_model(events)
    reports = []
    start = 1
    for index, event in enumerate(events[1:], 1):
        if event.kind in (Kind.EPOCH, Kind.END):
            reports.append(_analyse(events[start:index], event.tick))
            start = index + 1
    return reports


def _show(report):
    def stamp(event):
        return f"{event.data:02X}@{event.tick}" if event else "-"

    print("UART@start   BLOCK     PUSH         PULL         I²C   STOP     Result")
    for rx, tx in zip_longest(report.uart, report.transfers):
        tx = tx or Transfer()
        uart = f"{rx[1]:02X}@{rx[0]}" if rx else "-"
        wire = f"{tx.wire:02X}" if tx.wire is not None else "-"
        result = "ACK" if tx.stop else "unfinished"
        if tx.tx_drop:
            result = f"TX_DROP {stamp(tx.tx_drop)} (FIFO full)"
        if tx.nack:
            stage = "address" if tx.nack.source == ADDRESS else "data"
            result = f"{stage} NACK at {tx.nack.tick}"
            if tx.drop:
                result += ", DROP"
        print(f"{uart:<12} {tx.block.tick if tx.block else '-':<9} {stamp(tx.push):<12} "
              f"{stamp(tx.pull):<12} {wire:<5} {tx.stop.tick if tx.stop else '-':<8} {result}")
    errors = list(report.errors())
    for error in errors:
        print(f"ERROR  {error}")
    return bool(errors)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("record", help="run the stock four-byte burst")
    capture.add_argument("path", type=Path)
    capture.add_argument("--stretch", type=int, default=0, help="extra first SCL low ticks")
    capture.add_argument("--nack", choices=("address", "data"), help="reject first write")
    capture.add_argument("--capacity", type=int, help="maximum 32-bit words")
    verify = commands.add_parser("verify", help="replay from external pins and check handoffs")
    verify.add_argument("path", type=Path)
    dump = commands.add_parser("dump", help="decode the raw event timeline without simulation")
    dump.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "record":
            nack = [(0, ADDRESS if args.nack == "address" else DATA)] if args.nack else []
            blob = record(uart_stimulus() + [1] * 4000, stretch=args.stretch,
                          nack=nack, capacity=args.capacity)
            args.path.write_bytes(blob)
            decode(blob)
            print(f"Recorded {len(blob) // 4} words in {args.path}")
            return 0
        blob = args.path.read_bytes()
        if args.command == "dump":
            events = decode(blob)
            print("    Tick  Event     Source  Data")
            for e in events:
                print(f"{e.tick:8}  {e.kind.name:<8}  {e.source:6}  {e.data:02X}")
            return 0
        reports = replay(blob)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    print("Replay matched all recorded events. Times are in 10 MHz ticks.")
    failed = False
    for epoch, report in enumerate(reports):
        if len(reports) > 1:
            print(f"Epoch {epoch}")
        failed |= _show(report)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
