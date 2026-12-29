"""Build deterministic Linux archives from a clean commit. Never publishes."""

import argparse
import gzip
import hashlib
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "Cargo.toml").read_text())["package"]["version"]
PREFIX = f"termloop-{VERSION}"
TARGETS = {"x86_64": 62, "aarch64": 183}  # ELF e_machine


def output(*cmd):
    return subprocess.check_output(cmd, cwd=ROOT)


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def binary_archive(out, arch, commit, epoch):
    target = f"{arch}-unknown-linux-musl"
    subprocess.run(
        ["./scripts/build-linux.sh", target],
        check=True,
        cwd=ROOT,
        env=dict(os.environ, CARGO_TARGET_DIR=str(ROOT / "target")),
    )
    binary = ROOT / "target" / target / "release" / "termloop"
    data = binary.read_bytes()
    if data[:6] != b"\x7fELF\x02\x01" or int.from_bytes(data[18:20], "little") != TARGETS[arch]:
        raise RuntimeError(f"not a 64-bit little-endian {arch} executable")
    segments = output("readelf", "-W", "-l", str(binary))
    if b"INTERP" in segments or b"NEEDED" in output("readelf", "-d", str(binary)):
        raise RuntimeError("expected a self-contained Linux executable")
    if any(raw in data for raw in (str(ROOT).encode(), b"/home/", b"/workspace/", b"/tmp/")):
        raise RuntimeError("local build path embedded in executable")

    docs = (
        Path(output("rustc", "+1.101.0", "--print", "sysroot").decode().strip()) / "share/doc/rust"
    )
    files = {
        "termloop": data,
        "README.md": (ROOT / "docs/BINARY.md").read_bytes(),
        "SOURCE.txt": f"Termloop {VERSION}\nGit {commit}\nTarget {target}\nRust 1.101.0\n".encode(),
        "licenses/rust/COPYRIGHT-library.html": (docs / "COPYRIGHT-library.html").read_bytes(),
    }
    for name in [
        "LICENSE",
        "THIRD_PARTY.txt",
        "CHANGELOG.md",
        "Cargo.lock",
        "licenses/musl-COPYRIGHT",
        "demo/output.py",
    ]:
        files[name] = (ROOT / name).read_bytes()
    for path in (ROOT / "web").glob("LICENSE.*"):
        files[f"licenses/{path.name}"] = path.read_bytes()
    for path in (docs / "licenses").glob("*.txt"):
        files[f"licenses/rust/licenses/{path.name}"] = path.read_bytes()

    base = f"{PREFIX}-{target}"
    with (out / f"{base}.tar.gz").open("xb") as file:
        with (
            gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0) as gz,
            tarfile.open(fileobj=gz, mode="w") as archive,
        ):
            for name, content in sorted(files.items()):
                entry = tarfile.TarInfo(f"{base}/{name}")
                entry.size = len(content)
                entry.mtime = epoch
                entry.mode = 0o755 if name == "termloop" else 0o644
                archive.addfile(entry, io.BytesIO(content))
    print(target, "binary sha256", digest(binary))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / f"dist/v{VERSION}")
    dest = parser.parse_args().output.resolve()
    if dest.exists():
        raise SystemExit(f"output path already exists: {dest}")
    if output("git", "status", "--porcelain"):
        raise SystemExit("commit or move pending changes before packaging")
    commit = output("git", "rev-parse", "HEAD").decode().strip()
    epoch = int(output("git", "show", "-s", "--format=%ct", commit))
    with tempfile.TemporaryDirectory() as folder:
        stage = Path(folder)
        source = output(
            "git", "-c", "tar.umask=0022", "archive", "--format=tar", f"--prefix={PREFIX}/", commit
        )
        with (stage / f"{PREFIX}-source.tar.gz").open("xb") as f:
            with gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as gz:
                gz.write(source)
        for arch in TARGETS:
            binary_archive(stage, arch, commit, epoch)
        if (
            output("git", "status", "--porcelain")
            or output("git", "rev-parse", "HEAD").decode().strip() != commit
        ):
            raise SystemExit("working tree or HEAD changed during packaging")
        sums = [f"{digest(f)}  {f.name}\n" for f in sorted(stage.glob("*.tar.gz"))]
        (stage / "SHA256SUMS").write_text("".join(sums))
        shutil.copytree(stage, dest)
    print(f"Local archives only: {dest}")


if __name__ == "__main__":
    main()
