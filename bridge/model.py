"""Cycle model for two programmable engines. No protocol-specific operations."""

from collections import deque
from dataclasses import dataclass, field

from .assembler import DEPTH, Opcode


FIFO_DEPTH = 2


class WaitTimeout(RuntimeError):
    """The configured number of WAIT samples all missed the target level."""


@dataclass
class Engine:
    program: tuple[int, ...]
    controls: int = 0
    data: int = 0
    pc: int = 0
    delay: int = 0
    count: int = 0
    shift: int = 0
    link: int = 0
    drive_oe: int = 0
    timeout_limit: int = 0
    wait_left: int = 0
    fault: bool = False
    timeout: bool = False
    tx_drop: bool = False  # One tick, like the RTL engine's rejected offer.
    idle_controls: int = field(init=False)

    def __post_init__(self):
        self.idle_controls = self.controls

    def _fail(self, reason, *, timeout=False):
        self.controls = self.idle_controls
        self.data = self.drive_oe = 0
        self.fault = True
        self.timeout = timeout
        error = WaitTimeout if timeout else RuntimeError
        raise error(f"{reason} at word {self.pc}")

    def issue(self, pins: int, incoming: deque, outgoing: deque, *,
              tick=True, tx_blocked=False) -> Opcode | None:
        """Update private state and report any FIFO transfer for this edge."""
        self.tx_drop = False
        if self.fault or not tick:
            return None
        if self.delay:
            self.delay -= 1
            return None
        if self.pc >= len(self.program):
            self._fail("unloaded instruction fetch")
        word = self.program[self.pc]
        try:
            op = Opcode(word >> 12)
        except ValueError:
            self._fail("invalid opcode")
        arg = (word >> 8) & 15
        low = word & 255
        branch = op in (Opcode.BR, Opcode.LOOP, Opcode.JMP)
        if ((branch and low >= DEPTH)
                or (op == Opcode.JMP and (arg > 2 or (arg == 2 and low != 0)))
                or (op == Opcode.PUSH and arg > 1)
                or (op in (Opcode.LOOP, Opcode.PULL,
                           Opcode.LDI, Opcode.WAITRX) and arg != 0)
                or (op == Opcode.SET and arg > 7)):
            self._fail("nonzero reserved bits")
        pin = (pins >> (arg >> 1)) & 1
        next_pc = (self.pc + 1) % DEPTH

        if op == Opcode.WAIT:
            if pin != (arg & 1):
                if self.wait_left == 1:
                    self._fail("WAIT timeout", timeout=True)
                if self.wait_left:
                    self.wait_left -= 1
                return None
            self.wait_left = self.timeout_limit
        elif op == Opcode.BR:
            if pin == (arg & 1):
                next_pc = low
        elif op == Opcode.COUNT:
            self.count = arg + 1
        elif op == Opcode.IN:
            if arg & 1:  # LSB first
                self.shift = (self.shift >> 1) | (pin << 7)
            else:
                self.shift = ((self.shift << 1) & 255) | pin
        elif op == Opcode.LOOP:
            if not self.count:
                self._fail("LOOP without active count")
            self.count -= 1
            if self.count:
                next_pc = low
        elif op == Opcode.PUSH:
            if tx_blocked or len(outgoing) == FIFO_DEPTH:
                if not arg:
                    return None
                self.tx_drop = True
        elif op in (Opcode.PULL, Opcode.WAITRX):
            if not incoming:
                return None
            if op == Opcode.PULL:
                self.shift = incoming[0]
        elif op == Opcode.OUT:
            self.controls = arg & 7
            if arg & 8:  # LSB first
                self.data = self.shift & 1
                self.shift >>= 1
            else:
                self.data = self.shift >> 7
                self.shift = (self.shift << 1) & 255
        elif op == Opcode.SET:
            self.controls = arg
        elif op == Opcode.JMP:
            if arg == 1:  # CALL
                self.link = next_pc
            next_pc = self.link if arg == 2 else low
        elif op == Opcode.DRIVE:
            self.controls = arg >> 1
            self.data = arg & 1
            self.drive_oe = low >> 4
            low &= 15
        elif op == Opcode.TIMEOUT:
            self.timeout_limit = self.wait_left = word & 0xFFF
        elif op == Opcode.LDI:
            self.shift = low

        self.pc = next_pc
        if not branch and op not in (Opcode.TIMEOUT, Opcode.LDI):
            self.delay = low
        return op if op in (Opcode.PUSH, Opcode.PULL) and not self.tx_drop else None


class Pair:
    """Run both programs on one clock with two independent byte queues."""

    def __init__(self, program_a, program_b, *, idle_controls=(0, 0), slow=0, spi_guard=False):
        if slow not in range(4):
            raise ValueError("expected a two-bit engine speed mask")
        self.slow = slow
        self.spi_guard = spi_guard
        self.programs = (program_a, program_b)
        self.idle_controls = idle_controls
        self.reset()

    def reset(self):
        self.tx_drops = 0  # Sticky A/B bits, as in STATUS[11:10].
        self._reset_execution()

    def _reset_execution(self):
        self.phase = 0
        self.prev_cs_n = 1
        self.pending = self.draining = False
        self.a = Engine(self.programs[0], self.idle_controls[0])
        self.b = Engine(self.programs[1], self.idle_controls[1])
        self.ab = deque()
        self.ba = deque()
        self.sync1 = self.sync2 = 0xFF
        self.fault = self.timeout = False

    def step(self, pins: int):
        if self.fault:
            return
        cs_n = self.sync2 & 1
        frame_end = self.spi_guard and cs_n and not self.prev_cs_n
        self.prev_cs_n = cs_n
        if frame_end:
            self.a = Engine(self.programs[0], self.idle_controls[0])
            self.draining = self.pending
        # Neither issue call changes a queue. Both see the same pre-edge state.
        error = None
        try:
            a = self.a.issue(self.sync2, self.ba, self.ab,
                             tick=not frame_end and (self.phase == 0 or not (self.slow & 1)),
                             tx_blocked=self.pending)
        except RuntimeError as cause:
            error = cause
        try:
            b = self.b.issue(self.sync2, self.ab, self.ba,
                             tick=self.phase == 0 or not (self.slow & 2))
        except RuntimeError as cause:
            # A timeout in either engine is visible even if both fault together.
            if error is None or isinstance(cause, WaitTimeout):
                error = cause
        if error is not None:
            # Both engines and both queues clear on the offending edge.
            self._reset_execution()
            self.fault = True
            self.timeout = isinstance(error, WaitTimeout)
            raise error
        self.phase = (self.phase + 1) % 6
        self.sync1, self.sync2 = pins, self.sync1
        self.tx_drops |= self.a.tx_drop | (self.b.tx_drop << 1)

        if a == Opcode.PULL:
            self.ba.popleft()
        if b == Opcode.PULL:
            self.ab.popleft()
        if a == Opcode.PUSH:
            self.ab.append(self.a.shift)
            self.pending = self.spi_guard
        if frame_end or self.draining:
            self.ba.clear()
        if b == Opcode.PUSH:
            if not (frame_end or self.draining):
                self.ba.append(self.b.shift)
            self.pending = self.draining = False
