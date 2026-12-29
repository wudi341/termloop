"""Verify that the bundled page can also talk to the unmodified ttyd server."""

import argparse
import hashlib
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from compare import HOST, TTYD_SHA256, check_listener, startup

ROOT = Path(__file__).resolve().parents[1]


def main():
    sys.path.insert(0, str(ROOT / "demo"))
    from check_browser import check_resize

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ttyd", required=True, type=Path)
    binary = parser.parse_args().ttyd.resolve(strict=True)
    if hashlib.sha256(binary.read_bytes()).hexdigest() != TTYD_SHA256:
        raise ValueError("Expected the official ttyd 1.7.7 Linux x86_64 binary")

    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    url = f"http://{HOST}:{port}/"
    web = ROOT / "web"
    args = [
        binary,
        "-i",
        HOST,
        "-p",
        str(port),
        "-O",
        "-m",
        "1",
        "-I",
        web / "index.html",
        "--",
        "/usr/bin/python3",
        "-I",
        "-S",
        ROOT / "demo/output.py",
    ]
    with tempfile.TemporaryDirectory() as cwd, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
        try:
            page = browser.new_page(viewport={"width": 920, "height": 480})
            # ttyd -I serves the actual document. Only the local JS and CSS
            # files and icon need fixtures. The WebSocket is never intercepted.
            for name in ["xterm.js", "fit.js", "app.js", "xterm.css", "style.css", "favicon.svg"]:
                page.route(
                    url + name, lambda route, _request, asset=name: route.fulfill(path=web / asset)
                )
            with subprocess.Popen(
                args,
                cwd=cwd,
                env={},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as proc:
                try:
                    startup(port, proc)
                    check_listener(proc.pid, port)
                    check_resize(page, proc, url, None)
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
