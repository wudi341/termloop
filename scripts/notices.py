"""Collect bundled Rust dependency notices from the locked Linux build."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ("x86_64-unknown-linux-gnu", "x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl")
crates = {}
for target in TARGETS:
    metadata = json.loads(
        subprocess.check_output(
            [
                "cargo",
                "metadata",
                "--locked",
                "--offline",
                "--format-version",
                "1",
                "--filter-platform",
                target,
            ],
            cwd=ROOT,
        )
    )
    for crate in metadata["packages"]:
        if crate["source"] is not None:
            crates[crate["id"]] = crate

notices = {}
for crate in sorted(crates.values(), key=lambda p: p["id"]):
    path = Path(crate["manifest_path"]).parent
    label = f"{crate['name']} {crate['version']}"
    terms = sorted([*path.glob("LICENSE*"), *path.glob("NOTICE*")])
    if not terms:
        raise RuntimeError(f"review {label} license manually")
    for file in terms:
        content = "\n".join(line.rstrip() for line in file.read_text().strip().splitlines())
        notices.setdefault(content, []).append(f"{label} / {file.name}")

lines = [f"Rust dependency notices ({', '.join(TARGETS)}, including build and test crates)"]
for notice, deps in notices.items():
    lines.extend(["", "=" * 72, *deps, "", notice])
(ROOT / "THIRD_PARTY.txt").write_text("\n".join(lines) + "\n")
