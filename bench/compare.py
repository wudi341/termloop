"""Compare the fixed, read-only ttyd 1.7.7 and termloop workloads on Linux."""

import argparse
import asyncio
import ctypes
import hashlib
import http.client
import json
import math
import os
import platform
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path

import websockets

from emit import FILLER, PERIOD_NS, ROW_BYTES, ROWS, STAMP_BYTES, TOTAL_BYTES, bulk_blocks

HOST = "127.0.0.1"
TTYD_SHA256 = "8a217c968aba172e0dbf3f34447218dc015bc4d5e59bf51db2f2cd12b7be4f55"
EMITTER = Path(__file__).resolve().with_name("emit.py")


def startup(port, process):
    deadline = time.monotonic() + 5
    while process.poll() is None and time.monotonic() < deadline:
        conn = http.client.HTTPConnection(HOST, port, timeout=2)
        try:
            conn.request("GET", "/token")
            response = conn.getresponse()
            body = response.read(1024)
            end = time.monotonic_ns()
            if response.status != 200 or json.loads(body) != {"token": ""}:
                raise RuntimeError("unexpected /token response")
            return end
        except ConnectionRefusedError:
            time.sleep(0.0002)
        finally:
            conn.close()
    raise RuntimeError("server exited or did not become ready")


def check_listener(pid, port):
    # Verify the tested process owns exactly the expected IPv4 loopback listener.
    fds = set()
    for fd in Path(f"/proc/{pid}/fd").iterdir():
        try:
            fds.add(os.readlink(fd))
        except FileNotFoundError:
            pass  # The completed /token socket may close during enumeration.
    listeners = []
    for table in ("tcp", "tcp6"):
        path = Path(f"/proc/{pid}/net/{table}")
        if not path.exists() and table == "tcp6":
            continue
        for row in path.read_text().splitlines()[1:]:
            fields = row.split()
            if fields[3] == "0A" and f"socket:[{fields[9]}]" in fds:
                listeners.append(fields[1])
    if listeners != [f"0100007F:{port:04X}"]:
        raise RuntimeError("expected exactly one listener on 127.0.0.1")


def rss(pid):
    for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
        if line.startswith("Rss:"):
            return int(line.split()[1])
    raise RuntimeError("missing RSS")


def process_clock(pid):
    # A process CPU clock includes its threads and excludes PTY children.
    clock_id = ctypes.c_int()
    error = ctypes.CDLL(None).clock_getcpuclockid(pid, ctypes.byref(clock_id))
    if error:
        raise OSError(error, os.strerror(error))
    return lambda: time.clock_gettime_ns(clock_id.value)


def percent(cpu_ns, elapsed_ns):
    return round(cpu_ns * 100 / elapsed_ns, 4)


async def messages(port):
    async with websockets.connect(
        f"ws://{HOST}:{port}/ws",
        origin=f"http://{HOST}:{port}",
        subprotocols=["tty"],
        compression=None,
        proxy=None,
        open_timeout=3,
        close_timeout=1,
    ) as ws:
        if ws.subprotocol != "tty":
            raise RuntimeError("missing tty subprotocol")
        await ws.send(b'{"AuthToken":"","columns":80,"rows":24}')
        for prefix in (b"1", b"2"):
            frame = await ws.recv()
            if not isinstance(frame, bytes) or not frame.startswith(prefix):
                raise RuntimeError("unexpected initial frame")

        async for frame in ws:
            received = time.monotonic_ns()
            if not isinstance(frame, bytes) or frame[:1] != b"0" or len(frame) < 2:
                raise RuntimeError("unexpected output frame")
            yield received, memoryview(frame)[1:]
        if ws.close_code != 1000:
            raise RuntimeError(f"unexpected close {ws.close_code}")


async def stream(port, pid, cpu):
    delays = []
    buf = bytearray()
    start = time.monotonic_ns()
    before = cpu()
    async for received, payload in messages(port):
        buf.extend(payload)
        while b"\n" in buf:
            line, _, buf = buf.partition(b"\n")
            index, ns, data = line.removesuffix(b"\r").split(b" ", 2)
            if int(index) != len(delays) or data != FILLER:
                raise RuntimeError("missing, reordered, or corrupt row")
            delays.append((received - int(ns)) / 1e3)
            if len(delays) == ROWS // 2:
                active_rss = rss(pid)
            if len(delays) == ROWS:
                elapsed = received - start
                active_cpu = cpu() - before
        if len(buf) > ROW_BYTES + 1:
            raise RuntimeError("oversized row")

    if len(delays) != ROWS or buf or min(delays) < 0:
        raise RuntimeError(f"incomplete stream ({len(delays)} rows) or clock error")
    delays.sort()
    return {
        "active_ms": round(elapsed / 1e6, 3),
        "active_cpu_pct": percent(active_cpu, elapsed),
        "active_rss_kib": active_rss,
        **{f"latency_p{p}_us": delays[math.ceil(ROWS * p / 100) - 1] for p in (50, 95, 99)},
        "verified_rows": len(delays),
    }


async def throughput(port, expected):
    digest = hashlib.sha256()
    stamp = bytearray()
    count = frames = 0
    last_byte = 0
    async for received, payload in messages(port):
        last_byte = received
        if len(stamp) < STAMP_BYTES:
            n = min(STAMP_BYTES - len(stamp), len(payload))
            stamp.extend(payload[:n])
            payload = payload[n:]
        frames += 1
        count += len(payload)
        if count > TOTAL_BYTES:
            raise RuntimeError("oversized bulk stream")
        digest.update(payload)
    if count != TOTAL_BYTES or digest.hexdigest() != expected:
        raise RuntimeError(f"corrupt or incomplete bulk stream ({count} bytes)")
    if len(stamp) != STAMP_BYTES or not stamp.isdigit():
        raise RuntimeError("malformed bulk timestamp")
    elapsed = last_byte - int(stamp)
    if elapsed <= 0:
        raise RuntimeError("clock error")
    return {
        "bulk_mib_s": round(count * 1e9 / elapsed / (1024**2), 4),
        "bulk_ms": round(elapsed / 1e6, 3),
        "bulk_frames": frames,
        "verified_bytes": count,
    }


async def trial(name, binary, expected=None):
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    if name == "ttyd":
        args = [binary, "-i", HOST, "-O", "-p", str(port), "-m", "1", "--"]
    else:
        args = [binary, "--port", str(port), "--"]
    args += ["/usr/bin/python3", "-I", "-S", EMITTER]
    if expected is not None:
        args.append("bulk")
    start = time.monotonic_ns()
    proc = subprocess.Popen(
        args,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        ready = startup(port, proc)
        check_listener(proc.pid, port)
        if expected is not None:
            return await asyncio.wait_for(throughput(port, expected), timeout=60)
        cpu = process_clock(proc.pid)
        idle_start = time.monotonic_ns()
        before = cpu()
        await asyncio.sleep(1)
        idle_pct = percent(cpu() - before, time.monotonic_ns() - idle_start)
        idle_rss = rss(proc.pid)
        result = await asyncio.wait_for(stream(port, proc.pid, cpu), timeout=10)
        return {
            "startup_ms": round((ready - start) / 1e6, 3),
            "idle_cpu_pct": idle_pct,
            "idle_rss_kib": idle_rss,
            **result,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ttyd", required=True, type=Path)
    parser.add_argument("--termloop", type=Path, default=Path("target/release/termloop"))
    parser.add_argument("--rounds", default=6, type=int, choices=range(1, 51))
    parser.add_argument("--baseline-only", action="store_true")
    args = parser.parse_args()
    bins = {"ttyd": args.ttyd.resolve(strict=True)}
    if not args.baseline_only:
        bins["termloop"] = args.termloop.resolve(strict=True)
    hashes = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in bins.items()}
    if hashes["ttyd"] != TTYD_SHA256:
        raise RuntimeError("expected the official ttyd 1.7.7 Linux x86_64 binary")
    digest = hashlib.sha256()
    for block in bulk_blocks():
        digest.update(block)
    expected = digest.hexdigest()
    runs = []
    for n in range(args.rounds):
        for name in reversed(bins) if n % 2 else bins:
            print(f"round {n + 1}/{args.rounds} {name}", file=sys.stderr)
            paced = await trial(name, bins[name])
            bulk = await trial(name, bins[name], expected)
            runs.append({"round": n + 1, "name": name, **paced, **bulk})
    metrics = runs[0].keys() - {"name", "round"}
    medians = {
        name: {
            k: round(statistics.median(r[k] for r in runs if r["name"] == name), 5)
            for k in sorted(metrics)
        }
        for name in bins
    }
    print(
        json.dumps(
            {
                "linux": platform.release(),
                "arch": platform.machine(),
                "cpus_allowed": len(os.sched_getaffinity(0)),
                "python": platform.python_version(),
                "websockets": websockets.__version__,
                "sha256": hashes,
                "workload": {
                    "period_ns": PERIOD_NS,
                    "rows": ROWS,
                    "row_bytes": ROW_BYTES,
                    "bulk_bytes": TOTAL_BYTES,
                    "bulk_sha256": expected,
                },
                "runs": runs,
                "medians": medians,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
