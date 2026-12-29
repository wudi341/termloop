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
    if path not in {"/", "/app.js", "/style.css", "/xterm.js", "/xterm.css", "/fit.js", "/favicon.svg"}:
        route.fulfill(status=404)
        return
    route.fulfill(path=WEB / (path[1:] or "index.html"))


def check(page):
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
    socket = sockets[0]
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
    for index, (block, high, low) in enumerate([
        (b"0" + b"x" * 8192, 32, 8),  # Byte thresholds
        (b"0x", 128, 32),              # Callback thresholds
    ]):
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
            check(browser.new_page(viewport={"width": 800, "height": 400}))
            print(f"PASS Chromium {browser.version} · read-only UI and render queue")
        finally:
            browser.close()
