"""Run the exact ttyd 1.7.7 browser bundle against a real local Rust session."""

import argparse
import gzip
import hashlib
import os
import re
import select
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
# tsl0922/ttyd 40e79c706be14029b391f369bee6613c31667abb, src/html.h
HEADER_SHA256 = "6f3716ebd951e101df883bb14922f067c023f11561aa088ef487814183727cf3"


def load_html(header):
    data = header.read_bytes()
    if hashlib.sha256(data).hexdigest() != HEADER_SHA256:
        raise ValueError("Expected the unmodified src/html.h from ttyd 1.7.7")
    return gzip.decompress(bytes.fromhex(b"".join(re.findall(rb"0x(..)", data)).decode()))


def check(page, url, start_rust):
    ws = "ws://" + url.removeprefix("http://") + "ws"
    frames, sockets, errors, blocked = [], [], [], []

    def route_request(route):
        address = route.request.url
        if address == url + "token":
            start_rust()
            route.continue_()
        elif address in {url, url + "favicon.ico"}:
            route.continue_()
        else:
            blocked.append(address)
            route.abort()

    def observe(socket):
        sockets.append(socket.url)
        socket.on("framesent", lambda frame: frames.append(frame))

    page.route("**/*", route_request)
    page.on("websocket", observe)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    with page.expect_response(url + "token") as token:
        page.goto(url)
    assert token.value.ok and token.value.json() == {"token": ""}
    previous = None
    for width, height in [(920, 480), (640, 390)]:
        page.set_viewport_size({"width": width, "height": height})
        # Match the size reported by os.get_terminal_size(), rendered by the
        # original xterm, against xterm's own rows and columns.
        size = page.wait_for_function(
            """previous => {
            const term = window.term;
            if (!term) return false;
            const size = term.cols + " cols × " + term.rows + " rows";
            if (size === previous) return false;
            const buffer = term.buffer.active;
            const lines = Array.from({length: buffer.length},
                (_, i) => buffer.getLine(i).translateToString(true)).join("\\n");
            return lines.includes("Termloop") && lines.includes("PTY  " + size) && size;
        }""",
            arg=previous,
            timeout=6000,
        ).json_value()
        print(f"PASS ttyd 1.7.7 UI {width}×{height} → PTY {size}")
        previous = size
    assert sockets == [ws] and not errors and not blocked, (sockets, errors, blocked)
    assert frames[0].startswith(b"{") and any(frame.startswith(b"1") for frame in frames)
    assert all(frame[:1] in {b"1", b"2", b"3"} for frame in frames[1:])
    print("PASS live /token and /ws, no stdin frames")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("header", type=Path, help="ttyd 1.7.7 src/html.h")
    html = load_html(parser.parse_args().header)
    binary = Path(os.getenv("TERMLOOP_BIN", HERE.parent / "target/debug/termloop")).resolve()

    # Serve just the upstream document on a real loopback origin. Before the
    # first /token request, hand the now-free port to the unmodified binary.
    # There is no proxy and no change to production CSP or browser settings.
    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header(
                "Content-Security-Policy",
                (
                    "default-src 'none'; script-src 'unsafe-inline'; "
                    "style-src 'unsafe-inline'; img-src data:; "
                    f"connect-src {url}token ws://127.0.0.1:{port}/ws"
                ),
            )
            self.end_headers()
            self.wfile.write(html)

    with (
        tempfile.TemporaryDirectory() as cwd,
        sync_playwright() as playwright,
        ThreadingHTTPServer(("127.0.0.1", 0), Page) as fixture,
    ):
        port = fixture.server_port
        url = f"http://127.0.0.1:{port}/"
        browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
        print("Chromium", browser.version)
        server = None
        thread = threading.Thread(target=fixture.serve_forever, args=(0.05,), daemon=True)
        thread.start()

        def start_rust():
            nonlocal server
            assert server is None
            fixture.shutdown()
            fixture.server_close()
            server = subprocess.Popen(
                [
                    binary,
                    "--port",
                    str(port),
                    "--",
                    "/usr/bin/python3",
                    "-I",
                    "-S",
                    HERE / "output.py",
                ],
                env={},
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                text=True,
            )
            assert select.select([server.stdout], [], [], 5)[0]
            assert server.stdout.readline().strip() == url

        try:
            page = browser.new_page(viewport={"width": 920, "height": 480}, service_workers="block")
            page.set_default_timeout(8000)
            check(page, url, start_rust)
        finally:
            fixture.shutdown()
            thread.join()
            if server is not None:
                server.terminate()
                server.wait(timeout=5)
                server.stdout.close()
            browser.close()


if __name__ == "__main__":
    main()
