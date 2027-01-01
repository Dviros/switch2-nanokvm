#!/usr/bin/env python3
"""See and control a Nintendo Switch 2 from a NanoKVM Go or Go+.

Runs on the KVM as root, standard library only. It presents the KVM to the console as
a wired Pro Controller (057E:2009). The KVM's own USB gadget (g0: keyboard, mouse,
touch) is only unbound, never edited, so `off` or a reboot brings it back.

  switch2.py on | off | status    controller on, back to keyboard and mouse, state
  switch2.py press STEP...        press buttons in order, for example:
      A  DOWN*3  L+R              one button, repeated, two at once
      HOME:1200  wait:500         hold or pause, in milliseconds
      LS:100,0:300  RS:0,-50      sticks, -100..100, up is positive
      "R:300>R+A:150>R:6000"      ">" goes on without releasing
      menu sleep hbmenu civ7 kaihen    shortcuts, see SHORTCUTS below
  switch2.py wake                 wake the console and bring the picture back
  switch2.py redock               restart the dock chip, as if docked again
  switch2.py check ADDRESS        frozen? presses HOME, compares the screen, pings
  switch2.py shot [X Y W H]       JPEG of the screen on stdout
  switch2.py log                  every controller report, both ways

Buttons: A B X Y L R ZL ZR PLUS MINUS HOME CAPTURE L3 R3 UP DOWN LEFT RIGHT SL SR.

Protocol sources: dekuNukem/Nintendo_Switch_Reverse_Engineering, mzyy94/nscon. The
calibration bytes come from omakoto/raspberry-switch-control.
"""
import fcntl
import glob
import ipaddress
import json
import os
import select
import socket
import subprocess
import sys
import time

ROOT = "/sys/kernel/config/usb_gadget"
KVM, PAD = ROOT + "/g0", ROOT + "/switch2"
UDC = "8000000.dwc3"
UNIT = "switch2-pad"
SOCK, LOG, LOCK = "/run/switch2.sock", "/run/switch2.log", "/run/switch2.lock"
DOCK = "/proc/lt7911_info"                # the KVM's video and dock chip
TICK = 0.008
POWER_HELP = ("USB cannot press the POWER button: a person has to hold it for at least "
              "20 seconds, release it, and press it once to start. That ends kaiHEN and "
              "unsaved games.")
MAC = bytes.fromhex("00005e00535e")
DESC = bytes.fromhex(
    "050115000904A1018530050105091901290A150025017501950A5500650081020509190B290E"
    "150025017501950481027501950281030B01000100A1000B300001000B310001000B32000100"
    "0B35000100150027FFFF0000751095048102C00B39000100150025073500463B016514750495"
    "0181020509190F2912150025017501950481027508953481030600FF852109017508953F8103"
    "858109027508953F8103850109037508953F9183851009047508953F9183858009057508953F"
    "9183858209067508953F9183C0")
# name -> (byte, bit) in the three button bytes: right, shared, left
BTN = {"Y": (0, 0), "X": (0, 1), "B": (0, 2), "A": (0, 3), "R": (0, 6), "ZR": (0, 7),
       "MINUS": (1, 0), "PLUS": (1, 1), "R3": (1, 2), "L3": (1, 3), "HOME": (1, 4),
       "CAPTURE": (1, 5), "DOWN": (2, 0), "UP": (2, 1), "RIGHT": (2, 2), "LEFT": (2, 3),
       "SR": (2, 4), "SL": (2, 5), "L": (2, 6), "ZL": (2, 7)}
# What the console reads from the controller's flash; everything else is 0xFF.
SPI = {0x6012: "03a0", 0x601B: "02",
       0x6020: "f0ff8900f001004000400040f9ff06000900e73be73be73b",
       0x603D: "ba156211b87f29065bffe77e0e36569e8560ff323232",
       0x6080: "50fd0000c60f0f30619630f3d41454411554c7799c333663",
       0x6098: "0f30619630f3d41454411554c7799c333663",
       0x8026: "b2a1beff3e00f001004000400040fefffeff0800e73be73be73b"}


def put(path, val):
    with open(path, "wb" if isinstance(val, bytes) else "w") as f:
        f.write(val)


def get(path):
    with open(path) as f:
        return f.read().strip()


# ---- protocol -------------------------------------------------------------

def body(buttons=(), ls=(0, 0), rs=(0, 0)):
    """11 bytes every report carries: power, buttons, sticks, rumble state."""
    b = bytearray(3)
    for name in buttons:
        i, bit = BTN[name]
        b[i] |= 1 << bit
    out = bytes([0x81]) + bytes(b)
    for x, y in (ls, rs):
        x, y = (max(0, min(4095, 2048 + round(v * 20.47))) for v in (x, y))
        out += bytes([x & 255, (y & 15) << 4 | x >> 8, y >> 4])
    return out + b"\0"


NEUTRAL = body()
SHORTCUTS = {
    "menu": ["HOME:1200"],                       # quick settings; Sleep Mode is on top
    "sleep": ["HOME:1200", "wait:900", "A"],
    # kaiHEN's homebrew menu, from the HOME menu with a game selected and none open.
    # R stays down until it is up; the second A answers "Who's using the software?".
    "hbmenu": ["R:300>R+A:150>R:1800>R+A:150>R:8000"],
    # Civilization VII selected on the HOME menu and closed: start it, pick the user and
    # this controller, skip the videos, stop with "Load Game" highlighted. B skips a video
    # and does nothing on the main menu, so loading times do not matter.
    "civ7": ["A", "wait:1500", "A", "wait:15000", "L+R:200", "wait:900", "A"]
            + ["wait:2000", "B"] * 17 + ["wait:1500", "DOWN", "wait:700", "DOWN", "wait:700"],
    # The same, then open "Load Game": starts kaiHEN if the prepared save is installed.
    # Only on a console where kaiHEN is not running yet.
    "kaihen": ["civ7", "A"],
}


def spi(addr, n):
    mem = bytearray(b"\xff" * n)
    for start, data in SPI.items():
        for i, v in enumerate(bytes.fromhex(data)):
            if addr <= start + i < addr + n:
                mem[start + i - addr] = v
    return bytes(mem)


def crc8(data):
    c = 0
    for v in data:
        c ^= v
        for _ in range(8):
            c = (c << 1 ^ 7 if c & 0x80 else c << 1) & 255
    return c


# NFC/IR chip in standby. Without the right checksum the console asks ~280 times.
MCU = bytes([1, 0, 255, 0, 8, 0, 27, 1]).ljust(33, b"\0")
MCU += bytes([crc8(MCU)])


def answer(p, now):
    """Reply (64 bytes, or None) to one report from the console."""
    if p[0] == 0x80:
        if p[1] == 0x01:
            r = bytes([0x81, 1, 0, 3]) + MAC
        elif p[1] in (0x02, 0x03):
            r = bytes([0x81, p[1]])
        else:
            return None
    elif p[0] == 0x01 and len(p) > 15:
        sub, arg = p[10], p[11:]
        if sub == 0x01:
            ack, data = 0x81, b"\x03\x01"
        elif sub == 0x02:
            ack, data = 0x82, b"\x03\x48\x03\x02" + MAC + b"\x03\x01"
        elif sub == 0x04:
            ack, data = 0x83, b""
        elif sub == 0x10:
            n = min(arg[4], 29)
            ack, data = 0x90, arg[:4] + bytes([n]) + spi(arg[0] | arg[1] << 8, n)
        elif sub == 0x21:
            ack, data = 0xA0, MCU
        else:
            ack, data = 0x80, b""
        r = bytes([0x21, 0]) + now + bytes([ack, sub]) + data
    else:
        return None
    return r.ljust(64, b"\0")


def duration(text):
    ms = int(text)
    if not 0 <= ms <= 60000:
        raise ValueError("times are 0 to 60000 ms: " + text)
    return ms


class Unsure(SystemExit):
    """It is not known whether the buttons were pressed. Exit code 3."""


def parse(token):
    """One token -> list of (report body, hold_ms, gap_ms)."""
    if token.lower() in SHORTCUTS:
        return [s for t in SHORTCUTS[token.lower()] for s in parse(t)]
    token, _, times = token.partition("*")
    if ">" in token:
        steps = [parse(t)[0] for t in token.split(">")]
        return [(b, hold, 0) for b, hold, _ in steps[:-1]] + steps[-1:]
    if token.lower().startswith("wait:"):
        return [(NEUTRAL, duration(token[5:]), 0)]
    buttons, sticks, hold = [], {"LS": (0, 0), "RS": (0, 0)}, 100
    parts = token.upper().split("+")
    for i, part in enumerate(parts):
        f = part.split(":")
        if f[0] in sticks:
            x, y = (int(v) for v in f[1].split(","))
            if max(abs(x), abs(y)) > 100:
                raise ValueError("stick values are -100..100: " + part)
            sticks[f[0]], rest = (x, y), f[2:]
        elif f[0] in BTN:
            buttons.append(f[0])
            rest = f[1:]
        else:
            raise ValueError("unknown button: " + f[0])
        if rest:
            if i != len(parts) - 1 or len(rest) != 1:
                raise ValueError("the hold time goes last: " + token)
            hold = duration(rest[0])
    for a, b in (("UP", "DOWN"), ("LEFT", "RIGHT")):
        if a in buttons and b in buttons:
            raise ValueError(f"no controller can press {a} and {b} together: {token}")
    count = int(times or 1)
    if not 1 <= count <= 100:
        raise ValueError("repeat 1 to 100 times: " + times)
    return [(body(buttons, sticks["LS"], sticks["RS"]), hold, 80)] * count


# ---- USB gadget -----------------------------------------------------------

def bind(gadget, on):
    put(gadget + "/UDC", UDC if on else "\n")


def create():
    os.makedirs(PAD, exist_ok=True)
    if os.path.islink(PAD + "/configs/c.1/hid.pro"):
        return
    for k, v in (("idVendor", "0x057e"), ("idProduct", "0x2009"),
                 ("bcdDevice", "0x0200"), ("bcdUSB", "0x0200")):
        put(f"{PAD}/{k}", v)
    os.makedirs(PAD + "/strings/0x409", exist_ok=True)
    for k, v in (("serialnumber", "000000000001"), ("manufacturer", "Nintendo Co., Ltd."),
                 ("product", "Pro Controller")):
        put(f"{PAD}/strings/0x409/{k}", v)
    os.makedirs(PAD + "/configs/c.1", exist_ok=True)
    put(PAD + "/configs/c.1/bmAttributes", "0xa0")
    put(PAD + "/configs/c.1/MaxPower", "500")
    fn = PAD + "/functions/hid.pro"
    os.makedirs(fn, exist_ok=True)
    put(fn + "/protocol", "0")
    put(fn + "/subclass", "0")
    put(fn + "/report_length", "64")
    put(fn + "/report_desc", DESC)
    if os.path.exists(fn + "/wakeup_on_write"):
        put(fn + "/wakeup_on_write", "1")
    os.symlink(fn, PAD + "/configs/c.1/hid.pro")


def node():
    want = get(PAD + "/functions/hid.pro/dev")
    for p in glob.glob("/dev/hidg*"):
        r = os.stat(p).st_rdev
        if f"{os.major(r)}:{os.minor(r)}" == want:
            return p
    raise SystemExit("controller device node not found")


def state():
    return get(f"/sys/class/udc/{UDC}/state")


# ---- picture --------------------------------------------------------------

def video():
    return get(DOCK + "/status") == "stable"


def redock():
    """Restart the dock chip: to the console this is being docked again.
    Only while the console is awake: docked in its sleep, it shows no picture until
    after one more full sleep and wake."""
    put(DOCK + "/power", "0")
    time.sleep(0.3)
    put(DOCK + "/power", "1")


# ---- daemon ---------------------------------------------------------------

def serve():
    """Owns the controller: answers the console, streams state, runs commands."""
    create()
    for g in glob.glob(ROOT + "/*"):
        if get(g + "/UDC"):
            bind(g, False)
    time.sleep(0.5)
    try:
        bind(PAD, True)
    except OSError:
        bind(KVM, True)
        raise
    fd = os.open(node(), os.O_RDWR | os.O_NONBLOCK)
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o600)
    srv.listen(4)
    if os.path.exists(LOG):
        os.replace(LOG, LOG + ".1")
    log = open(LOG, "w", buffering=1)
    t0 = time.monotonic()
    log.write(f"# start {time.strftime('%F %T')}; seconds, direction, report\n")
    last_state = None
    replies, queue, client = [], [], None
    now, until, gap, count, streaming = NEUTRAL, 0.0, 0, 0, False
    sent, nxt = 0, 0.0
    while True:
        t = time.monotonic()
        if t >= until:                     # advance the button sequence
            if gap:
                now, until, gap = NEUTRAL, t + gap / 1000, 0
            elif queue:
                now, hold, gap = queue.pop(0)
                until = t + hold / 1000
            else:
                now = NEUTRAL
                if client:
                    try:
                        client.sendall(b"ok\n" if streaming else b"not connected\n")
                    except OSError:
                        pass
                    client.close()
                    client = None
        want_write = bool(replies) or (streaming and t >= nxt)
        rd, wr, _ = select.select([fd] + ([] if client else [srv]),
                                  [fd] if want_write else [], [], 0.002)
        if srv in rd:
            client, _ = srv.accept()
            client.settimeout(2)
            try:
                line = client.makefile().readline()
                if line.strip() == "status":
                    client.sendall(json.dumps({"console_ready": streaming, "reports": sent}
                                              ).encode() + b"\n")
                    client.close()
                    client = None
                else:
                    queue = [(bytes.fromhex(b), hold, gap) for b, hold, gap in json.loads(line)]
            except (ValueError, TypeError, OSError) as e:
                try:
                    client.sendall(f"error: {e}\n".encode())
                except OSError:
                    pass
                client.close()
                client = None
        if fd in rd:
            try:
                p = os.read(fd, 64)
            except BlockingIOError:
                p = b""
            if len(p) > 1:
                if p[0] == 0x80 and p[1] in (0x04, 0x05):
                    streaming = p[1] == 0x04
                r = answer(p, now)
                if r:
                    replies.append(r)
                log.write(f"{t - t0:9.3f} < {p.rstrip(bytes(1)).hex() or '00'}\n")
                if log.tell() > 20_000_000:
                    log.close()
                    os.replace(LOG, LOG + ".1")
                    log = open(LOG, "w", buffering=1)
        if fd in wr:
            if replies:
                out = bytearray(replies[0])
                if out[0] == 0x21:
                    out[1] = count
            else:
                out = (bytes([0x30, count]) + now).ljust(64, b"\0")
                nxt = max(nxt + TICK, t)
            try:
                os.write(fd, bytes(out))
                sent += 1
                count = (count + 1) & 255
                if replies or now != last_state:      # unchanged state is not repeated
                    log.write(f"{t - t0:9.3f} > {bytes(out).rstrip(bytes(1)).hex()}\n")
                    last_state = last_state if replies else now
                if replies:
                    replies.pop(0)
            except BlockingIOError:
                pass
            except OSError as e:           # cable out or console asleep
                streaming = False
                log.write(f"{t - t0:8.3f} usb: {e}\n")
                time.sleep(0.2)


def ask(line, timeout=5.0):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect(SOCK)
        s.sendall(line.encode() + b"\n")
        return s.makefile().readline().strip()


def running():
    try:
        return json.loads(ask("status"))
    except (OSError, ValueError):
        return None


def ready(seconds):
    for _ in range(int(seconds * 4)):
        st = running()
        if st and st["console_ready"]:
            return True
        time.sleep(0.25)
    return False


def on():
    st = running()
    if st and st["console_ready"]:
        return True
    if st and state() in ("configured", "suspended"):
        # Probably asleep. Use the link we have: a sleeping console can take half a
        # minute to notice a controller that was plugged in again.
        for _ in range(4):
            put(f"/sys/class/udc/{UDC}/srp", "1")      # USB remote wakeup
            if ready(2):
                return True
    subprocess.run(["systemctl", "stop", UNIT], capture_output=True)
    subprocess.run(["systemctl", "reset-failed", UNIT], capture_output=True)
    subprocess.run(["systemd-run", "--quiet", "--unit=" + UNIT, "--property=Nice=-5",
                    sys.executable, os.path.abspath(__file__), "serve"], check=True)
    return ready(40)


def off():
    subprocess.run(["systemctl", "stop", UNIT], capture_output=True)
    for g in glob.glob(ROOT + "/*"):
        if g != KVM and get(g + "/UDC"):
            bind(g, False)
            time.sleep(0.5)
    if get(KVM + "/UDC") != UDC:
        bind(KVM, True)


def press(tokens):
    try:
        steps = [s for t in tokens for s in parse(t)]
    except (ValueError, IndexError) as e:
        raise SystemExit(f"nothing was pressed, bad step: {e}")
    if not steps:
        raise SystemExit("nothing to press")
    if not on():
        raise SystemExit("nothing was pressed, the console has not accepted the controller; see "
                         + LOG)
    try:
        r = ask(json.dumps([(b.hex(), hold, gap) for b, hold, gap in steps]),
                10 + sum(hold + gap for _, hold, gap in steps) / 1000)
    except (ConnectionRefusedError, FileNotFoundError):
        raise SystemExit("nothing was pressed, the controller program is not running") from None
    except OSError as e:
        r = str(e)
    if r.startswith("error:"):
        raise SystemExit("nothing was pressed, " + r)
    if r != "ok":
        raise Unsure("unknown result, some of the buttons may have been pressed. Look at the "
                     f"screen before you press again ({r or 'no answer from the controller'})")


def picture_within(seconds):
    for _ in range(seconds * 2):
        if video():
            return True
        time.sleep(0.5)
    return False


def wake():
    """Wake the console and bring the picture back. Does nothing if there is a picture."""
    if video():
        return
    for attempt in range(3):
        if attempt:                        # docked in its sleep: needs one full cycle
            press(["L*3", "wait:1500", "HOME", "wait:1200", "sleep"])
            time.sleep(12)
        press(["HOME:200"])                # on() inside gives the USB wake signal
        time.sleep(4)                      # really awake before the chip restarts
        if not video():
            redock()
        if picture_within(12):
            time.sleep(1.5)
            press(["L*3"])                 # lock screen; L cannot start anything
            return
    raise SystemExit("still no picture; replug the cable at the console end")


def shot(x=0, y=0, w=0, h=0):
    """Fresh frame from kvm_vin; works while somebody else watches the web page."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(8)
        s.connect("/run/kvm/vin_snapshot.sock")
        s.sendall(json.dumps({"version": 1, "cmd": "capture_fresh", "quality": 85,
                              "timeout_ms": 5000, "x": x, "y": y, "w": w, "h": h}
                             ).encode() + b"\n")
        f = s.makefile("rb")
        head = json.loads(f.readline(65537))
        if not head.get("ok"):
            raise SystemExit("no picture; the console may be asleep, try: wake")
        jpeg = f.read(head["size"])
    if len(jpeg) != head["size"]:
        raise SystemExit("screenshot cut short")
    return jpeg


def frame():
    try:
        return shot()
    except (SystemExit, OSError):
        return None


def verdict(before, after, network):
    """What a HOME press and a ping say about the console."""
    if after is None:
        return ("no picture: asleep or off. Use wake. If wake fails twice, a person has to "
                "press POWER.")
    if before != after:
        return "responding: the screen changed after HOME"
    if network:
        return ("not reacting to HOME, but on the network: probably busy. Wait a minute and "
                "check again.")
    return ("frozen: no reaction to HOME and no answer to ping. " + POWER_HELP)


def check(address):
    address = str(ipaddress.ip_address(address))
    before = frame()
    try:
        press(["HOME:200"])
    except (SystemExit, OSError):
        pass                               # a frozen console may drop the controller too
    time.sleep(2)
    after = frame()
    network = subprocess.run(["ping", "-c", "3", "-W", "2", address],
                             capture_output=True).returncode == 0
    return verdict(before, after, network)


def main(argv):
    cmd, args = (argv[0], argv[1:]) if argv else ("help", [])
    if cmd in ("on", "off", "press", "status", "wake", "redock", "check"):   # one caller at a time
        lock = open(LOCK, "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
    if cmd == "serve":
        serve()
    elif cmd == "on":
        if not on():
            raise SystemExit("the console has not accepted the controller; see " + LOG)
        print("controller on")
    elif cmd == "off":
        off()
        print("keyboard and mouse on")
    elif cmd == "press":
        press(args)
        print("done")
    elif cmd == "wake":
        wake()
        print("awake, picture on")
    elif cmd == "redock":
        redock()
        print("dock chip restarted")
    elif cmd == "check" and len(args) == 1:
        try:
            print(check(args[0]))
        except ValueError as e:
            raise SystemExit(f"bad address: {e}")
    elif cmd == "shot":
        sys.stdout.buffer.write(shot(*map(int, args)))
    elif cmd == "status":
        st = running()
        print(json.dumps({"controller": "on" if st else "off",
                          "console_connected": bool(st and st["console_ready"]),
                          "usb": state(), "picture": video()}))
    elif cmd == "log":
        for path in (LOG + ".1", LOG):
            if os.path.exists(path):
                with open(path) as f:
                    sys.stdout.writelines(f)
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Unsure as unsure:
        print(unsure, file=sys.stderr)
        sys.exit(3)
