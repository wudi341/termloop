"""Linux lifecycle checks with fixed, short-lived PTY fixtures."""

import signal
import socket
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from websockets.exceptions import InvalidStatus

from support import eventually, expect_closed, initialize, output_until, server

# Both processes inherit the PTY and ignore polite shutdown. A time limit
# bounds their lifetime even when testing a broken implementation.
TREE = """
import os, signal, time
signal.signal(signal.SIGHUP, signal.SIG_IGN)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = os.fork()
if child:
    print(os.getpid(), child)
    if exit_leader:
        os._exit(0)
time.sleep(15)
"""

IDENTIFY = """
import os, time
assert os.getpid() == os.tcgetpgrp(0) == os.getsid(0)
assert os.ttyname(0) == os.ttyname(1) == os.ttyname(2)
print(os.getpid(), os.ttyname(0), *os.get_terminal_size(1))
time.sleep(15)
"""


def wait_reaped(*pids):
    # kill(pid, 0) alone doesn't distinguish zombies. Require /proc removal.
    eventually(lambda: all(not Path(f"/proc/{pid}").exists() for pid in pids))


class ResourceTests(unittest.TestCase):
    def test_exit_status_and_tail_delivery(self):
        # Several PTY reads must complete, even when the process exits first.
        for action, code in (
            ("os._exit(0)", 1000),
            ("os._exit(23)", 1011),
            ("os.kill(os.getpid(), signal.SIGTERM)", 1011),
        ):
            script = "import os, signal, sys\nsys.stdout.buffer.write(b'x' * 49152 + b'end')\n"
            with self.subTest(action=action), server(script + action) as app:
                with app.connect() as ws:
                    initialize(ws)
                    self.assertEqual(expect_closed(ws, code), b"x" * 49152 + b"end")

    def test_disconnect_reaps_group(self):
        for abrupt in (False, True):
            with self.subTest(abrupt=abrupt), server("exit_leader = False\n" + TREE) as app:
                with app.connect() as ws:
                    initialize(ws)
                    parent, child = map(int, output_until(ws).split())
                    if abrupt:
                        ws.send(b"2")
                        self.assertTrue(ws.ping().wait(2))
                        ws.socket.shutdown(socket.SHUT_RDWR)  # no WebSocket Close
                wait_reaped(parent, child)

    def test_server_shutdown_reaps_groups(self):
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with (
                self.subTest(sig=sig),
                server("exit_leader = False\n" + TREE) as app,
                ExitStack() as stack,
            ):
                pids = []
                for index in range(4):
                    ws = stack.enter_context(app.connect())
                    initialize(ws)
                    pids.extend(map(int, output_until(ws).split()))
                    if index % 2:
                        ws.send(b"2")
                        self.assertTrue(ws.ping().wait(3))
                app.process.send_signal(sig)
                self.assertEqual(app.process.wait(timeout=5), 0)
                wait_reaped(*pids)

    def test_exit_with_inherited_slave(self):
        # The descendant keeps the slave open. Waiting only for PTY EOF hangs.
        with server("exit_leader = True\n" + TREE) as app, app.connect() as ws:
            initialize(ws)
            parent, child = map(int, expect_closed(ws, 1000).split())
            wait_reaped(parent, child)

    def test_concurrent_ptys_and_capacity_reuse(self):
        with server(IDENTIFY) as app, ExitStack() as stack:
            sessions = []
            for i in range(4):
                ws = stack.enter_context(app.connect())
                initialize(ws, columns=80 + i, rows=24 + i)
                pid, tty, columns, rows = output_until(ws).split()
                self.assertEqual((int(columns), int(rows)), (80 + i, 24 + i))
                sessions.append((ws, int(pid), tty))
            self.assertEqual(len({s[1] for s in sessions}), 4)
            self.assertEqual(len({s[2] for s in sessions}), 4)
            with self.assertRaises(InvalidStatus) as rejected:
                stack.enter_context(app.connect())
            self.assertEqual(rejected.exception.response.status_code, 503)
            first, pid, _ = sessions.pop()
            first.close()
            wait_reaped(pid)
            with app.connect() as replacement:
                initialize(replacement)
                tty = output_until(replacement).split()[1]
                self.assertNotIn(tty, {s[2] for s in sessions})
                for ws, _, _ in sessions:
                    self.assertTrue(ws.ping().wait(2))
        wait_reaped(*(s[1] for s in sessions))

    def test_repeated_sessions_release_descriptors(self):
        with server("import os; print(os.getpid())") as app:
            fds = Path(f"/proc/{app.process.pid}/fd")
            initial = len(list(fds.iterdir()))
            for _ in range(12):
                with app.connect() as ws:
                    initialize(ws)
                    pid = int(expect_closed(ws, 1000))
                wait_reaped(pid)
            eventually(lambda: len(list(fds.iterdir())) <= initial)

    def test_close_on_exec_for_inherited_file(self):
        with tempfile.TemporaryFile() as sentinel:
            fd = sentinel.fileno()
            code = f"""
                import os
                try:
                    os.fstat({fd})
                except OSError:
                    print('closed')
            """
            with server(code, pass_fds=(fd,)) as app, app.connect() as ws:
                self.assertTrue(Path(f"/proc/{app.process.pid}/fd/{fd}").exists())
                initialize(ws)
                self.assertEqual(expect_closed(ws, 1000), b"closed\r\n")

    def test_child_with_all_stdio_closed_cannot_keep_slot(self):
        code = """
            import os, time
            print(os.getpid())
            os.closerange(0, 3)
            time.sleep(15)
        """
        with server(code) as app, app.connect() as ws:
            initialize(ws)
            pid = int(expect_closed(ws, 1011))
            wait_reaped(pid)

    def test_live_session_reaps_adopted_children_without_consuming_leader(self):
        # A long-running leader can outlive many short-lived grandchildren.
        # The intermediate child exits before the file gate opens, so the
        # service owns the adopted children, even if SIGCHLDs coalesce.
        code = """
            import os, signal, time
            from pathlib import Path
            signal.alarm(15)
            if os.get_terminal_size().columns == 81:
                print(os.getpid())
                time.sleep(10)
                os._exit(0)
            middle = os.fork()
            if not middle:
                pids = []
                for i in range(4):
                    pid = os.fork()
                    if not pid:
                        signal.alarm(12)
                        while not Path("go").exists():
                            time.sleep(0.01)
                        if i == 0:
                            os.kill(os.getpid(), signal.SIGRTMIN)
                        os._exit(i)
                    pids.append(pid)
                print(os.getppid(), *pids)
                os._exit(0)
            os.waitpid(middle, 0)
            Path("adopted").touch()
            while not Path("finish").exists():
                time.sleep(0.01)
            os._exit(17)
        """
        with server(code) as app, app.connect() as ws, app.connect() as peer:
            initialize(peer, columns=81)
            other = int(output_until(peer))
            initialize(ws)
            leader, *orphans = map(int, output_until(ws).split())
            self.assertEqual(len(orphans), 4)
            eventually((app.root / "adopted").exists)
            ws.send(b"2")
            self.assertTrue(ws.ping().wait(3))
            (app.root / "go").touch()
            wait_reaped(*orphans)
            ws.send(b"3")
            self.assertTrue(Path(f"/proc/{leader}").exists())
            (app.root / "finish").touch()
            self.assertEqual(expect_closed(ws, 1011), b"")
            wait_reaped(leader)
            self.assertTrue(Path(f"/proc/{other}").exists())
            self.assertTrue(peer.ping().wait(2))
