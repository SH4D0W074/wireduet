"""Passive cycle-model observation and a reactive UART-to-I²C experiment."""

from .assembler import Opcode, assemble
from .host import PROGRAMS
from .model import Pair
from .trace_codec import Kind, Recorder, VERSION


AB, BA = 0, 1  # FIFO direction, including for PULL
EXTERNAL, PADS, OE = range(3)
ADDRESS, DATA = 0, 1
RX, SDA, SCL, PULSE = 1, 2, 4, 8


class PairProbe:
    """Observe commits without changing Engine.issue or replacing either FIFO."""

    def __init__(self, pair, recorder):
        self.pair = pair
        self.recorder = recorder
        self.blocked = set()

    def step(self, tick, pins):
        pair = self.pair
        if pair.fault:
            return
        engines = pair.a, pair.b
        pcs = pair.a.pc, pair.b.pc
        ready = not pair.a.delay, not pair.b.delay
        try:
            pair.step(pins)
        except RuntimeError:
            if not pair.fault:
                raise
            # Pair.reset replaced the engines. The old objects retain cause bits.
            mask = engines[0].fault | (engines[1].fault << 1)
            timeout = engines[0].timeout | (engines[1].timeout << 1)
            self.recorder.emit(tick, Kind.FAULT, mask, timeout)
            self.blocked.clear()
            return  # Fault cancels even a successful issue in the other engine.

        for index, engine in enumerate(engines):
            if not ready[index]:
                continue
            pc = pcs[index]
            op = engine.program[pc] >> 12
            # A rejected PUSHNB advances its PC without committing. Queue
            # lengths alone cannot identify a simultaneous read and write.
            if op == Opcode.PUSH:
                if engine.tx_drop:
                    self.recorder.emit(tick, Kind.TX_DROP, index, engine.shift)
                elif engine.pc != pc:
                    self.recorder.emit(tick, Kind.PUSH, index, engine.shift)
                    self.blocked.discard(index)
                elif index not in self.blocked:
                    self.recorder.emit(tick, Kind.BLOCK, index, engine.shift)
                    self.blocked.add(index)
            elif op == Opcode.PULL and engine.pc != pc:
                self.recorder.emit(tick, Kind.PULL, 1 - index, engine.shift)
                if index == 1:
                    return engine.shift


class Capture:
    """Stock UART-to-I²C routes. External drives precede the edge, pads follow it."""

    def __init__(self, capacity=None):
        self.recorder = Recorder(capacity)
        programs = [assemble((PROGRAMS / name).read_text())
                    for name in ("uart_rx.asm", "i2c_tx.asm")]
        self.pair = Pair(*programs)
        # In the stock TX image only the address-reject branch targets PULL.
        # Observe that instruction independently of the ACK level at SCL rise.
        tx = programs[1]
        rejects = [word & 255 for word in tx if word >> 12 == Opcode.BR
                   and tx[word & 255] >> 12 == Opcode.PULL]
        if len(rejects) != 1:
            raise ValueError("expected one I²C reject branch targeting PULL")
        self.reject_pc = rejects[0]
        self.tick = 0
        self.reset()

    def reset(self):
        if self.tick:
            self.recorder.emit(self.tick, Kind.EPOCH, data=VERSION)
        self.pair.reset()
        self.probe = PairProbe(self.pair, self.recorder)
        self.external = self.pads = self.oe = None
        self.edges = None
        self.transactions = 0

    def _resolve(self, external):
        b = self.pair.b
        values = (b.data | (b.controls << 1)) << 1
        # SDA and SCL are open drain. Pin 3 is the push-pull NACK pulse.
        oe = (b.drive_oe << 1) & (PULSE | (~values & (SDA | SCL)))
        return (external & ~oe) | (values & oe), oe

    def step(self, external):
        tick = self.tick
        emit = self.recorder.emit
        if external != self.external:
            emit(tick, Kind.PIN, EXTERNAL, external)
            self.external = external
        pins, _ = self._resolve(external)
        pc = self.pair.b.pc
        pulled = self.probe.step(tick, pins)
        if pc == self.reject_pc and pulled is not None:
            # Stock reject path consumes one payload. DROP annotates that
            # PULL and never removes a second byte.
            emit(tick, Kind.DROP, AB, pulled)

        pads, oe = self._resolve(external)
        prev = self.pads if self.pads is not None else 0xff
        if pads != self.pads:
            emit(tick, Kind.PIN, PADS, pads)
        if oe != self.oe:
            emit(tick, Kind.PIN, OE, oe)
        self.pads, self.oe = pads, oe
        if not self.pair.fault:
            if prev & pads & SCL and (prev ^ pads) & SDA:
                if not pads & SDA:  # START
                    self.edges = 0
                elif self.edges is not None:
                    emit(tick, Kind.STOP)
                    self.transactions += 1
                    self.edges = None
            elif self.edges is not None and pads & SCL and not prev & SCL:
                self.edges += 1
                if self.edges in (9, 18) and pads & SDA:
                    emit(tick, Kind.NACK, ADDRESS if self.edges == 9 else DATA)
        self.tick += 1

    def finish(self):
        return self.recorder.finish(self.tick)


def record(levels, *, stretch=0, nack=(), capacity=None):
    """Run RX samples with a reactive target. None starts a fresh execution epoch.

    Stretch extends the first address bit's low phase in ticks. Each NACK is
    (zero-based transaction, ADDRESS or DATA). Target timing matches chip_tb.
    """
    if stretch < 0:
        raise ValueError("negative clock stretch")
    capture = Capture(capacity)
    ack = False
    release = 0
    for rx in levels:
        if rx is None:
            if capture.external is None:
                raise ValueError("empty execution epoch")
            capture.reset()
            ack = False
            release = 0
            continue
        if rx not in (0, 1):
            raise ValueError("expected a binary RX sample")
        external = (0xfe | rx) & ~(SDA if ack else 0)
        if capture.tick < release:
            external &= ~SCL
        prev = capture.pads
        capture.step(external)
        if prev is not None and prev & SCL and not capture.pads & SCL:
            edges = capture.edges
            index = capture.transactions
            ack = edges in (8, 17) and (index, edges // 9) not in nack
            if edges == 0 and not index and stretch:
                # SCL falls on tick t and the stock program releases at t+16.
                release = capture.tick - 1 + 16 + stretch
                stretch = 0
    return capture.finish()
