"""Finite, output-only PTY demo. No shell, network, file or stdin access."""

import os
import time


def main():
    assert all(os.isatty(fd) for fd in range(3))
    print(f"\033[1;36mTermloop\033[0m  /  终端尺寸演示  /  PID {os.getpid()}")
    print("调整窗口大小，观察子进程读到的列数和行数。\n")
    previous = None
    for tick in range(60):
        size = os.get_terminal_size(1)
        if size != previous:
            print(f"\033[2K\r\033[32mPTY\033[0m  {size.columns} cols × {size.lines} rows")
            previous = size
        width = min(32, max(4, size.columns - 15))
        filled = width * (tick + 1) // 60
        bar = "━" * filled + "·" * (width - filled)
        print(f"\033[2K\r\033[36m{bar}\033[0m  {tick + 1:2d} / 60", end="", flush=True)
        time.sleep(0.5)
    print("\n\033[32m完成\033[0m")


if __name__ == "__main__":
    main()
