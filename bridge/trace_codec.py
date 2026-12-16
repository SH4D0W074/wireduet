"""Proposed software trace format. Each word is delta:16, kind:4, source:4, data:8."""

from dataclasses import dataclass
from enum import IntEnum
from struct import Struct


_WORD = Struct(">I")
_PERIOD = 1 << 16
VERSION = 1


class Kind(IntEnum):
    EPOCH = 0
    WRAP = 1
    PIN = 2
    BLOCK = 3
    PUSH = 4
    PULL = 5
    NACK = 6
    DROP = 7
    FAULT = 8
    STOP = 9
    END = 10
    OVERFLOW = 11
    TX_DROP = 12  # PUSHNB rejected before enqueue, separate from address NACK.


@dataclass(frozen=True)
class Event:
    tick: int
    kind: Kind
    source: int = 0
    data: int = 0


class Recorder:
    """Append-only observer. Capacity includes one reserved terminal word."""

    def __init__(self, capacity=None):
        if capacity is not None and capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self.buffer = bytearray()
        self.tick = 0
        self.overflow = False
        self.closed = False
        self.emit(0, Kind.EPOCH, data=VERSION)

    def _write(self, delta, kind, source=0, data=0):
        if (self.capacity is not None and kind != Kind.END
                and len(self.buffer) // 4 == self.capacity - 1):
            self.overflow = True
            self.buffer.extend(_WORD.pack(Kind.OVERFLOW << 12))
            return
        word = (delta << 16) | (kind << 12) | (source << 8) | data
        self.buffer.extend(_WORD.pack(word))

    def emit(self, tick, kind, source=0, data=0):
        if self.closed:
            raise ValueError("trace already finished")
        if self.overflow:
            return
        if tick < self.tick or not 0 <= source <= 15 or not 0 <= data <= 255:
            raise ValueError("invalid trace event")
        # WRAP advances to the next counter boundary, even across idle gaps.
        while tick // _PERIOD > self.tick // _PERIOD:
            self._write(0, Kind.WRAP)
            if self.overflow:
                return
            self.tick += _PERIOD - self.tick % _PERIOD
        self._write(tick - self.tick, kind, source, data)
        self.tick = tick

    def finish(self, ticks):
        if not self.overflow and ticks <= self.tick:
            raise ValueError("END must follow the last recorded tick")
        self.emit(ticks, Kind.END)
        self.closed = True
        return bytes(self.buffer)


def decode(blob: bytes) -> list[Event]:
    """Validate framing before returning any events. END is the exclusive tick."""
    if len(blob) % 4:
        raise ValueError("partial trace word")
    events = []
    tick = 0
    for (word,) in _WORD.iter_unpack(blob):
        delta, kind = word >> 16, Kind((word >> 12) & 15)
        source, data = (word >> 8) & 15, word & 255
        if kind == Kind.OVERFLOW:
            raise ValueError("trace overflow, capture incomplete")
        if events and events[-1].kind == Kind.END:
            raise ValueError("trailing data after END")
        if kind == Kind.WRAP:
            if delta or source or data:
                raise ValueError("invalid WRAP")
            tick += _PERIOD - tick % _PERIOD
            continue
        if tick % _PERIOD + delta >= _PERIOD:
            raise ValueError("missing WRAP")
        tick += delta
        if kind == Kind.EPOCH and (source or data != VERSION):
            raise ValueError("unsupported epoch or version")
        if kind == Kind.END and (source or data or (events and tick <= events[-1].tick)):
            raise ValueError("invalid END")
        events.append(Event(tick, kind, source, data))
    if not events or events[0] != Event(0, Kind.EPOCH, data=VERSION):
        raise ValueError("missing initial epoch")
    if events[-1].kind != Kind.END:
        raise ValueError("missing END")
    return events
