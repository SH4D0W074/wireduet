"""Two-pass assembler for one programmable bridge engine."""

import re
from enum import IntEnum


DEPTH = 32


class Opcode(IntEnum):
    WAIT = 1
    BR = 2
    COUNT = 3
    IN = 4
    LOOP = 5
    PUSH = 6
    PULL = 7
    OUT = 8
    SET = 9
    JMP = 10
    DRIVE = 11
    TIMEOUT = 12
    LDI = 13
    WAITRX = 14


def _number(token, maximum, minimum=0):
    if not re.fullmatch(r"[0-9]+|0[bB][01]+|0[xX][0-9a-fA-F]+", token):
        raise ValueError(f"expected an integer, got {token!r}")
    value = int(token, 10 if token.isdecimal() else 0)
    if not minimum <= value <= maximum:
        raise ValueError(f"{token} is outside {minimum}..{maximum}")
    return value


def _order(token):
    if token.upper() not in ("LSB", "MSB"):
        raise ValueError(f"expected LSB or MSB, got {token!r}")
    return int(token.upper() == "LSB")


def _encode(text, labels):
    name, *args = text.split()
    name = name.upper()
    if name == "RET":
        if args:
            raise ValueError("RET takes no operands")
        return (Opcode.JMP << 12) | 0x200
    if name == "CALL":
        if len(args) != 1 or args[0] not in labels:
            raise ValueError("CALL requires one defined target label")
        return (Opcode.JMP << 12) | 0x100 | labels[args[0]]
    if name == "PUSHNB":
        # PUSH argument bit 0 selects a single attempt, with the usual delay.
        name = "PUSH"
        arg = 1
    else:
        arg = 0
    try:
        op = Opcode[name]
    except KeyError:
        raise ValueError(f"unknown instruction {name!r}") from None

    if op in (Opcode.TIMEOUT, Opcode.LDI):
        if len(args) != 1:
            raise ValueError(f"{op.name} takes one immediate and no delay")
        return (op << 12) | _number(args[0], 4095 if op == Opcode.TIMEOUT else 255)

    # A control transfer spends the low byte on its target instead of a delay.
    low = 0
    if op in (Opcode.BR, Opcode.LOOP, Opcode.JMP):
        if not args or args[-1] not in labels:
            raise ValueError(f"{op.name} requires a defined target label")
        low = labels[args.pop()]
    elif args and re.fullmatch(r"\[.+\]", args[-1]):
        low = _number(args.pop()[1:-1], 15 if op == Opcode.DRIVE else 255)

    if op in (Opcode.WAIT, Opcode.BR, Opcode.IN, Opcode.OUT, Opcode.DRIVE):
        expected = 2
    elif op in (Opcode.COUNT, Opcode.SET):
        expected = 1
    else:
        expected = 0
    if len(args) != expected:
        raise ValueError(f"wrong number of operands for {op.name}")

    if op in (Opcode.WAIT, Opcode.BR):
        arg = (_number(args[0], 7) << 1) | _number(args[1], 1)
    elif op == Opcode.COUNT:
        arg = _number(args[0], 16, 1) - 1
    elif op == Opcode.IN:
        arg = (_number(args[0], 7) << 1) | _order(args[1])
    elif op == Opcode.OUT:
        arg = (_order(args[0]) << 3) | _number(args[1], 7)
    elif op == Opcode.SET:
        arg = _number(args[0], 7)
    elif op == Opcode.DRIVE:
        arg = _number(args[0], 15)
        low |= _number(args[1], 15) << 4
    return (op << 12) | (arg << 8) | low


def assemble(source: str) -> tuple[int, ...]:
    """Return unpadded 16-bit words. Labels are case-sensitive word addresses."""
    labels = {}
    instructions = []
    pending_label = None
    for line, raw in enumerate(source.splitlines(), 1):
        text = raw.partition("#")[0].strip()
        if not text:
            continue
        if len(instructions) >= DEPTH:
            raise ValueError(f"line {line}: program exceeds {DEPTH} words")
        if ":" in text:
            label, _, text = text.partition(":")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", label):
                raise ValueError(f"line {line}: invalid label {label!r}")
            if label in labels:
                raise ValueError(f"line {line}: duplicate label {label!r}")
            labels[label] = len(instructions)
            pending_label = line
        if text.strip():
            instructions.append((line, text))
            pending_label = None

    if pending_label is not None:
        raise ValueError(f"line {pending_label}: label without an instruction")
    if not instructions:
        raise ValueError("line 1: empty program")

    words = []
    for line, text in instructions:
        try:
            words.append(_encode(text, labels))
        except ValueError as error:
            raise ValueError(f"line {line}: {error}") from None
    return tuple(words)
