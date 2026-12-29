"""Bounded stream behavior, including a client that stops consuming entirely."""

import signal
import socket
import time
import unittest
from pathlib import Path

from websockets.exceptions import ConnectionClosedOK

from support import eventually, expect_closed, initialize, output_until, server


# The file gate prevents any payload racing ahead of a pause or test setup.
WRITER = """
import os, signal, sys, time
from pathlib import Path
signal.alarm(15)
print(os.getpid())
while not Path("go").exists():
    time.sleep(0.01)
Path("writing").touch()
chunk = b"0123456789abcdef" * 512
for _ in range(blocks):
    sys.stdout.buffer.write(chunk)
Path("finished").touch()
"""


class FlowTests(unittest.TestCase):
    def test_pause_stops_producer_then_resume_is_lossless(self):
        with server("blocks = 64\n" + WRITER) as app, app.connect() as ws:
            initialize(ws)
            output_until(ws)
            ws.send(b"2")
            self.assertTrue(ws.ping().wait(2))  # Pause reached the server.
            (app.root / "go").touch()
            eventually((app.root / "writing").exists)
            with self.assertRaises(TimeoutError):
                ws.recv(timeout=0.25)
            self.assertFalse((app.root / "finished").exists())
            ws.send(b"3")
            self.assertEqual(expect_closed(ws, 1000), b"0123456789abcdef" * (512 * 64))
            self.assertTrue((app.root / "finished").exists())

    def test_nonreading_client_cannot_queue_unbounded_output(self):
        # Offer 64 MiB to a small receiver without reading any payload. The PTY
        # writer must block, then be reaped by the server's send deadline.
        program = """
import os
if os.get_terminal_size().columns == 90:
    print("unblocked")
    raise SystemExit(0)
blocks = 8192
"""
        with server(program + WRITER) as app, app.connect(max_queue=1) as ws:
            ws.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32768)
            initialize(ws)
            pid = int(output_until(ws))
            (app.root / "go").touch()
            eventually((app.root / "writing").exists)
            # A blocked sink must not prevent a different PTY from running.
            with app.connect() as peer:
                initialize(peer, columns=90)
                self.assertEqual(expect_closed(peer, 1000), b"unblocked\r\n")
            self.assertTrue(Path(f"/proc/{pid}").exists())
            eventually(lambda: not Path(f"/proc/{pid}").exists(), timeout=8)
            self.assertFalse((app.root / "finished").exists())
            self.assertIsNone(app.process.poll())

    def test_pause_timeout_and_live_peer_heartbeat(self):
        # websockets replies to protocol Ping even with its own ping timer off.
        code = "import os, time; print(os.getpid()); time.sleep(45)"
        with server(code) as app, app.connect() as paused, app.connect() as other:
            initialize(paused)
            pid = int(output_until(paused))
            initialize(other)
            output_until(other)
            paused.send(b"2")
            self.assertEqual(expect_closed(paused, 1008, timeout=35), b"")
            self.assertFalse(Path(f"/proc/{pid}").exists())
            self.assertTrue(other.ping().wait(2))

    def test_heartbeat_after_delayed_first_ping(self):
        # Suspend only our fixture. Two missed timer ticks must result in a
        # single Ping followed by a full reply window, not immediate expiry.
        with server("import time; print('ready'); time.sleep(60)") as app, app.connect() as ws:
            initialize(ws)
            output_until(ws)
            app.process.send_signal(signal.SIGSTOP)
            try:
                time.sleep(31)
            finally:
                app.process.send_signal(signal.SIGCONT)
            time.sleep(0.5)
            self.assertTrue(ws.ping().wait(3))

    def test_windowed_browser_never_receives_more_than_one_batch(self):
        # A browser can buffer data outside JS. Without ACKs the service
        # must stop reading the PTY exactly at the negotiated frame count.
        code = "import sys; sys.stdout.buffer.write(b'W' * 1048576)"
        with server(code) as app, app.connect() as ws:
            initialize(ws, window=32)
            payload = bytearray()
            frames = 0
            with self.assertRaises(ConnectionClosedOK) as closed:
                while True:
                    frame = ws.recv(timeout=4)
                    self.assertEqual(frame[:1], b"0")
                    self.assertTrue(2 <= len(frame) <= 8193)
                    payload.extend(frame[1:])
                    frames += 1
                    if frames % 32 == 0:
                        if frames == 32:
                            self.assertTrue(ws.ping().wait(3))
                            with self.assertRaises(TimeoutError):
                                ws.recv(timeout=0.3)
                        ws.send(b"3")
            self.assertEqual(closed.exception.rcvd.code, 1000)
            self.assertEqual(payload, b'W' * 1048576)

    def test_pause_barrier_with_a_full_client_queue(self):
        from soak import pause_and_drain

        code = """
            import sys, time
            from pathlib import Path
            sys.stdout.buffer.write(b'X' * 65536)
            Path("offered").touch()
            time.sleep(12)
        """
        with server(code) as app, app.connect(max_queue=1) as ws:
            initialize(ws)
            eventually((app.root / "offered").exists)
            # The Pong is behind queued PTY data. Drain until the server
            # acknowledges the pause before attempting a simulated TCP loss.
            pause_and_drain(ws)
            self.assertTrue(ws.ping().wait(3))
