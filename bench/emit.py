"""Finite, noninteractive PTY workload for compare.py."""

import os
import time

ROWS = 2_000
ROW_BYTES = 1_024
PERIOD_NS = 1_000_000
FILLER = b"x" * (ROW_BYTES - len(b"000000 00000000000000000000 \n"))


if __name__ == "__main__":
    start = time.monotonic_ns()
    for index in range(ROWS):
        delay = start + index * PERIOD_NS - time.monotonic_ns()
        if delay > 0:
            time.sleep(delay / 1e9)
        row = f"{index:06d} {time.monotonic_ns():020d} ".encode() + FILLER + b"\n"
        while row:
            row = row[os.write(1, row):]
    # Give both servers time to flush the last message before the PTY closes.
    time.sleep(0.1)
