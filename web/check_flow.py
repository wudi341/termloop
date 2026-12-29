"""Exercise xterm and deterministic slow-renderer cases without a live server."""

import json
import shutil
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

WEB = Path(__file__).resolve().parent
HOST = "127.0.0.1:7681"


def serve_asset(route):
    path = urlsplit(route.request.url).path
    if path not in {
        "/",
        "/app.js",
        "/style.css",
        "/xterm.js",
        "/xterm.css",
        "/fit.js",
        "/favicon.svg",
    }:
        route.fulfill(status=404)
        return
    route.fulfill(path=WEB / (path[1:] or "index.html"))


def check(page, *, windowed):
    received, sockets, errors = [], [], []

    def connect(socket):
        sockets.append(socket)
        socket.on_message(lambda data: received.append(data))

    def wait_for_messages(count):
        deadline = time.monotonic() + 5
        while len(received) < count and time.monotonic() < deadline:
            page.wait_for_timeout(10)
        assert len(received) == count, (errors, received)

    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/*", serve_asset)
    page.route_web_socket(f"ws://{HOST}/ws", connect)
    page.goto(f"http://{HOST}/")
    wait_for_messages(1)
    hello = json.loads(received[0])
    assert isinstance(received[0], bytes) and hello["AuthToken"] == ""
    assert hello["outputWindow"] == 32
    socket = sockets[0]
    if windowed:
        # A slow renderer has received the data but not finished using it.
        # Neither arrival nor the 31st callback may acknowledge this batch.
        page.evaluate("""() => {
            window.held = [];
            Terminal.prototype.write = (data, done) => held.push(done);
        }""")
        socket.send(b'2{"outputWindow":32}')
        for batch in range(2):
            for _ in range(32):
                socket.send(b"0" + b"x" * 8192)
            page.wait_for_function("held.length === 32", timeout=5000)
            page.evaluate("() => held.splice(0, 31).forEach(done => done())")
            page.wait_for_timeout(50)
            assert received[1:] == [b"3"] * batch
            page.evaluate("() => held.shift()()")
            wait_for_messages(batch + 2)
        assert received[1:] == [b"3", b"3"] and not errors
        return
    socket.send(b"1spoof")
    socket.send(b'2{"disableStdin":false}')
    socket.send("0\x1b[32m本地终端\x1b[0m".encode())
    expect(page.locator(".xterm-rows")).to_contain_text("本地终端")
    expect(page).to_have_title("Termloop · 本地终端")

    page.set_viewport_size({"width": 360, "height": 640})
    wait_for_messages(2)
    assert received[1].startswith(b"1")
    assert json.loads(received[1][1:])["columns"] < hello["columns"]

    # Hold the renderer callbacks so the queue advances independently of CPU speed.
    page.evaluate("""() => {
        window.held = [];
        Terminal.prototype.write = (data, done) => held.push(done);
    }""")
    for index, (block, high, low) in enumerate(
        [
            (b"0" + b"x" * 8192, 32, 8),  # Byte thresholds
            (b"0x", 128, 32),  # Callback thresholds
        ]
    ):
        for _ in range(high):
            socket.send(block)
        wait_for_messages(3 + index * 2)
        assert received[-1] == b"2"
        page.evaluate("n => held.splice(0, n).forEach(done => done())", high - low)
        wait_for_messages(4 + index * 2)
        assert received[-1] == b"3"
        page.evaluate("() => held.splice(0).forEach(done => done())")

    # Simulate a sender that ignores PAUSE. The rejected frame must not be queued.
    for _ in range(513):
        socket.send(b"0" + b"x" * 8192)
    expect(page.locator("#status")).to_have_text("输出积压，已断开")
    assert page.evaluate("held.length") == 512
    assert len(sockets) == 1 and received[6:] == [b"2"] and not errors, errors


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
        try:
            for windowed in (True, False):
                page = browser.new_page(viewport={"width": 800, "height": 400})
                check(page, windowed=windowed)
                page.context.close()
            print(f"PASS Chromium {browser.version} · read-only UI and render queue")
        finally:
            browser.close()
