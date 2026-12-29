"""Run the actual embedded page, Chromium, WebSocket and PTY together."""

import argparse
import os
import re
import select
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent


def check_resize(page, server, url, screenshot):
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


@contextmanager
def local_page(browser, binary, *args):
    with (
        tempfile.TemporaryDirectory() as cwd,
        subprocess.Popen(
            [binary, "--port", "0", "--", "/usr/bin/python3", "-I", "-S", *args],
            env={},
            cwd=cwd,
            stdout=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
        ) as server,
    ):
        try:
            assert select.select([server.stdout], [], [], 5)[0]
            url = server.stdout.readline().strip()
            assert re.fullmatch(r"http://127\.0\.0\.1:\d+/", url)
            page = browser.new_page(viewport={"width": 920, "height": 480})
            try:
                yield page, server, url
            finally:
                page.context.close()
        finally:
            server.terminate()
            server.wait(timeout=5)


def check_burst(browser, binary):
    # Exercise the real renderer and transport. The exact PAUSE count depends
    # on scheduling, so only the deterministic mock checks thresholds.
    workload = r"""
import signal, sys
signal.alarm(90)
buf = (b"Z"*126 + b"\n")*64
for _ in range(1024):
    sys.stdout.buffer.write(buf)
print("END-OF-STREAM")
"""
    with local_page(browser, binary, "-c", workload) as (page, _, url):
        sent = []
        page.on("websocket", lambda ws: ws.on("framesent", lambda frame: sent.append(frame)))
        page.goto(url)
        page.wait_for_function(
            """() => ["closed", "error"].includes(
            document.querySelector("#status").dataset.state)""",
            timeout=90000,
        )
        expect(page.locator("#status")).to_have_text("会话结束")
        expect(page.locator(".xterm-rows")).to_contain_text("END-OF-STREAM", timeout=15000)
        assert sent[0].startswith(b"{") and not any(x.startswith(b"0") for x in sent)
        assert sent.count(b"3") >= 32
        print(f"PASS burst tail, completed batches {sent.count(b'3')}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot")
    parser.add_argument("--browser", choices=["chromium", "firefox"], default="chromium")
    args = parser.parse_args()
    binary = Path(os.getenv("TERMLOOP_BIN", HERE.parent / "target/debug/termloop")).resolve()
    with sync_playwright() as playwright:
        if args.browser == "chromium":
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
        else:
            browser = playwright.firefox.launch()
        try:
            print(args.browser, browser.version)
            with local_page(browser, binary, HERE / "output.py") as (page, server, url):
                check_resize(page, server, url, args.screenshot)
            check_burst(browser, binary)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
