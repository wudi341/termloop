"""Admission, handshake and teardown boundaries on isolated loopback fixtures."""

import json
import socket
import unittest
from contextlib import ExitStack
from pathlib import Path

from websockets.exceptions import InvalidStatus

from support import eventually, expect_closed, initialize, output_until, server
from test_protocol import HELLO, MARKER, request_http


class EdgeTests(unittest.TestCase):
    def test_http_header_limits_and_slow_request_deadline(self):
        with server(MARKER) as app:
            for headers in ({"X-Padding": "a" * 18000},
                            {f"X-Check-{i}": "1" for i in range(50)}):
                with self.subTest(count=len(headers)):
                    self.assertIn(request_http(app, "/", **headers)[0], (400, 431))
            with socket.create_connection(("127.0.0.1", app.port), timeout=8) as slow:
                slow.sendall(f"GET / HTTP/1.1\r\nHost: {app.host}\r\n".encode())
                self.assertEqual(request_http(app, "/token")[0], 200)
                self.assertEqual(slow.recv(1), b"")
            self.assertFalse((app.root / "started").exists())

    def test_uninitialized_peers_hold_slots_without_starting_children(self):
        with server(MARKER) as app, ExitStack() as stack:
            peers = [stack.enter_context(app.connect()) for _ in range(4)]
            with self.assertRaises(InvalidStatus) as refused:
                stack.enter_context(app.connect())
            self.assertEqual(refused.exception.response.status_code, 503)
            self.assertTrue(peers[0].ping().wait(3))
            peers[0].close()
            self.assertEqual(peers[0].close_code, 1000)
            self.assertFalse((app.root / "started").exists())
            with app.connect() as ws:
                initialize(ws, 1, 1)
                self.assertEqual(expect_closed(ws, 1000), b"")

    def test_close_during_startup_releases_capacity(self):
        # Each session may or may not reach exec before the client disappears.
        # Keep all side effects in the fixture's temporary directory.
        code = """
            import os, time
            from pathlib import Path
            Path(str(os.getpid())).touch()
            print(os.getpid())
            time.sleep(20)
        """
        with server(code) as app:
            proc = Path(f"/proc/{app.process.pid}")
            idle = len(list((proc / "fd").iterdir()))
            for _ in range(3):
                with ExitStack() as stack:
                    peers = [stack.enter_context(app.connect()) for _ in range(4)]
                    for peer in peers:
                        peer.send(HELLO)
                        peer.socket.shutdown(socket.SHUT_RDWR)
                eventually(lambda: len(list((proc / "fd").iterdir())) <= idle, timeout=5)
                for marker in app.root.iterdir():
                    eventually(lambda: not Path("/proc", marker.name).exists())
            with app.connect() as ws:
                initialize(ws)
                pid = int(output_until(ws))
                self.assertTrue(Path(f"/proc/{pid}").exists())
            eventually(lambda: not Path(f"/proc/{pid}").exists())

    def test_argv_is_literal_and_not_echoed_as_title(self):
        args = ["two words", "--port", "0", "$HOME", "样例"]
        code = "import json, sys; print(json.dumps(sys.argv[1:], ensure_ascii=False))"
        with server(code, args=args) as app, app.connect() as ws:
            ws.send(HELLO)
            self.assertEqual(ws.recv(timeout=3), b"1Termloop")
            self.assertEqual(ws.recv(timeout=3), b"2{}")
            self.assertEqual(json.loads(expect_closed(ws, 1000)), args)
