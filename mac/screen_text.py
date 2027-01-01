#!/usr/bin/env python3
"""Turn Switch 2 screenshots into text, for models that cannot see pictures. macOS only.

  screen_text.py read < shot.jpg     print the screen as text
  screen_text.py mcp                 MCP server with text in place of pictures, and with "watch"
  screen_text.py watch [--until TEXT] [--seconds N] [STEP...]
                                     press, then print what appears on the screen

Homebrew console screens (libnx, 80 x 45 characters) are compared with the font that drew
them, so they come out exact. All other screens go through macOS text recognition, which can
misread small text; the selected item is found by its coloured frame.
"""
import argparse
import base64
import collections
import difflib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WIDTH, HEIGHT, CELL = 1280, 720, 16         # the size homebrew consoles draw at
ALL = (1 << CELL * CELL) - 1
SAME = 24                                   # pixels of 256 that may differ in a known character

NOTE = """
Your screens arrive as text, not pictures. "exact" text is reliable to the character.
"recognized" text can have wrong digits or letters, and icons are missing from it.
>>text<< is the selected item, the one A acts on. On the HOME menu the line above the games
names the selected one. If nothing is marked, the selection is unknown: do not guess.
To follow a running program call watch once instead of taking screenshots again and again."""

SERVER = [os.path.join(HERE, "..", "switch2"), "mcp"]
LONGEST = 300                               # seconds of one watch
WATCH = {
    "name": "watch",
    "description": "Wait for text on the screen and return only the lines that are new since you "
                   "last saw it. Made for homebrew that prints its progress: also collects lines "
                   "that scroll away. Ends when the text in until appears, when the homebrew "
                   "closes, or after the given seconds; call it again to go on.",
    "inputSchema": {"type": "object", "properties": {
        "until": {"type": "string", "description": "end when this appears in a new line, upper "
                                                   "and lower case are the same"},
        "seconds": {"type": "integer", "minimum": 1, "maximum": LONGEST, "default": 45},
        "steps": {"type": "array", "items": {"type": "string"},
                  "description": "press these first, as in press, so that nothing is missed "
                                 "in between"}}}}

Screen = collections.namedtuple("Screen", "kind text")      # kind: exact, recognized or none


def load_glyphs():
    with open(os.path.join(HERE, "console_font.bin"), "rb") as f:
        font = f.read()
    return [(int.from_bytes(struct.pack(">16H", *struct.unpack_from("<16H", font, c * 32)), "big"),
             chr(c)) for c in range(33, 127)]


GLYPHS = load_glyphs()


def planes(jpeg):
    """Blue, green and red bytes of the picture at 1280x720, top row first."""
    with tempfile.TemporaryDirectory() as d:
        source, bmp = os.path.join(d, "a.jpg"), os.path.join(d, "a.bmp")
        with open(source, "wb") as f:
            f.write(jpeg)
        subprocess.run(["sips", "-s", "format", "bmp", "-z", str(HEIGHT), str(WIDTH), source,
                        "--out", bmp], check=True, capture_output=True, timeout=30)
        with open(bmp, "rb") as f:
            b = f.read()
    start, = struct.unpack_from("<I", b, 10)
    w, h = struct.unpack_from("<ii", b, 18)
    bits, = struct.unpack_from("<H", b, 28)
    if (w, abs(h)) != (WIDTH, HEIGHT) or bits not in (24, 32):
        raise RuntimeError(f"unexpected picture: {w}x{h}, {bits} bits")
    step = bits // 8
    stride = (w * step + 3) // 4 * 4
    rows = [b[start + y * stride:start + y * stride + w * step] for y in range(HEIGHT)]
    if h > 0:
        rows.reverse()
    whole = b"".join(rows)
    return whole[0::step], whole[1::step], whole[2::step]


def read_cell(colours, column, line):
    """(character, pixels that differ, inverted) or None for an empty cell."""
    best = None
    for plane in colours:                   # coloured text can be invisible in one of them
        px = b"".join(plane[y * WIDTH + column * CELL:y * WIDTH + (column + 1) * CELL]
                      for y in range(line * CELL, (line + 1) * CELL))
        low, high = min(px), max(px)
        if best is None or high - low > best[0]:
            best = high - low, (low + high) // 2, px
    contrast, middle, px = best
    if contrast < 40:
        return None
    bits = int(px.translate(bytes(48 + (v > middle) for v in range(256))), 2)
    plain = min((bin(bits ^ g).count("1"), c) for g, c in GLYPHS)
    inverse = min((bin(bits ^ ALL ^ g).count("1"), c) for g, c in GLYPHS)
    distance, character = min(plain, inverse)
    return character, distance, inverse < plain


def console_text(colours):
    """The text of a homebrew console screen, or None when this is another kind of screen."""
    lines, known, total = [], 0, 0
    for line in range(HEIGHT // CELL):
        out, inverted, used = "", 0, 0
        for column in range(WIDTH // CELL):
            cell = read_cell(colours, column, line)
            if cell is None:
                out += " "
                continue
            character, distance, inverse = cell
            good = distance <= SAME
            out += character if good else "\ufffd"
            known, total = known + good, total + 1
            inverted, used = inverted + (good and inverse), used + 1
        out = out.rstrip()
        lines.append(f">>{out}<<" if used and inverted * 2 > used else out)
        if total > 60 and known * 2 < total:
            return None
    if not total or known < total * 0.8:
        return None
    return "\n".join(lines).strip("\n")


def frame_mask(colours):
    """1 for each bright, coloured pixel: the selection frame runs from blue to pink and cyan."""
    return bytes(max(c) > 180 and max(c) - min(c) > 18 for c in zip(*colours))


def is_selected(mask, x, y, w, h):
    """Is this piece of text inside a closed selection frame?"""
    x0, x1, y0, y1 = max(int(x), 0), min(int(x + w), WIDTH - 1), int(y), int(y + h)

    def row(line, left, right):             # share of the line that is frame, 2 pixels of play
        near = [mask[l * WIDTH + left:l * WIDTH + right] for l in range(line - 2, line + 3)
                if 0 <= l < HEIGHT]
        return sum(map(any, zip(*near))) / max(right - left, 1)

    def column(at, top, low):
        return sum(1 in mask[l * WIDTH + max(at - 2, 0):l * WIDTH + min(at + 3, WIDTH)]
                   for l in range(top, low)) / max(low - top, 1)

    top = next((l for l in range(y0 - 4, max(y0 - 70, 0), -1) if row(l, x0, x1) > 0.9), None)
    low = next((l for l in range(y1 + 4, min(y1 + 70, HEIGHT)) if row(l, x0, x1) > 0.9), None)
    if top is None or low is None or row(y0 - 3, x0, x1) > 0.5:     # no frame, or a filled badge
        return False
    top, low = top - 3, low + 3             # from the inner edge to the middle of the line
    inner = top + 12, low - 12              # without the round corners
    left = next((c for c in range(x0 - 4, 0, -1) if column(c, *inner) > 0.8), None)
    right = next((c for c in range(x1 + 4, WIDTH) if column(c, *inner) > 0.8), None)
    return (left is not None and right is not None and row(top, left, right) > 0.8
            and row(low, left, right) > 0.8
            # Only a thin line counts: game pictures are colourful all over.
            and max(row(top + 10, left + 12, right - 12), row(low - 10, left + 12, right - 12),
                    column(left + 10, *inner), column(right - 10, *inner)) < 0.3)


def recognize(jpeg):
    """Pieces of text as (x, y, width, height, text) in 1280x720 pixels."""
    p = subprocess.run(["osascript", "-l", "JavaScript", os.path.join(HERE, "ocr.js")],
                       input=jpeg, capture_output=True, timeout=120)
    if p.returncode:
        raise RuntimeError(p.stderr.decode().strip()[-300:])
    pieces = []
    for line in filter(None, p.stdout.decode().rstrip("\n").split("\n")):
        x, y, w, h, confidence, words = line.split("\t", 5)
        if float(confidence) >= 0.5:
            pieces.append((float(x) * WIDTH, float(y) * HEIGHT, float(w) * WIDTH,
                           float(h) * HEIGHT, words))
    return pieces


def menu_text(pieces, mask):
    """Pieces of text in reading order, with the selected one marked."""
    hbmenu = any(words.startswith("hbmenu") and y < 80 for _, y, _, _, words in pieces)
    rows = []
    for x, y, w, h, words in sorted(pieces, key=lambda p: p[1] + p[3] / 2):
        middle = y + h / 2
        # hbmenu shows the full name of the selected item in large letters above the row.
        if (abs(x - 490) < 8 and 145 < middle < 200) if hbmenu else is_selected(mask, x, y, w, h):
            words = f">>{words}<<"
        if rows and middle - rows[-1][0] < 10:
            rows[-1][1].append((x, words))
        else:
            rows.append((middle, [(x, words)]))
    return "\n".join(" | ".join(words for _, words in sorted(row)) for _, row in rows)


def read_screen(jpeg):
    colours = planes(jpeg)
    words = console_text(colours)
    if words:
        return Screen("exact", words)
    words = menu_text(recognize(jpeg), frame_mask(colours))
    return Screen("recognized", words) if words else Screen("none", "")


def label(screen):
    return {"exact": "[screen: homebrew console, exact]\n", "recognized": "[screen: recognized]\n",
            "none": "[screen: no text on it]"}[screen.kind] + screen.text


class Changes:
    """Collects the lines that appear on a homebrew console, also while it scrolls."""
    JUMP = "[the whole screen changed here, lines in between may be missing]"

    def __init__(self, text):
        self.rows = [[line] for line in text.split("\n")]   # a row is shared with self.new
        self.new = []

    def update(self, text):
        old, lines = [row[0] for row in self.rows], text.split("\n")
        steps = difflib.SequenceMatcher(None, old, lines, autojunk=False).get_opcodes()
        kept = any(tag == "equal" and any(old[i:k]) for tag, i, k, _, _ in steps)
        if any(old) and not kept and len(lines) >= 40:       # a full screen scrolled by at once
            self.new.append([self.JUMP])
        rows = []
        for tag, i, k, j, m in steps:
            if tag == "equal":
                rows += self.rows[i:k]
                continue
            in_place = kept and i == j and k - i == m - j <= 3      # such as a counter
            for line in lines[j:m]:
                redrawn = i < k and old[i] and (in_place or line.startswith(old[i]))
                row = self.rows[i] if redrawn else [line]
                row[0] = line
                if line and not any(row is r for r in self.new):
                    self.new.append(row)
                rows.append(row)
                i += 1
        self.rows = rows

    def lines(self):
        return [row[0] for row in self.new if row[0]]


def contains(lines, words):
    """Is this text in the lines? A full line goes on in the next one."""
    joined = "".join(line if len(line) == WIDTH // CELL else line + "\n"
                     for line in lines if line != Changes.JUMP)
    return words.casefold() in joined.casefold()


def fold(lines):
    """Blocks of up to 3 lines that repeat are written once, with a count."""
    out, i = [], 0
    while i < len(lines):
        for size in (1, 2, 3):
            block, times = lines[i:i + size], 1
            while lines[i + times * size:i + (times + 1) * size] == block:
                times += 1
            if times > 2:
                out += block + [f"[{'this line' if size == 1 else f'these {size} lines'} "
                                f"{times} times or more]"]
                i += times * size
                break
        else:
            out.append(lines[i])
            i += 1
    return out


class NoPicture(Exception):
    pass


class Proxy:
    """Stands between an agent and the MCP server on the KVM. One request at a time."""

    def __init__(self, command=SERVER):
        self.server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       text=True)
        self.last = None                    # the screen the agent saw last

    def close(self):
        self.server.stdin.close()
        self.server.wait(15)

    def send(self, line):
        self.server.stdin.write(line.rstrip("\n") + "\n")
        self.server.stdin.flush()

    def receive(self):
        line = self.server.stdout.readline()
        if not line:
            raise ConnectionError("the connection to the KVM is lost")
        return json.loads(line)

    def call(self, name, **args):
        self.send(json.dumps({"jsonrpc": "2.0", "id": "proxy", "method": "tools/call",
                              "params": {"name": name, "arguments": args}}))
        return self.receive()["result"]

    def look(self, result=None):
        """The screen now, or the one in this result."""
        parts = (result or self.call("screenshot"))["content"]
        for part in parts:
            if part["type"] == "image":
                return read_screen(base64.b64decode(part["data"]))
        raise NoPicture(parts[-1]["text"])

    def watch(self, until="", seconds=45, steps=()):
        """(report, has the text appeared)"""
        if not isinstance(until, str) or type(seconds) is not int or not 1 <= seconds <= LONGEST:
            raise ValueError(f"until is a text and seconds a number from 1 to {LONGEST}")
        if steps:
            before = self.look()            # older lines must not count as the result
            pressed = self.call("press", steps=steps)
            if pressed.get("isError"):
                raise RuntimeError("\n".join(p["text"] for p in self.pictures_to_text(pressed)["content"]))
        else:
            before = self.last or self.look()
        changes = Changes(before.text if before.kind == "exact" else "")
        console, elsewhere, blind, screen = before.kind == "exact", 0, 0, before
        start = time.monotonic()
        found = gone = False
        while True:
            began = time.monotonic()
            try:
                screen, blind = self.look(), 0
            except NoPicture:
                blind += 1
                if blind == 3:
                    raise
            else:
                if screen.kind == "exact":
                    console, elsewhere = True, 0
                    changes.update(screen.text)
                    found = bool(until) and contains(changes.lines(), until)
                elif screen.kind == "recognized":
                    elsewhere += 1
                    fresh = [l for l in screen.text.split("\n") if l not in before.text.split("\n")]
                    found = bool(until) and contains(fresh, until)
                    gone = console and elsewhere == 2        # not just a picture fading in
            now = time.monotonic()
            if found or gone or now - start >= seconds:
                break
            time.sleep(max(0.0, min(1 - (now - began), start + seconds - now)))
        self.last = screen
        took = round(time.monotonic() - start)
        if found:
            head = f'"{until}" appeared after {took} s'
        elif gone:
            head = f"the homebrew console closed after {took} s"
        else:
            head = f"{took} s are over" + (f', "{until}" did not appear' if until else "")
            if until and contains(before.text.split("\n"), until):
                head += ". It was already on the screen before, and only new lines count"
        lines = fold(changes.lines())
        out = [f"[watch: {head}]"]
        if len(lines) > 150:
            out.append(f"[{len(lines) - 150} earlier new lines left out]")
        if console:
            out += lines[-150:] or ["[no new lines]"]
        if screen.kind != "exact":
            out.append(label(screen))
        return "\n".join(out), found

    def pictures_to_text(self, result):
        for i, part in enumerate(result.get("content", [])):
            if part.get("type") == "image":
                try:
                    self.last = read_screen(base64.b64decode(part["data"]))
                    words = label(self.last)
                except Exception as e:      # the agent is told; the buttons were pressed all the same
                    words = f"[screen: cannot be read, {type(e).__name__}: {e}]"
                result["content"][i] = {"type": "text", "text": words}
        return result

    def translate(self, message):
        """An MCP reply with text in place of its pictures."""
        result = message.get("result")
        if not isinstance(result, dict):
            return message
        if "instructions" in result:
            result["instructions"] += NOTE
        for t in result.get("tools", []):
            if t["name"] == "screenshot":
                t["description"] = "The console's screen as text." + NOTE
                t["inputSchema"] = {"type": "object", "properties": {}}
            elif t["name"] == "press":
                t["description"] = t["description"].replace("return the screen",
                                                            "return the screen as text", 1)
        if "tools" in result:
            result["tools"].append(WATCH)
        self.pictures_to_text(result)
        return message

    def handle(self, line):
        """One line from the agent -> the reply, or None for a notification."""
        try:
            message = json.loads(line)
        except ValueError:
            message = {"id": None}          # the server answers that it is not JSON
        params = message.get("params") or {}
        try:
            if message.get("method") == "tools/call" and params.get("name") == "watch":
                try:
                    result = {"content": [{"type": "text",
                                           "text": self.watch(**params.get("arguments") or {})[0]}]}
                except ConnectionError:
                    raise
                except Exception as e:
                    result = {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}],
                              "isError": True}
                return {"jsonrpc": "2.0", "id": message.get("id"), "result": result}
            self.send(line)
            return self.translate(self.receive()) if "id" in message else None
        except ConnectionError as e:
            if "id" not in message:
                return None
            words = f"{e}. If this was a press, some of the buttons may have been pressed"
            return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32000, "message": words}}


def main():
    if sys.platform != "darwin":
        sys.exit("reading the screen as text needs macOS")
    command, args = (sys.argv[1], sys.argv[2:]) if sys.argv[1:] else ("", [])
    if command == "read":
        jpeg = sys.stdin.buffer.read()
        if not jpeg:
            sys.exit(1)                     # the screenshot command has already said why
        print(label(read_screen(jpeg)))
    elif command == "mcp":
        proxy = Proxy()
        for line in sys.stdin:
            reply = proxy.handle(line) if line.strip() else None
            if reply:
                print(json.dumps(reply), flush=True)
            if proxy.server.poll() is not None:
                sys.exit("the connection to the KVM is lost")      # the client can start a new one
        proxy.close()
    elif command == "watch":
        p = argparse.ArgumentParser(prog="switch2 watch")
        p.add_argument("--until", default="", metavar="TEXT")
        p.add_argument("--seconds", type=int, default=45, metavar="N")
        p.add_argument("steps", nargs="*", metavar="STEP")
        o = p.parse_args(args)
        proxy = Proxy()
        try:
            report, found = proxy.watch(o.until, o.seconds, o.steps)
        except (NoPicture, ConnectionError, RuntimeError, ValueError) as e:
            sys.exit(str(e))
        finally:
            proxy.close()
        print(report)
        sys.exit(bool(o.until) and not found)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
