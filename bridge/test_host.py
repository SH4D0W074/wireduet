"""Offline SPI image and readback tests. No board or SPI library required."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import unittest

from bridge.host import Cmd, Status, frame, image, load, main, sequence


class HostTests(unittest.TestCase):
    def test_wire_format(self):
        self.assertEqual(frame(Cmd.WRITE, 0x20, 0xB16F), bytes.fromhex("0120b16f"))
        self.assertEqual(frame(Cmd.READ, 0x4C), bytes.fromhex("024c0000"))
        self.assertEqual(frame(Cmd.WRITE, 0x4D, 3), bytes.fromhex("014d0003"))
        self.assertEqual(frame(Cmd.READ, 0x4D), bytes.fromhex("024d0000"))
        for args in [(8,), (Cmd.WRITE, -1), (Cmd.WRITE, 0, 65536),
                     (Cmd.WRITE, 0x40, 32), (Cmd.WRITE, 0x4A), (Cmd.WRITE, 0x4C),
                     (Cmd.WRITE, 0x4D, 4), (Cmd.WRITE, 0x4D, 0x8000), (Cmd.READ, 0x4F),
                     (Cmd.WRITE, 0x4E, 2), (Cmd.WRITE, 0x4E, 0x8001),
                     (Cmd.READ, 0, 1), (Cmd.START, 1), (Cmd.STATUS, 0, 1)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                frame(*args)

    def test_presets_and_cli(self):
        for preset, routes in [("uart-spi", [0x14, 0x15]), ("uart-i2c", [0x1C, 0x1D])]:
            registers = image(preset)
            self.assertEqual(registers[0], 0x102A)
            self.assertEqual(registers[0x4D], 3)
            self.assertEqual(registers[0x4E], 0)
            self.assertIn(0x20, registers)
            self.assertEqual([registers[i] for i in range(0x40, 0x4a)],
                             [0, *routes, 0x16, 0, 0, 0, 0, 0, 7])
            output = StringIO()
            with redirect_stdout(output):
                main([preset])
            self.assertEqual([bytes.fromhex(s) for s in output.getvalue().splitlines()],
                             list(sequence(registers)))

    def test_engine_rate_selection(self):
        for a, b, expected in [(10, 10, 3), (10, 60, 1), (60, 10, 2), (60, 60, 0)]:
            with self.subTest(a=a, b=b):
                registers = image(a_mhz=a, b_mhz=b)
                self.assertEqual(registers[0x4D], expected)
                self.assertEqual(registers[0], 0x102A if a == 10 else 0x10FF)
                output = StringIO()
                with redirect_stdout(output):
                    main(["--a-mhz", str(a), "--b-mhz", str(b)])
                self.assertEqual(output.getvalue().splitlines(),
                                 [request.hex() for request in sequence(registers)])
        self.assertEqual(image(system_mhz=10), {**image(), 0x4D: 0})
        self.assertEqual(image("uart-i2c", a_mhz=60)[0x4D], 2)
        self.assertEqual(image(grant=True, b_mhz=60)[0x4D], 1)
        self.assertEqual(image(a_mhz=60, baud=1_000_000)[0], 0x101D)

    def test_invalid_rates_send_nothing(self):
        for options in (dict(system_mhz=30), dict(a_mhz=30), dict(b_mhz=30),
                        dict(system_mhz=10, a_mhz=60), dict(system_mhz=10, b_mhz=60),
                        dict(a_mhz=60, grant=True), dict(baud=1_000_000), dict(baud=9600),
                        dict(preset="uart-i2c", b_mhz=60),
                        dict(preset="uart-i2c", a_mhz=60, baud=1_000_000)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                image(**options)
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main(["--system-mhz", "10", "--b-mhz", "60"])
        self.assertEqual(output.getvalue(), "")

    def test_speed_readback_mismatch_prevents_start(self):
        def transfer(request):
            self.assertNotEqual(request[0], Cmd.START)
            return bytes(4)

        with self.assertRaisesRegex(OSError, "readback at 0x4d"):
            load(transfer, {0: 0, 32: 0, 0x4D: 3})

    def test_verify_before_start(self):
        registers = image()
        device = {}
        commands = []
        started = Status.RUNNING | Status.RUN_REQUESTED

        def transfer(request):
            cmd, addr, hi, lo = request
            commands.append(cmd)
            reply = 0
            if cmd == Cmd.WRITE:
                device[addr] = hi << 8 | lo
            if cmd == Cmd.READ:
                reply = device[addr]
            if cmd == Cmd.STATUS and Cmd.START in commands:
                reply = started
            return reply.to_bytes(4, "big")

        self.assertEqual(load(transfer, registers), started)
        self.assertEqual(device, registers)
        self.assertEqual(commands, [4, 6, 7] + [1] * len(device) + [2] * len(device) + [5, 3, 5])

    def test_grant_is_opt_in_for_either_preset(self):
        for preset in ("uart-spi", "uart-i2c"):
            ordinary = image(preset)
            paced = image(preset, grant=True)
            self.assertEqual((ordinary[0x44], paced[0x44]), (0, 0x10))
            self.assertEqual((ordinary[6], paced[8]), (0x6100, 0x6000))
            for addr in range(0x20, 0x4A):
                if addr != 0x44:
                    self.assertEqual(ordinary.get(addr), paced.get(addr))
            output = StringIO()
            with redirect_stdout(output):
                main([preset, "--grant"])
            self.assertEqual([bytes.fromhex(s) for s in output.getvalue().splitlines()],
                             list(sequence(paced)))

    def test_abort_before_start(self):
        for fail_on in (Cmd.STOP, Cmd.READ, Cmd.STATUS):
            commands = []

            def transfer(request):
                cmd = request[0]
                commands.append(cmd)
                if cmd == fail_on:
                    return b"" if cmd == Cmd.STOP else bytes.fromhex("00000100")
                return bytes(4)

            with self.subTest(fail_on=fail_on), self.assertRaises(OSError):
                load(transfer, {0: 0, 32: 0})
            self.assertEqual(commands[-1], fail_on)
            self.assertNotIn(Cmd.START, commands)

    def test_invalid_image_sends_nothing(self):
        for bad in [{0: 1}, {0: 1, 32: 1, 0x4C: 2}, {0: 1, 32: 1, 0x4D: 4}]:
            with self.assertRaises(ValueError):
                load(self.fail, bad)
