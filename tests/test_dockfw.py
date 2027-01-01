"""Runs the patched 8051 handler in a tiny interpreter; no vendor file needed."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "firmware"))
import dockfw as fw


def run(command, argument, signal_high, configured=True, start=fw.HANDLER):
    """Execute the handler -> (address it leaves to, XDATA writes)."""
    code = fw.handler()
    xdata = {fw.COMMAND: command, fw.ARGUMENT: argument,
             fw.STATE: 0x1F | configured << 5 | signal_high << 6}
    writes, a, r7, dptr, pc = {}, 0, 0, 0, start
    for _ in range(100):
        if not fw.HANDLER <= pc < fw.NEXT_COMMAND:
            return pc, writes
        i = pc - fw.HANDLER
        op, b1, b2 = code[i], *(code[i + 1:i + 3] + b"\0\0")[:2]
        rel = lambda b: b - 256 if b > 127 else b
        if op == 0x90:
            dptr, pc = b1 << 8 | b2, pc + 3
        elif op == 0xE0:
            a, pc = xdata[dptr], pc + 1
        elif op == 0xF0:
            writes[dptr], pc = a, pc + 1
        elif op == 0xB4:
            pc += 3 + (rel(b2) if a != b1 else 0)
        elif op == 0x22:
            return "ret", writes
        elif op == 0x44:
            a, pc = a | b1, pc + 2
        elif op == 0x20:
            assert b1 == 0xE6
            pc += 3 + (rel(b2) if a & 0x40 else 0)
        elif op == 0x30:
            assert b1 == 0xE6                          # bit 6 of A
            pc += 3 + (0 if a & 0x40 else rel(b2))
        elif op == 0x54:
            a, pc = a & b1, pc + 2
        elif op == 0x74:
            a, pc = b1, pc + 2
        elif op == 0xFF:
            r7, pc = a, pc + 1
        elif op == 0xEF:
            a, pc = r7, pc + 1
        elif op == 0x60:
            pc += 2 + (rel(b1) if a == 0 else 0)
        elif op == 0x70:
            pc += 2 + (rel(b1) if a != 0 else 0)
        elif op == 0x80:
            pc += 2 + rel(b1)
        elif op == 0x02:
            pc = b1 << 8 | b2
        else:
            raise AssertionError(f"unexpected opcode {op:02x} at {pc:04x}")
    raise AssertionError("handler does not finish")


class Handler(unittest.TestCase):
    def test_display_off(self):
        self.assertEqual(run(0x23, 1, True), (fw.DEFAULT_REPLY, {fw.ASK_LOW: 1}))

    def test_display_on(self):
        self.assertEqual(run(0x23, 0, False), (fw.DEFAULT_REPLY, {fw.ASK_HIGH: 1}))

    def test_nothing_to_do(self):
        self.assertEqual(run(0x23, 1, False), (fw.DEFAULT_REPLY, {}))
        self.assertEqual(run(0x23, 0, True), (fw.DEFAULT_REPLY, {}))

    def test_not_before_the_link_is_configured(self):
        self.assertEqual(run(0x23, 0, False, configured=False), (fw.DEFAULT_REPLY, {}))

    def test_unknown_argument(self):
        for high in (False, True):
            self.assertEqual(run(0x23, 7, high), (fw.DEFAULT_REPLY, {}))

    def test_every_other_command_is_passed_on(self):
        for command in set(range(256)) - {0x23}:
            for argument in (0, 1):
                self.assertEqual(run(command, argument, True), (fw.NEXT_COMMAND, {}))

    def test_configuring_the_link_announces_the_screen(self):
        def go(high):
            return run(0, 0, high, configured=False, start=fw.CONFIGURED)
        self.assertEqual(go(False), ("ret", {fw.STATE: 0x3F, fw.ASK_HIGH: 1}))
        self.assertEqual(go(True), ("ret", {fw.STATE: 0x7F}))

    def test_size(self):
        self.assertEqual(len(fw.handler()), fw.NEXT_COMMAND - fw.HANDLER)

    def test_refuses_other_files(self):
        with self.assertRaises(ValueError):
            fw.build(b"something else")


@unittest.skipUnless(os.environ.get("LT7911EXC_FW"), "set LT7911EXC_FW to the stock file")
class Image(unittest.TestCase):
    def test_build(self):
        with open(os.environ["LT7911EXC_FW"], "rb") as f:
            stock = f.read()
        new = fw.build(stock)
        changed = [i for i, (x, y) in enumerate(zip(stock, new)) if x != y]
        self.assertEqual(len(stock), len(new))
        self.assertTrue(all(fw.HANDLER <= i < fw.NEXT_COMMAND or i == fw.EXIT_MASK
                            or fw.CONFIGURE <= i < fw.CONFIGURE + 7 for i in changed))
        self.assertEqual(fw.crc(stock), 0x2EBB1977)     # read back from a real chip


if __name__ == "__main__":
    unittest.main()
