"""Local-only fixture helpers. Run from project root with unittest discover -s tests."""

import json
import os
import re
import select
import subprocess
import sys
import tempfile
import textwrap
import time
from contextlib import contextmanager
from pathlib import Path

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

PROJECT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("TERMLOOP_BIN", PROJECT / "target/debug/termloop")).resolve()


# Pass the target itself as argv[1] under emulation. Fixture environment
# sanitization must never cause a launcher to select a different binary.
RUNNER = os.environ.get("TERMLOOP_RUNNER")


class Server:
    def __init__(self, process, root):
        self.process = process
        self.root = root
        if not select.select([process.stdout], [], [], 5)[0]:
            raise TimeoutError("server startup")
        line = process.stdout.readline().strip()
        match = re.fullmatch(r"http://127\.0\.0\.1:(\d+)/", line)
        if not match:
            raise AssertionError(f"unexpected startup URL {line!r}")
        self.port = int(match[1])
        self.host = f"127.0.0.1:{self.port}"
        self.origin = f"http://{self.host}"

    def connect(self, path="/ws", **kwargs):
        settings = dict(
            subprotocols=["tty"],
            origin=self.origin,
            compression=None,
            open_timeout=3,
            close_timeout=1,
            ping_interval=None,
        )
        settings.update(kwargs)
        return connect(f"ws://{self.host}{path}", proxy=None, **settings)


@contextmanager
def server(code, *, pass_fds=(), args=()):
    with tempfile.TemporaryDirectory(prefix="termloop-test-") as folder:
        argv = [BINARY, "--port", "0", "--"]
        if RUNNER:
            argv.insert(0, Path(RUNNER).resolve(strict=True))
        if code is None:
            argv.append(Path(folder) / "missing-executable")
        else:
            argv.extend([sys.executable, "-I", "-u", "-c", textwrap.dedent(code), *args])
        with subprocess.Popen(
            argv,
            cwd=folder,
            env={"TERMLOOP_PARENT_ONLY": "sentinel"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            text=True,
            pass_fds=pass_fds,
        ) as process:
            try:
                yield Server(process, Path(folder))
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise


def initialize(ws, columns=80, rows=24, *, window=0):
    settings = {"outputWindow": window} if window else {}
    ws.send(json.dumps(dict(AuthToken="", columns=columns, rows=rows, **settings)).encode())
    read_settings(ws, settings)


def read_settings(ws, settings=None):
    title = ws.recv(timeout=3)
    prefs = ws.recv(timeout=3)
    if ws.subprotocol != "tty" or not isinstance(title, bytes) or not title.startswith(b"1"):
        raise AssertionError(f"missing tty subprotocol or title: {title!r}")
    if (
        not isinstance(prefs, bytes)
        or not prefs.startswith(b"2")
        or json.loads(prefs[1:]) != (settings or {})
    ):
        raise AssertionError(f"invalid preferences {prefs!r}")


def _read_output(ws, data, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("output deadline expired")
    frame = ws.recv(timeout=remaining)
    if not isinstance(frame, bytes) or frame[:1] != b"0" or not 2 <= len(frame) <= 8193:
        raise AssertionError(f"invalid PTY output frame of length {len(frame)}")
    data.extend(frame[1:])
    if len(data) > 1024 * 1024:
        raise AssertionError("unexpected output beyond fixture limit")


def output_until(ws, marker=b"\n", timeout=3):
    data = bytearray()
    deadline = time.monotonic() + timeout
    while marker not in data:
        _read_output(ws, data, deadline)
    return bytes(data)


def expect_closed(ws, code, timeout=3):
    data = bytearray()
    deadline = time.monotonic() + timeout
    try:
        while True:
            _read_output(ws, data, deadline)
    except ConnectionClosed as exc:
        if exc.rcvd is None or exc.rcvd.code != code:
            raise AssertionError(f"expected close code {code}, got {exc}") from exc
    return bytes(data)


def eventually(check, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.02)
    raise AssertionError(f"condition did not hold within {timeout}s")
