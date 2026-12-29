"""Two finite, noninteractive PTY workloads for compare.py."""

import os
import sys
import time

ROWS = 2_000
ROW_BYTES = 1_024
PERIOD_NS = 1_000_000
FILLER = b"x" * (ROW_BYTES - len(b"000000 00000000000000000000 \n"))
BLOCK_BYTES = 8192
BLOCKS = 4096
TOTAL_BYTES = BLOCK_BYTES * BLOCKS
STAMP_BYTES = 20


def write_all(data):
    while data:
        data = data[os.write(1, data) :]


def bulk_blocks():
    # No tabs or LF: the terminal line discipline will not expand this load.
    filler = b"z" * (BLOCK_BYTES - 8)
    for index in range(BLOCKS):
        yield f"{index:08d}".encode() + filler


def paced():
    start = time.monotonic_ns()
    for index in range(ROWS):
        delay = start + index * PERIOD_NS - time.monotonic_ns()
        if delay > 0:
            time.sleep(delay / 1e9)
        write_all(f"{index:06d} {time.monotonic_ns():020d} ".encode() + FILLER + b"\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["bulk"]:
        write_all(f"{time.monotonic_ns():020d}".encode())
        for block in bulk_blocks():
            write_all(block)
    else:
        paced()
    # Let both servers flush the last message. Outside both timing windows.
    time.sleep(0.1)
