"""Run the actual embedded page, Chromium, WebSocket and PTY together."""
import argparse
import os
import re
import select
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent


def check(page, server, url, screenshot):
    errors, frames, sockets = [], [], []

    def observe(socket):
        sockets.append(socket.url)
        socket.on("framesent", lambda payload: frames.append(payload))

    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("websocket", observe)
    page.goto(url)
    expect(page.locator("#status")).to_have_text("已连接")
    rows = page.locator(".xterm-rows")
    expect(rows).to_contain_text("终端尺寸演示")
    before = page.locator("#size").text_content()
    for width, height in [(920, 480), (390, 700)]:
        if width != 920:
            page.set_viewport_size({"width": width, "height": height})
            expect(page.locator("#size")).not_to_have_text(before)
        size = page.locator("#size").text_content()
        cols, lines = map(int, size.split(" × "))
        # Match os.get_terminal_size() printed by the real child, not just the UI.
        expect(rows).to_contain_text(f"PTY  {cols} cols × {lines} rows")
        print(f"PASS {width}×{height}: PTY {size}")
        if screenshot and width == 920:
            page.screenshot(path=screenshot)

    assert sockets == ["ws://" + url.removeprefix("http://") + "ws"], sockets
    assert frames[0].startswith(b"{") and any(x.startswith(b"1") for x in frames)
    assert not any(x.startswith(b"0") for x in frames)
    assert not errors, errors
    child = re.search(r"PID (\d+)", rows.text_content())[1]
    assert Path("/proc", child).exists()
    page.locator("#disconnect").click()
    expect(page.locator("#status")).to_have_text("已断开")
    deadline = time.monotonic() + 3
    while Path("/proc", child).exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not Path("/proc", child).exists(), "PTY child still exists"
    assert server.poll() is None
    print("PASS disconnect and reap")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot")
    args = parser.parse_args()
    binary = Path(os.getenv("TERMLOOP_BIN", HERE.parent / "target/debug/termloop")).resolve()
    with tempfile.TemporaryDirectory() as cwd, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
        print("Chromium", browser.version)
        with subprocess.Popen(
            [binary, "--port", "0", "--", "/usr/bin/python3", "-I", "-S", HERE / "output.py"],
            env={}, cwd=cwd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True
        ) as server:
            try:
                assert select.select([server.stdout], [], [], 5)[0]
                url = server.stdout.readline().strip()
                assert re.fullmatch(r"http://127\.0\.0\.1:\d+/", url)
                page = browser.new_page(viewport={"width": 920, "height": 480})
                check(page, server, url, args.screenshot)
            finally:
                server.terminate()
                server.wait(timeout=5)
                browser.close()


if __name__ == "__main__":
    main()
