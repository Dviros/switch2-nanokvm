#!/usr/bin/env python3
"""MCP server (stdio) for a Switch 2 behind a NanoKVM Go/Go+. Runs on the KVM.

Start it over SSH from the machine the agent runs on:
  ssh nanokvm python3 -u /root/switch2/mcp_server.py

It adds the Switch 2 tools to the ones of the KVM's built-in MCP service. That service
needs an API key; it is read from the KVM's own root-only file and never leaves the KVM.
Without the service the Switch 2 tools still work.
"""
import base64
import http.client
import json
import os
import ssl
import subprocess
import sys

import switch2

CLI = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "switch2.py")]

INSTRUCTIONS = """\
You see and control a real Nintendo Switch 2. Work in small steps: screenshot, press, look again.
- press returns the screen after the buttons. Wait about 1000 ms for menus, longer for games.
- A press that fails with "nothing was pressed" is safe to repeat. After "unknown result" look
  at the screen first: the buttons may have been pressed.
- No picture means the console sleeps: call wake.
- A wakes things up in the wrong place: on the HOME menu it starts the selected game.
  To leave the lock screen press L three times.
- "This microSD card can't be read" covers the HOME menu on consoles with an ordinary
  card. HOME clears it. To close a game: HOME, look, X, look, A.
- The console sleeps by itself when nothing happens for a while.
- keyboard and mouse tools reach the console only after controller off, and its menus
  ignore them. They are useful for text fields.
- If it seems frozen: press HOME. If nothing changes, call check_freeze. Only when that
  says "frozen", ask the user to hold the POWER button. You cannot press it yourself: no
  power off, no restart, no start from off.
"""

STEPS = (
    "Buttons: A B X Y L R ZL ZR PLUS MINUS HOME CAPTURE L3 R3 UP DOWN LEFT RIGHT SL SR. "
    "L+R presses together, HOME:1200 holds for 1200 ms, DOWN*3 repeats, wait:500 pauses. "
    "Sticks: LS:x,y and RS:x,y from -100 to 100, up is positive, LS:0,100:600 holds. "
    "R:300>R+A:150>R:6000 goes on without letting go of R. Shortcuts: menu (quick settings), "
    "sleep, hbmenu (kaiHEN homebrew menu; needs kaiHEN running), civ7 (Civilization VII up to "
    "its Load Game entry, 60 s), kaihen (civ7, then opens Load Game to start kaiHEN from the "
    "prepared save; never while kaiHEN is running). The last three start from the HOME menu "
    "with the game selected and no game open.")


def tool(name, text, props=None, required=()):
    return {"name": name, "description": text,
            "inputSchema": {"type": "object", "properties": props or {},
                            "required": list(required)}}


INTEGER = {"type": "integer", "minimum": 0}
TOOLS = [
    tool("screenshot", "The console's screen as JPEG, 1920x1080, or a crop of it.",
         {"x": INTEGER, "y": INTEGER, "w": INTEGER, "h": INTEGER}),
    tool("press", "Press controller buttons in order, then return the screen. " + STEPS,
         {"steps": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                    "description": 'for example ["DOWN*2", "wait:300", "A", "wait:1000"]'}},
         ["steps"]),
    tool("wake", "Wake the console from sleep and bring the picture back. Takes 10 to 60 s."),
    tool("controller", "on: the KVM is a Pro Controller. off: it is a keyboard and mouse. "
         "status: what is connected.",
         {"action": {"type": "string", "enum": ["on", "off", "status"]}}, ["action"]),
    tool("redock", "As if the console was taken out of the dock and put back. Only while it is "
         "awake; use wake for a sleeping console."),
    tool("check_freeze", "Use when the console seems frozen. Presses HOME, which leaves the "
         "current game or app, compares the screen and pings the console. Says what to do next.",
         {"address": {"type": "string", "description": "the console's IP address"}},
         ["address"]),
    tool("usb_log", "The newest controller reports between console and KVM, as hex.",
         {"lines": {"type": "integer", "minimum": 1, "maximum": 2000}}),
]
OURS = {t["name"] for t in TOOLS}


class BuiltIn:
    """Client for the KVM's own MCP service on localhost."""

    def __init__(self):
        with open("/etc/kvm/ai.json") as f:
            self.key = json.load(f)["mcpApiKey"]
        # The device certificate is self-signed for "localhost", which is where we connect.
        self.tls = ssl.create_default_context(cafile="/etc/kvm/server.crt")
        self.session = None
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                "clientInfo": {"name": "switch2", "version": "1.0"}})
        self.rpc("notifications/initialized", notify=True)
        self.tools = [t for t in self.rpc("tools/list")["tools"] if t["name"] not in OURS]
        self.names = {t["name"] for t in self.tools}

    def rpc(self, method, params=None, notify=False):
        message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            message["id"] = 1
        head = {"Authorization": "Bearer " + self.key, "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream"}
        if self.session:
            head["Mcp-Session-Id"] = self.session
        c = http.client.HTTPSConnection("localhost", 443, timeout=60, context=self.tls)
        try:
            c.request("POST", "/api/mcp", json.dumps(message).encode(), head)
            r = c.getresponse()
            text = r.read().decode()
            self.session = r.getheader("Mcp-Session-Id") or self.session
        finally:
            c.close()
        if r.status >= 400:
            raise RuntimeError(f"built-in MCP: HTTP {r.status} {text[:200]}")
        if notify:
            return None
        for line in text.splitlines():
            line = line.removeprefix("data:").strip()
            if line.startswith("{"):
                reply = json.loads(line)
                if reply.get("id") == 1:
                    if "error" in reply:
                        raise RuntimeError(reply["error"].get("message", "built-in MCP error"))
                    return reply["result"]
        raise RuntimeError("built-in MCP: no answer")


def connect_built_in():
    try:
        return BuiltIn()
    except (OSError, KeyError, ValueError, RuntimeError) as e:
        print(f"built-in MCP not available: {e}", file=sys.stderr)
        return None


def cli(*args):
    """Run switch2.py as its own process: it holds the lock that keeps agents apart."""
    try:
        p = subprocess.run([*CLI, *args], capture_output=True, text=True, timeout=600,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise switch2.Unsure("unknown result, no answer for 10 minutes. Look at the screen "
                             "before you press again") from None
    if p.returncode == 3:
        raise switch2.Unsure(p.stderr.strip()[-400:])
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip()[-400:] or "failed")
    return p.stdout.strip()


def picture(**crop):
    try:
        jpeg = switch2.shot(**crop)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None
    return {"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(jpeg).decode()}


def text(s):
    return {"type": "text", "text": s}


def call(name, args, built_in):
    if name == "screenshot":
        crop = {k: int(args[k]) for k in ("x", "y", "w", "h") if k in args}
        return {"content": [picture(**crop)]}
    if name == "press":
        steps = args["steps"]
        if not isinstance(steps, list) or not steps or not all(isinstance(s, str) for s in steps):
            raise ValueError("steps must be a list of strings")
        result = {}
        try:
            out = [text(cli("press", *steps))]
        except switch2.Unsure as e:
            out, result = [text(str(e))], {"isError": True}
        try:
            out.append(picture())                  # also shows what an unsure press did
        except (OSError, RuntimeError) as e:       # the buttons were pressed all the same
            out.append(text(str(e)))
        return {"content": out, **result}
    if name == "wake":
        return {"content": [text(cli("wake")), picture()]}
    if name == "controller":
        if args["action"] not in ("on", "off", "status"):
            raise ValueError("action must be on, off or status")
        return {"content": [text(cli(args["action"]))]}
    if name == "redock":
        return {"content": [text(cli("redock"))]}
    if name == "check_freeze":
        return {"content": [text(cli("check", str(args["address"])))]}
    if name == "usb_log":
        lines = cli("log").splitlines()
        return {"content": [text("\n".join(lines[-int(args.get("lines", 200)):]))]}
    if built_in and name in built_in.names:
        return built_in.rpc("tools/call", {"name": name, "arguments": args})
    raise ValueError("unknown tool " + str(name))


def handle(m, built_in):
    """One JSON-RPC message -> reply, or None for a notification."""
    method, params = m.get("method"), m.get("params") or {}
    if "id" not in m:
        return None
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                  "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS,
                  "serverInfo": {"name": "switch2-nanokvm", "version": "1.0.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS + (built_in.tools if built_in else [])}
    elif method == "tools/call":
        try:
            result = call(params.get("name"), params.get("arguments") or {}, built_in)
        except (Exception, switch2.Unsure) as e:   # told to the agent; the server stays up
            result = {"content": [text(f"{type(e).__name__}: {e}")], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": m["id"],
                "error": {"code": -32601, "message": "unknown method"}}
    return {"jsonrpc": "2.0", "id": m["id"], "result": result}


def main():
    built_in = connect_built_in()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None,
                     "error": {"code": -32700, "message": "not JSON"}}
        else:
            reply = handle(message, built_in)
        if reply:
            print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
