"""MCP messages with a pretend KVM; no hardware needed."""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "kvm"))
import mcp_server as m


class FakeBuiltIn:
    tools = [{"name": "type_text", "description": "", "inputSchema": {"type": "object"}}]
    names = {"type_text"}

    def rpc(self, method, params):
        return {"content": [m.text(params["name"])]}


class CommandLine(unittest.TestCase):
    """The real switch2.py process, which ends before it touches any hardware."""

    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "run.py")
            with open(script, "w") as f:
                f.write("import runpy, sys\n"
                        "sys.path.insert(0, %r)\n"
                        "import socket, switch2\n"
                        "source = open(switch2.__file__).read()\n"
                        "source = source.replace('if not on():', 'if False:')\n"
                        "source = source.replace(switch2.LOCK, %r).replace(switch2.SOCK, %r)\n"
                        "exec(compile(source, 'switch2.py', 'exec'), {'__name__': '__main__'})\n"
                        % (os.path.dirname(m.__file__), os.path.join(d, "lock"), os.path.join(d, "s")))
            with mock.patch.object(m, "CLI", [sys.executable, script]):
                with self.assertRaisesRegex(RuntimeError, "nothing was pressed"):
                    m.cli("press", "UP+DOWN")
                with self.assertRaisesRegex(RuntimeError, "not running"):
                    m.cli("press", "A")
                srv = socket.socket(socket.AF_UNIX)
                self.addCleanup(srv.close)
                srv.bind(os.path.join(d, "s"))
                srv.listen(1)
                threading.Thread(target=lambda: srv.accept()[0].close(), daemon=True).start()
                with self.assertRaisesRegex(m.switch2.Unsure, "unknown result"):
                    m.cli("press", "A")


class Server(unittest.TestCase):
    def setUp(self):
        self.cli = []
        for target in (mock.patch.object(m, "cli", lambda *a: self.cli.append(a) or "done"),
                       mock.patch.object(m.switch2, "shot", lambda **crop: b"jpeg")):
            target.start()
            self.addCleanup(target.stop)

    def ask(self, method, built_in=None, **params):
        return m.handle({"jsonrpc": "2.0", "id": 7, "method": method, "params": params}, built_in)

    def tool(self, name, built_in=None, **args):
        return self.ask("tools/call", built_in, name=name, arguments=args)["result"]

    def test_initialize(self):
        r = self.ask("initialize", protocolVersion="2025-03-26")["result"]
        self.assertEqual(r["protocolVersion"], "2025-03-26")
        self.assertIn("wake", r["instructions"])

    def test_notification_has_no_reply(self):
        self.assertIsNone(m.handle({"method": "notifications/initialized"}, None))

    def test_tool_list(self):
        ours = [t["name"] for t in self.ask("tools/list")["result"]["tools"]]
        both = [t["name"] for t in self.ask("tools/list", FakeBuiltIn())["result"]["tools"]]
        self.assertEqual(both, ours + ["type_text"])
        json.dumps(m.TOOLS)

    def test_every_listed_tool_can_be_called(self):
        args = {"press": {"steps": ["A"]}, "controller": {"action": "status"},
                "check_freeze": {"address": "192.0.2.1"}}
        for name in m.OURS:
            self.assertNotIn("isError", self.tool(name, **args.get(name, {})), name)

    def test_press(self):
        r = self.tool("press", steps=["DOWN*2", "A"])
        self.assertEqual(self.cli, [("press", "DOWN*2", "A")])
        self.assertEqual([c["type"] for c in r["content"]], ["text", "image"])

    def test_press_without_a_picture_still_succeeds(self):
        def no_picture(**crop):
            raise SystemExit("no picture; the console may be asleep, try: wake")
        with mock.patch.object(m.switch2, "shot", no_picture):
            r = self.tool("press", steps=["sleep"])
        self.assertNotIn("isError", r)
        self.assertIn("wake", r["content"][1]["text"])

    def test_unsure_press_shows_the_screen(self):
        def unsure(*args):
            raise m.switch2.Unsure("unknown result")
        with mock.patch.object(m, "cli", unsure):
            press, wake = self.tool("press", steps=["A"]), self.tool("wake")
        self.assertTrue(press["isError"])
        self.assertEqual([c["type"] for c in press["content"]], ["text", "image"])
        self.assertTrue(wake["isError"])           # and the server is still alive

    def test_bad_arguments(self):
        for name, args in (("press", {}), ("press", {"steps": []}), ("press", {"steps": "A"}),
                           ("press", {"steps": [1]}), ("controller", {"action": "explode"}),
                           ("nope", {})):
            self.assertTrue(self.tool(name, **args)["isError"], (name, args))
        self.assertEqual(self.cli, [])

    def test_built_in_tools_are_passed_on(self):
        r = self.tool("type_text", FakeBuiltIn(), text="hi")
        self.assertEqual(r["content"][0]["text"], "type_text")

    def test_unknown_method(self):
        self.assertEqual(self.ask("nope")["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
