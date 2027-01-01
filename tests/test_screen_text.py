"""python3 -m unittest discover tests"""
import base64
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "mac"))
import screen_text as st  # noqa: E402

GLYPH = {c: f"{g:0256b}" for g, c in st.GLYPHS}


def draw(lines, ink=(230, 230, 230), paper=(0, 0, 0), inverted=()):
    """The blue, green and red bytes of a homebrew console screen."""
    out = [bytearray([p]) * (st.WIDTH * st.HEIGHT) for p in paper]
    for n, line in enumerate(lines):
        front, back = (paper, ink) if n in inverted else (ink, paper)
        for column, c in enumerate(line):
            bits = GLYPH.get(c, "0" * 256)
            for y in range(16):
                at = (n * 16 + y) * st.WIDTH + column * 16
                for plane, f, b in zip(out, front, back):
                    plane[at:at + 16] = bytes(f if bit == "1" else b for bit in bits[y * 16:y * 16 + 16])
    return tuple(map(bytes, out))


def box(x, y, right, low, thick=4, colour=(250, 120, 100), fill=None):
    planes = [bytearray([40]) * (st.WIDTH * st.HEIGHT) for _ in range(3)]
    for plane, c in zip(planes, colour):
        for l in range(y, low):
            if fill or l < y + thick or l >= low - thick:
                plane[l * st.WIDTH + x:l * st.WIDTH + right] = bytes([c]) * (right - x)
            else:
                plane[l * st.WIDTH + x:l * st.WIDTH + x + thick] = bytes([c]) * thick
                plane[l * st.WIDTH + right - thick:l * st.WIDTH + right] = bytes([c]) * thick
    return st.frame_mask(planes)


class Console(unittest.TestCase):
    LINES = ["0O8B 1lI| 5S 2Z ,. ;: '`", "", "  0x80004816 rc=00000000", "".join(sorted(GLYPH))[:80],
             "".join(sorted(GLYPH))[80:]]

    def test_every_character_is_exact(self):
        self.assertEqual(st.console_text(draw(self.LINES)), "\n".join(self.LINES))

    def test_coloured_text(self):
        for ink in ((128, 0, 0), (0, 128, 0), (0, 0, 128)):
            self.assertEqual(st.console_text(draw(["status: 0x85"], ink)), "status: 0x85")

    def test_inverted_line_is_marked(self):
        self.assertEqual(st.console_text(draw(["one", "two", "three"], inverted={1})),
                         "one\n>>two<<\nthree")

    def test_other_screens_are_refused(self):
        noise = bytes((i * 7919 >> 5) % 256 for i in range(st.WIDTH * st.HEIGHT))
        self.assertIsNone(st.console_text((noise, noise, noise)))
        self.assertIsNone(st.console_text(draw([])))


class Selection(unittest.TestCase):
    TEXT = 600, 300, 60, 20                 # x, y, width, height

    def test_frame(self):
        self.assertTrue(st.is_selected(box(500, 270, 800, 350), *self.TEXT))

    def test_no_frame(self):
        self.assertFalse(st.is_selected(bytes(st.WIDTH * st.HEIGHT), *self.TEXT))

    def test_filled_badge(self):
        self.assertFalse(st.is_selected(box(500, 270, 800, 350, fill=True), *self.TEXT))

    def test_frame_around_something_else(self):
        self.assertFalse(st.is_selected(box(100, 270, 400, 350), *self.TEXT))

    def test_text_at_the_edges(self):
        for x, y in ((0, 0), (st.WIDTH - 20, 0), (0, st.HEIGHT - 10), (st.WIDTH - 20, st.HEIGHT - 10)):
            self.assertFalse(st.is_selected(box(500, 270, 800, 350), x, y, 20, 10))

    def test_rows_and_mark(self):
        pieces = [(600, 300, 60, 20, "Close"), (300, 302, 60, 20, "Cancel"), (300, 100, 90, 20, "Sure?")]
        self.assertEqual(st.menu_text(pieces, box(500, 270, 800, 350)), "Sure?\nCancel | >>Close<<")


class Changes(unittest.TestCase):
    def follow(self, *screens):
        c = st.Changes(screens[0])
        for screen in screens[1:]:
            c.update(screen)
        return c.lines()

    def test_added_lines(self):
        self.assertEqual(self.follow("a\nb", "a\nb\nc", "a\nb\nc\nd"), ["c", "d"])

    def test_nothing_new(self):
        self.assertEqual(self.follow("a\nb", "a\nb"), [])

    def test_scrolling_keeps_every_line(self):
        log = [f"round {n}: lookup after {n * 7919 % 5000} ticks" for n in range(200)]
        screens = ["\n".join(log[n:n + 45]) for n in range(0, 156, 31)]
        self.assertEqual(self.follow(*screens), log[45:])

    def test_lost_lines_are_reported(self):
        log = [f"round {n}" for n in range(200)]
        lines = self.follow("\n".join(log[:45]), "\n".join(log[100:145]))
        self.assertEqual(lines, [st.Changes.JUMP] + log[100:145])

    def test_counter_is_reported_once(self):
        self.assertEqual(self.follow(*(f"title\ncommands: {n}\nend" for n in range(9))),
                         ["commands: 8"])

    def test_line_that_grows(self):
        self.assertEqual(self.follow("a", "a\nworking", "a\nworking... ok", "a\nworking... ok\nb"),
                         ["working... ok", "b"])

    def test_long_block_is_not_overwritten(self):
        one, two = ([f"{name} {n}" for n in range(10)] for name in ("first", "second"))
        self.assertEqual(self.follow("head", "\n".join(["head"] + one), "\n".join(["head"] + two)),
                         one + two)

    def test_repeats_are_folded(self):
        self.assertEqual(st.fold(["x", "a", "b", "a", "b", "a", "b", "c", "c", "d", "d", "d"]),
                         ["x", "a", "b", "[these 2 lines 3 times or more]", "c", "c", "d",
                          "[this line 3 times or more]"])
        for same in ([], ["a"], ["a", "a"], ["a", "b", "a", "b"], ["a", "b", "c", "d"]):
            self.assertEqual(st.fold(same), same)

    def test_text_across_a_line_break(self):
        self.assertTrue(st.contains(["x" * 76 + "FINA", "L: HIT"], "final"))
        self.assertFalse(st.contains(["FINA", "L: HIT"], "final"))


SERVER = """
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "die":
        break
    if "id" in m:
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": %s}), flush=True)
"""
PICTURE = {"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(b"x").decode()}


class WithServer(unittest.TestCase):
    def proxy(self, result):
        p = st.Proxy([sys.executable, "-c", SERVER % repr(result)])
        self.addCleanup(p.server.stdout.close)
        self.addCleanup(p.close)
        return p


class Agent(WithServer):
    def ask(self, proxy, method, **params):
        return proxy.handle(json.dumps({"jsonrpc": "2.0", "id": 5, "method": method, "params": params}))

    def test_pictures_become_text(self):
        p = self.proxy({"content": [{"type": "text", "text": "pressed"}, PICTURE]})
        with mock.patch.object(st, "read_screen", return_value=st.Screen("recognized", "hello")) as read:
            out = self.ask(p, "tools/call", name="press")
        read.assert_called_once_with(b"x")
        self.assertEqual(out["id"], 5)
        self.assertEqual([c["text"] for c in out["result"]["content"]],
                         ["pressed", "[screen: recognized]\nhello"])

    def test_unreadable_picture_is_reported(self):
        p = self.proxy({"content": [PICTURE]})
        with mock.patch.object(st, "read_screen", side_effect=RuntimeError("boom")):
            out = self.ask(p, "tools/call", name="screenshot")
        self.assertIn("boom", out["result"]["content"][0]["text"])

    def test_tool_list(self):
        p = self.proxy({"tools": [{"name": "screenshot", "description": "JPEG",
                                   "inputSchema": {"properties": {"x": {}}}}]})
        shot, watch = self.ask(p, "tools/list")["result"]["tools"]
        self.assertIn("as text", shot["description"])
        self.assertEqual(shot["inputSchema"]["properties"], {})
        self.assertEqual(watch["name"], "watch")

    def test_notification_has_no_reply(self):
        p = self.proxy({"ok": 1})
        self.assertIsNone(p.handle('{"method": "notifications/initialized"}'))
        self.assertEqual(self.ask(p, "ping")["result"], {"ok": 1})      # and replies stay in step

    def test_lost_connection(self):
        out = self.ask(self.proxy({}), "die")
        self.assertIn("may have been pressed", out["error"]["message"])

    def test_bad_watch_arguments(self):
        p = self.proxy({"content": [PICTURE]})
        for args in ({"seconds": 0}, {"seconds": 301}, {"seconds": "5"}, {"until": 3}, {"nope": 1}):
            with self.subTest(args):
                self.assertTrue(self.ask(p, "tools/call", name="watch", arguments=args)["result"]["isError"])


class Watch(WithServer):
    def run_watch(self, screens, last=None, **args):
        """Watch these screens, one for each second. The last one stays."""
        p = self.proxy({"content": []})
        p.last, p.calls, left, clock = last, [], list(screens), [0.0]

        def look():
            p.calls.append("look")
            screen = left.pop(0) if len(left) > 1 else left[0]
            if screen is None:
                raise st.NoPicture("no picture; try: wake")
            return screen if isinstance(screen, st.Screen) else st.Screen("exact", screen)

        def call(name, **given):
            p.calls.append((name, given))
            return self.pressed

        fake = mock.Mock(monotonic=lambda: clock[0],
                         sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        self.pressed = getattr(self, "pressed", {"content": [{"type": "text", "text": "done"}]})
        with mock.patch.object(p, "look", look), mock.patch.object(p, "call", call), \
                mock.patch.object(st, "time", fake):
            self.report, self.found = p.watch(**args)
        self.p = p
        return self.report.split("\n")

    def test_until(self):
        out = self.run_watch(["a", "a\nb", "a\nb\nDone.", "never"], until="done")
        self.assertEqual(out, ['[watch: "done" appeared after 1 s]', "b", "Done."])
        self.assertTrue(self.found)

    def test_time_is_over(self):
        out = self.run_watch(["a", "a\nb"], until="done", seconds=5)
        self.assertEqual(out, ['[watch: 5 s are over, "done" did not appear]', "b"])
        self.assertFalse(self.found)

    def test_old_text_does_not_count(self):
        out = self.run_watch(["done"], until="done", seconds=3)
        self.assertFalse(self.found)
        self.assertIn("already on the screen", out[0])
        self.assertEqual(out[1], "[no new lines]")

    def test_starts_from_what_the_agent_saw(self):
        out = self.run_watch(["a\nb\ndone"], last=st.Screen("exact", "a"), until="done")
        self.assertEqual(out[1:], ["b", "done"])

    def test_press_first(self):
        out = self.run_watch(["old done", "old done\nnew done"], last=st.Screen("exact", ""),
                             until="done", steps=["A"])
        self.assertEqual(self.p.calls[:3], ["look", ("press", {"steps": ["A"]}), "look"])
        self.assertEqual(out[1:], ["new done"])

    def test_failed_press_ends_it(self):
        self.pressed = {"isError": True, "content": [{"type": "text", "text": "nothing was pressed"}]}
        with self.assertRaisesRegex(RuntimeError, "nothing was pressed"):
            self.run_watch(["a"], steps=["UP+DOWN"])

    def test_closed_homebrew_ends_it(self):
        menu = st.Screen("recognized", "There was a problem")
        out = self.run_watch(["a", "a\nb", st.Screen("none", ""), menu, menu], until="done")
        self.assertIn("closed", out[0])
        self.assertEqual(out[1:], ["b", "[screen: recognized]", "There was a problem"])

    def test_menu_text(self):
        menus = [st.Screen("recognized", t) for t in ("Loading", "Loading", "New game\nLoad game")]
        self.run_watch(menus, until="load game")
        self.assertTrue(self.found)

    def test_sleeping_console(self):
        with self.assertRaisesRegex(st.NoPicture, "wake"):
            self.run_watch(["a", None, None, None])
        self.run_watch(["a", None, None, "a\ndone"], until="done")      # a short gap is fine
        self.assertTrue(self.found)

    def test_long_output_is_cut(self):
        out = self.run_watch(["", "\n".join(f"{n} x" for n in range(400))], seconds=1)
        self.assertEqual(len([l for l in out if l.endswith(" x")]), 150)
        self.assertIn("left out", self.report)


@unittest.skipUnless(sys.platform == "darwin", "needs macOS")
class RealPicture(unittest.TestCase):
    def test_settings_screen(self):
        with open(os.path.join(ROOT, "docs/images/system-version.jpg"), "rb") as f:
            self.assertIn("Currently 23.0.0", st.read_screen(f.read()).text)


if __name__ == "__main__":
    unittest.main()
