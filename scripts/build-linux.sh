#!/usr/bin/env bash
# Build one static Linux artifact with Rust's bundled linker and musl.
set -euo pipefail
cd "$(dirname "$0")/.."
target=${1:-x86_64-unknown-linux-musl}
case "$target" in
    x86_64-unknown-linux-musl|aarch64-unknown-linux-musl) ;;
    *) echo "unsupported release target: $target" >&2; exit 2 ;;
esac

export RUSTUP_TOOLCHAIN=1.101.0
export CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld
# A path may contain spaces. Cargo splits encoded flags on ASCII US.
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$PWD=/termloop"
CARGO_ENCODED_RUSTFLAGS+=$'\x1f'"--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo"
CARGO_ENCODED_RUSTFLAGS+=$'\x1f'"--remap-path-prefix=${RUSTUP_HOME:-$HOME/.rustup}=/rustup"
cargo build --locked --release --target "$target"
