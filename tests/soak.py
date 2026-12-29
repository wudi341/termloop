"""Opt-in Linux stability test. Run from the project root with a release binary."""

import argparse
import hashlib
import json
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from websockets.exceptions import InvalidStatus

from support import BINARY, eventually, initialize, server

# Every session runs this same finite fixture. No input, credentials or shell.
PROGRAM = """
import os, signal, time
signal.alarm({lifetime})
print(os.getpid())
for i in range({rows}):
    print(f"{{i:08d}} " + "x"*1013)
    time.sleep(0.02)
"""


def lines(ws, window=0):
    frames = 0
    buf = bytearray()
    while True:
        frame = ws.recv(timeout=5)
        if not isinstance(frame, bytes) or frame[:1] != b"0" or len(frame) > 8193:
            raise AssertionError("bad output frame")
        buf.extend(frame[1:])
        frames += 1
        if window and frames % window == 0:
            ws.send(b"3")
        while b"\n" in buf:
            line, _, buf = buf.partition(b"\n")
            yield line.removesuffix(b"\r")
        if len(buf) > 1024:
            raise AssertionError("unterminated row")


def reap(*pids):
    eventually(lambda: all(not Path(f"/proc/{pid}").exists() for pid in pids), timeout=5)


def steady(app, stop, ready, index):
    with app.connect() as ws:
        window = 32 if index else 0
        initialize(ws, columns=90 + index, window=window)
        stream = lines(ws, window)
        pid = int(next(stream))
        ready.set()
        pauses = count = 0
        while not stop.is_set():
            row = next(stream)
            if row != f"{count:08d} ".encode() + b"x" * 1013:
                raise AssertionError(f"order or content mismatch at row {count}")
            count += 1
            if count % 400 == 100 * index:
                ws.send(b"2")
                stop.wait(0.3)
                ws.send(b"3")
                pauses += 1
            if count % 250 == 0:
                size = {"columns": 100 + count // 250 % 5, "rows": 32}
                ws.send(b"1" + json.dumps(size).encode())
    reap(pid)
    if count == 0:
        raise AssertionError("no output on a steady connection")
    return {"rows": count, "pauses": pauses, "output_window": window}


def pause_and_drain(ws):
    # The synchronous client suspends its entire receiver (including Pong)
    # when its frame queue is full. Read in-flight data until the barrier.
    ws.send(b"2")
    pong = ws.ping()
    deadline = time.monotonic() + 5
    while True:
        if time.monotonic() >= deadline:
            raise AssertionError("pause barrier timed out")
        try:
            frame = ws.recv(timeout=0.05)
        except TimeoutError:
            # One socket read can enqueue both PTY data and the Pong. Wait
            # for the application queue to empty as well as the Pong.
            if pong.is_set():
                return
            continue
        if not isinstance(frame, bytes) or not frame.startswith(b"0"):
            raise AssertionError("unexpected frame during pause")


def cycle(app):
    with app.connect() as normal, app.connect() as abrupt:
        initialize(normal)
        initialize(abrupt)
        pids = [int(next(lines(ws))) for ws in (normal, abrupt)]
        for ws in (normal, abrupt):
            pause_and_drain(ws)
        try:
            with app.connect():
                raise AssertionError("fifth session accepted")
        except InvalidStatus as err:
            if err.response.status_code != 503:
                raise
        abrupt.socket.shutdown(socket.SHUT_RDWR)
    reap(*pids)


def observe(pid):
    proc = Path(f"/proc/{pid}")
    rss = next(
        line for line in (proc / "smaps_rollup").read_text().splitlines() if line.startswith("Rss:")
    )
    return {"fds": len(list((proc / "fd").iterdir())), "rss_kib": int(rss.split()[1])}


def exercise(seconds):
    stop = threading.Event()
    samples = []
    completed = 0
    with server(PROGRAM.format(lifetime=seconds + 60, rows=(seconds + 60) * 50)) as app:
        pid = app.process.pid
        idle = observe(pid)
        with ThreadPoolExecutor(max_workers=2) as pool:
            events = [threading.Event(), threading.Event()]
            readers = [pool.submit(steady, app, stop, event, i) for i, event in enumerate(events)]
            try:
                if not all(event.wait(10) for event in events):
                    raise AssertionError("steady sessions not ready")
                start = time.monotonic()
                deadline = start + seconds
                sample_at = start
                while time.monotonic() < deadline:
                    for reader in readers:
                        if reader.done():
                            reader.result()
                            raise AssertionError("steady session ended early")
                    cycle(app)
                    completed += 1
                    now = time.monotonic()
                    if now >= sample_at:
                        sample = {"seconds": round(now - start, 3), **observe(pid)}
                        samples.append(sample)
                        print("sample", sample, "cycles", completed, file=sys.stderr, flush=True)
                        sample_at = now + 30
                    stop.wait(min(2, max(0, deadline - now)))
                elapsed = time.monotonic() - start
            finally:
                stop.set()
            results = [reader.result() for reader in readers]
        eventually(lambda: observe(pid)["fds"] <= idle["fds"], timeout=5)
        final = observe(pid)
        if app.process.poll() is not None:
            raise AssertionError("service exited")
        # Report snapshots instead of assuming a fixed allocator footprint.
        return {
            "binary_sha256": hashlib.sha256(BINARY.read_bytes()).hexdigest(),
            "seconds": round(elapsed, 3),
            "periodic_readers": results,
            "normal_closes": completed,
            "abrupt_disconnects": completed,
            "rejected_fifth_sessions": completed,
            "initial": idle,
            "final": final,
            "samples": samples,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=900)
    args = parser.parse_args()
    if not 5 <= args.seconds <= 86400:
        parser.error("duration outside 5–86400 seconds")
    print(json.dumps(exercise(args.seconds), indent=2))
