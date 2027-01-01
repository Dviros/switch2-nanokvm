"""Controller protocol, button language and command line; no hardware needed."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "kvm"))
import switch2 as s


def request(sub, *args):
    """A 64-byte subcommand report from the console."""
    return bytes([1, 0, *bytes(8), sub, *args]).ljust(64, b"\0")


class Reports(unittest.TestCase):
    def test_neutral(self):
        self.assertEqual(s.NEUTRAL, bytes.fromhex("8100000000088000088000"))

    def test_buttons(self):
        self.assertEqual(s.body(["A"])[1:4], b"\x08\0\0")
        self.assertEqual(s.body(["HOME"])[1:4], b"\0\x10\0")
        self.assertEqual(s.body(["L", "R"])[1:4], b"\x40\0\x40")
        self.assertEqual(s.body(["DOWN"])[1:4], b"\0\0\x01")

    def test_every_button_has_its_own_bit(self):
        self.assertEqual(len({s.body([b]) for b in s.BTN}), len(s.BTN))

    def test_sticks(self):
        self.assertEqual(s.body(ls=(100, 0))[4:7], bytes([0xFF, 0x0F, 0x80]))
        self.assertEqual(s.body(rs=(0, -100))[7:10], bytes([0x00, 0x18, 0x00]))


class Steps(unittest.TestCase):
    def test_language(self):
        down, both = s.body(["DOWN"]), s.body(["L", "R"])
        self.assertEqual(s.parse("DOWN*2"), [(down, 100, 80)] * 2)
        self.assertEqual(s.parse("l+r:300"), [(both, 300, 80)])
        self.assertEqual(s.parse("wait:50"), [(s.NEUTRAL, 50, 0)])
        self.assertEqual(s.parse("LS:0,100+B:600"), [(s.body(["B"], (0, 100)), 600, 80)])
        self.assertEqual(s.parse("LS:100,0:300"), [(s.body(ls=(100, 0)), 300, 80)])

    def test_chain_does_not_let_go(self):
        r, ra = s.body(["R"]), s.body(["R", "A"])
        self.assertEqual(s.parse("R:300>R+A:150>R:6000"),
                         [(r, 300, 0), (ra, 150, 0), (r, 6000, 80)])
        self.assertTrue(all(b[1] & 0x40 for b, _, _ in s.parse("hbmenu")))

    def test_shortcuts(self):
        for name in s.SHORTCUTS:
            self.assertTrue(s.parse(name), name)
            self.assertNotIn(name.upper(), s.BTN)      # would call itself
        self.assertEqual(s.parse("kaihen"), s.parse("civ7") + s.parse("A"))
        self.assertEqual(s.parse("home"), s.parse("HOME"))

    def test_mistakes(self):
        for bad in ("Q", "", "LS:300,0", "LS:1", "LS", "A:5+B", "A:x", "A:-1", "A:60001",
                    "DOWN*0", "DOWN*101", "wait:", "A:1:2",
                    "UP+DOWN", "RIGHT+A+left:500", "A>UP+DOWN"):
            with self.subTest(bad), self.assertRaises((ValueError, IndexError)):
                s.parse(bad)


class Press(unittest.TestCase):
    def test_refused_before_anything_is_sent(self):
        with mock.patch.object(s, "on", side_effect=AssertionError("touched the console")):
            for steps in ([], ["NOPE"], ["A", "B:x"]):
                with self.subTest(steps), self.assertRaises(SystemExit):
                    s.press(steps)

    def press_with(self, **ask):
        with mock.patch.object(s, "on", lambda: True), mock.patch.object(s, "ask", **ask), \
                self.assertRaises(SystemExit) as caught:
            s.press(["A"])
        return caught.exception

    def test_nothing_was_pressed(self):
        for ask in ({"side_effect": ConnectionRefusedError()}, {"side_effect": FileNotFoundError()},
                    {"return_value": "error: bad line"}):
            with self.subTest(ask):
                e = self.press_with(**ask)
                self.assertNotIsInstance(e, s.Unsure)
                self.assertIn("nothing was pressed", str(e))

    def test_unknown_whether_pressed(self):
        for ask in ({"side_effect": TimeoutError("timed out")}, {"side_effect": ConnectionResetError()},
                    {"return_value": "not connected"}, {"return_value": ""}):
            with self.subTest(ask):
                e = self.press_with(**ask)
                self.assertIsInstance(e, s.Unsure)
                self.assertIn("unknown result", str(e))

    def test_diagonals_are_allowed(self):
        for token in ("UP+LEFT", "DOWN+RIGHT+A", "UP>DOWN"):
            s.parse(token)

    def test_finished_steps_are_sent(self):
        with mock.patch.object(s, "on", lambda: True), \
                mock.patch.object(s, "ask", return_value="ok") as ask:
            s.press(["A", "wait:20"])
        self.assertEqual(ask.call_args[0][0],
                         '[["%s", 100, 80], ["%s", 20, 0]]' % (s.body(["A"]).hex(), s.NEUTRAL.hex()))


class Protocol(unittest.TestCase):
    def test_usb_commands(self):
        self.assertEqual(s.answer(b"\x80\x01", s.NEUTRAL)[:10], b"\x81\x01\0\x03" + s.MAC)
        self.assertEqual(s.answer(b"\x80\x02", s.NEUTRAL)[:3], b"\x81\x02\0")
        for quiet in (b"\x80\x04", b"\x80\x05", b"\0\0", b"\x10\0" + bytes(62)):
            self.assertIsNone(s.answer(quiet, s.NEUTRAL))

    def test_flash_read(self):
        r = s.answer(request(0x10, 0x50, 0x60, 0, 0, 13), s.NEUTRAL)
        self.assertEqual(len(r), 64)
        self.assertEqual(r[13:20], bytes([0x90, 0x10, 0x50, 0x60, 0, 0, 13]))
        self.assertEqual(r[20:24], b"\x32\x32\x32\xff")

    def test_flash_read_is_capped(self):
        self.assertEqual(s.answer(request(0x10, 0, 0x60, 0, 0, 255), s.NEUTRAL)[19], 29)

    def test_nfc_chip_reply_has_the_checksum(self):
        self.assertEqual(s.crc8(b"123456789"), 0xF4)
        r = s.answer(request(0x21, 0x21), s.NEUTRAL)
        self.assertEqual((r[13], r[14], r[48]), (0xA0, 0x21, 0xC8))

    def test_anything_else_is_acknowledged(self):
        for sub in (0x03, 0x08, 0x30, 0x40, 0x48, 0x7E):
            self.assertEqual(s.answer(request(sub), s.NEUTRAL)[13:15], bytes([0x80, sub]))

    def test_short_reports_do_not_crash(self):
        for n in range(2, 64):
            for first in (0x01, 0x80, 0x10, 0xFF):
                s.answer(bytes([first]) + bytes([0x10]) * (n - 1), s.NEUTRAL)

    def test_descriptor(self):
        self.assertEqual(len(s.DESC), 203)
        self.assertEqual(s.DESC.count(0xA1), s.DESC.count(0xC0))


class Wake(unittest.TestCase):
    """wake() against a pretend console."""

    def run_wake(self, picture_after):
        """picture_after: the action that brings the picture back."""
        done, seen = [], {"picture": False}

        def act(name):
            done.append(name)
            if name == picture_after or (picture_after, done.count(name)) == (name + "*2", 2):
                seen["picture"] = True
        with mock.patch.object(s, "video", lambda: seen["picture"]), \
                mock.patch.object(s, "redock", lambda: act("redock")), \
                mock.patch.object(s, "press", lambda t: act("press " + t[-1])), \
                mock.patch.object(s.time, "sleep", lambda t: None):
            s.wake()
        return done

    def test_wakes_before_restarting_the_chip(self):
        self.assertEqual(self.run_wake("redock"),
                         ["press HOME:200", "redock", "press L*3"])

    def test_console_that_was_docked_asleep(self):
        self.assertEqual(self.run_wake("redock*2"),
                         ["press HOME:200", "redock", "press sleep", "press HOME:200", "redock",
                          "press L*3"])

    def test_gives_up(self):
        with self.assertRaises(SystemExit):
            self.run_wake(None)


class Freeze(unittest.TestCase):
    def test_verdicts(self):
        for before, after, network, starts in (
                (b"1", b"2", False, "responding"), (None, b"2", False, "responding"),
                (b"1", b"1", True, "not reacting"), (b"1", b"1", False, "frozen"),
                (b"1", None, False, "no picture"), (None, None, True, "no picture")):
            with self.subTest((before, after, network)):
                self.assertTrue(s.verdict(before, after, network).startswith(starts))

    def test_only_a_freeze_asks_for_the_long_press(self):
        self.assertIn(s.POWER_HELP, s.verdict(b"1", b"1", False))
        for case in ((b"1", b"2", False), (b"1", b"1", True), (b"1", None, False)):
            self.assertNotIn(s.POWER_HELP, s.verdict(*case))

    def test_lost_controller_counts_as_no_reaction(self):
        with mock.patch.object(s, "shot", lambda: b"same"), \
                mock.patch.object(s, "press", side_effect=SystemExit("no controller")), \
                mock.patch.object(s.time, "sleep", lambda t: None), \
                mock.patch.object(s.subprocess, "run") as run:
            run.return_value.returncode = 1
            self.assertTrue(s.check("192.0.2.1").startswith("frozen"))

    def test_address_is_checked_first(self):
        with mock.patch.object(s, "press", side_effect=AssertionError("touched the console")):
            for bad in ("", "-f", "host; rm", "1.2.3"):
                with self.subTest(bad), self.assertRaises(ValueError):
                    s.check(bad)


if __name__ == "__main__":
    unittest.main()
