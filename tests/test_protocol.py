"""Wire compatibility and policy, through the actual loopback listener."""

import http.client
import json
import socket
import sys
import unittest
from pathlib import Path

from websockets.exceptions import ConnectionClosed, InvalidStatus

from support import expect_closed, initialize, output_until, read_settings, server

# The presence of this file would mean that a request started a child.
MARKER = "from pathlib import Path; Path('started').touch()"
HELLO = b'{"columns":80,"rows":24}'


def request_http(app, path, method="GET", **headers):
    connection = http.client.HTTPConnection("127.0.0.1", app.port, timeout=3)
    try:
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


class BoundaryTests(unittest.TestCase):
    def test_listening_socket_is_ipv4_loopback_only(self):
        with server(MARKER) as app:
            proc = Path(f"/proc/{app.process.pid}")
            owned = {fd.readlink().name for fd in (proc / "fd").iterdir()}
            listeners = []
            for table in ("tcp", "tcp6"):
                path = proc / "net" / table
                if table == "tcp6" and not path.exists():  # IPv6 may be compiled out.
                    continue
                for line in path.read_text().splitlines()[1:]:
                    row = line.split()
                    if row[3] == "0A" and f"socket:[{row[9]}]" in owned:
                        listeners.append((table, row[1]))
            ip = int.from_bytes(socket.inet_aton("127.0.0.1"), sys.byteorder)
            self.assertEqual(listeners, [("tcp", f"{ip:08X}:{app.port:04X}")])

    def test_only_fixed_assets_and_local_authority(self):
        with server(MARKER) as app:
            status, headers, body = request_http(app, "/")
            self.assertEqual(status, 200)
            self.assertIn(b"/xterm.js", body)
            self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertIn(f"img-src {app.origin}/favicon.svg;", headers["Content-Security-Policy"])
            self.assertIn(b'href="/favicon.svg"', body)
            status, mime, image = request_http(app, "/favicon.svg")
            self.assertEqual((status, mime["Content-Type"]), (200, "image/svg+xml"))
            self.assertTrue(image.startswith(b"<svg"))
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            for asset in ("xterm.js", "xterm.css", "app.js", "fit.js", "style.css", "licenses.txt"):
                status, _, body = request_http(app, "/" + asset)
                self.assertEqual(status, 200)
                self.assertTrue(body)
            status, _, body = request_http(app, "/token")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {"token": ""})
            for path, method, headers in (
                ("/", "GET", {"Host": "localhost:" + str(app.port)}),
                ("/", "GET", {"Host": "127.0.0.1:0"}),
                ("/", "GET", {"Sec-Fetch-Site": "cross-site"}),
                ("/?arg=extra", "GET", {}),
                ("/token", "POST", {}),
                ("/Cargo.toml", "GET", {}),
                ("/%2e%2e/Cargo.toml", "GET", {}),
                ("/ws", "GET", {}),
            ):
                with self.subTest(path=path, method=method, headers=headers):
                    status, _, _ = request_http(app, path, method, **headers)
                    self.assertIn(status, (400, 403, 404, 405, 426))
            self.assertFalse((app.root / "started").exists())

    def test_strict_websocket_origin_protocol_and_path(self):
        with server(MARKER) as app:
            for options in (
                {"origin": None},
                {"origin": "null"},
                {"origin": "http://127.0.0.1:0"},
                {"origin": f"https://{app.host}"},
                {"origin": f"http://localhost:{app.port}"},
                {"additional_headers": {"Origin": app.origin}},
                {"additional_headers": {"Host": app.host}},
                {"additional_headers": {"Sec-Fetch-Site": "same-site"}},
                {"additional_headers": {"Sec-WebSocket-Protocol": "tty"}},
                {"subprotocols": None},
                {"subprotocols": ["wrong"]},
                {"subprotocols": ["tty", "tty"]},
                {"subprotocols": ["other", "tty", "other"]},
                {"path": "/ws?arg=extra"},
                {"path": "/ws/subpath"},
            ):
                with self.subTest(options=options):
                    with self.assertRaises(InvalidStatus) as rejected:
                        with app.connect(**options):
                            self.fail("unauthorized upgrade succeeded")
                    self.assertIn(rejected.exception.response.status_code, (400, 403, 404, 426))
            self.assertFalse((app.root / "started").exists())

    def test_init_required_once_and_strictly_validated(self):
        with server(MARKER) as app:
            for message in (
                b"",
                b"2",
                b"1" + HELLO,
                b"{",
                HELLO.decode(),
                b'{"columns":0,"rows":24}',
                b'{"columns":513,"rows":24}',
                b'{"columns":80,"rows":257}',
                b'{"columns":80,"rows":-1}',
                b'{"columns":"80","rows":24}',
                b'{"columns":80,"columns":81,"rows":24}',
                b'{"columns":80,"rows":24,"args":["extra"]}',
                b'{"columns":80,"rows":24,"outputWindow":31}',
                b'{"columns":80,"rows":24,"outputWindow":"32"}',
            ):
                with self.subTest(message=message), app.connect() as ws:
                    ws.send(message)
                    self.assertEqual(expect_closed(ws, 1008), b"")
            self.assertFalse((app.root / "started").exists())

    def test_incomplete_handshake_expires(self):
        with server(MARKER) as app, app.connect() as ws:
            self.assertEqual(expect_closed(ws, 1008, timeout=8), b"")
            self.assertFalse((app.root / "started").exists())

    def test_frame_and_reassembled_message_limit(self):
        # Valid JSON with trailing whitespace, so the size limit must reject it.
        large = HELLO.ljust(4097)
        with server(MARKER) as app:
            for payload in (large, [large[:2048], large[2048:]]):
                with self.subTest(fragmented=isinstance(payload, list)), app.connect() as ws:
                    ws.send(payload)
                    # A transport error can close TCP without a WS Close frame.
                    with self.assertRaises(ConnectionClosed):
                        ws.recv(timeout=3)
            self.assertFalse((app.root / "started").exists())
            with app.connect() as ws:
                ws.send(large[:4096])
                read_settings(ws)
                self.assertEqual(expect_closed(ws, 1000), b"")
            self.assertTrue((app.root / "started").exists())


class ProtocolTests(unittest.TestCase):
    def test_spawn_failure_is_scoped_to_session(self):
        with server(None) as app:
            with app.connect() as ws:
                ws.send(HELLO)
                self.assertEqual(expect_closed(ws, 1011), b"")
            self.assertEqual(request_http(app, "/token")[0], 200)

    def test_fragmented_init_and_arbitrary_binary_output(self):
        code = r"""
            import os
            assert all(os.isatty(fd) for fd in (0, 1, 2))
            assert "TERMLOOP_PARENT_ONLY" not in os.environ
            assert os.environ["TERM"] == "xterm-256color"
            os.write(1, b"\x00\xff\x1b[32m\xe6\xb5\x8b\x1b[0m")
            os.write(2, b" stderr\n")
        """
        with server(code) as app, app.connect(subprotocols=["unused", "tty"]) as ws:
            ws.send([HELLO[:3], HELLO[3:]])
            read_settings(ws)
            self.assertEqual(
                expect_closed(ws, 1000), b"\x00\xff\x1b[32m\xe6\xb5\x8b\x1b[0m stderr\r\n"
            )

    def test_resize_and_server_enforced_read_only(self):
        # SIGWINCH is a barrier. The server must handle the preceding rejected
        # stdin frame before this fixture tests for readable bytes on the slave.
        code = """
            import os, select, signal
            signal.alarm(10)
            signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGWINCH})
            print(*os.get_terminal_size(0))
            signal.sigwait({signal.SIGWINCH})
            print(*os.get_terminal_size(0), bool(select.select([0], [], [], 0)[0]))
        """
        with server(code) as app, app.connect() as ws:
            initialize(ws, 100, 30)
            self.assertEqual(output_until(ws), b"100 30\r\n")
            ws.send(b"0read-only-check\r")
            ws.send(b'1{"columns":512,"rows":256}')
            self.assertEqual(expect_closed(ws, 1000), b"512 256 False\r\n")

    def test_bad_control_terminates_only_its_session(self):
        with server("import time; time.sleep(10)") as app, app.connect() as control:
            initialize(control)
            for frame in (HELLO, b"?", b"2x", b'1{"columns":0,"rows":24}', b"1{"):
                with self.subTest(frame=frame), app.connect() as ws:
                    initialize(ws)
                    ws.send(frame)
                    self.assertEqual(expect_closed(ws, 1008), b"")
                    self.assertTrue(control.ping().wait(2))
