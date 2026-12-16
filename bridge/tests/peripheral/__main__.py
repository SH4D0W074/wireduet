"""Run a short package-pin comparison and optionally save two VCDs."""

import argparse
from pathlib import Path

from bridge.contract import PAYLOAD
from bridge.host import Status
from bridge.rtl_sim import HAS_ICARUS
from bridge.tests.peripheral.bench import MISO, READY, REPLY_GAP, PeripheralBench, compare_pins


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--waves", type=Path, metavar="DIR", help="write relay.vcd and local.vcd")
    args = parser.parse_args()
    if not HAS_ICARUS:
        parser.error("put iverilog and vvp on PATH")
    if args.waves:
        args.waves.mkdir(parents=True, exist_ok=True)

    buses = {}
    for mode in ("relay", "local"):
        bus = PeripheralBench(mode)
        falls = [bus.exchange(byte) for byte in PAYLOAD]
        bus.run(args.waves / f"{mode}.vcd" if args.waves else None)
        if not bus.status & Status.RUNNING:
            raise AssertionError(f"{mode} stopped with STATUS {bus.status:#06x}")
        buses[mode] = bus, falls

    relay, local = (bus.controller_trace() for bus, _ in buses.values())
    compare_pins(relay, local)
    print("Request  Relay  Local  MISO OE rises  READY rises  (ticks after command)")
    expected = 0xa5
    for i, request in enumerate(PAYLOAD):
        replies = [bus.read_reply(falls[i]) for bus, falls in buses.values()]
        if replies != [expected, expected]:
            raise AssertionError(f"request {i}: expected {expected:#04x}, got {replies}")
        bus, falls = buses["relay"]
        gap = bus.trace[falls[i]:falls[i] + REPLY_GAP]
        oe = next(t for t, row in enumerate(gap) if (row >> 24) & MISO)
        ready = next(t for t, row in enumerate(gap) if row & READY)
        print(f"   {request:02X}      {replies[0]:02X}     {replies[1]:02X}        {oe:4}         {ready:4}")
        expected = request
    print(f"{len(relay):,} identical controller ticks (UIO 0..4 and output enables)")


if __name__ == "__main__":
    main()
