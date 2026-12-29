# Contributing · 开发与回归

Termloop's supported scope is one fixed program per local connection. Preserve
loopback binding, server-enforced read-only operation, origin checks, and bounded
queues. Tests should use temporary directories and synthetic, finite programs.
Please do not add a default shell, remote command selection, user accounts or
a public bind switch. See [the security policy](SECURITY.md).

## 本机检查

在 Linux 5.11+ 上准备 Rust、Cargo、Clippy、rustfmt 和系统链接器。先验证 Rust 层，再运行真实回环测试。后者需要 Python 3.11+、可用的 `/proc` 和 devpts。不要以 Python `-O` 模式运行测试。

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --locked --release
(cd web && sha256sum -c SHA256SUMS)

python3 -m venv .venv
.venv/bin/python -m pip install -r tests/requirements.txt
export TERMLOOP_BIN="$PWD/target/release/termloop"
.venv/bin/python -m unittest discover -s tests -v
```

`TERMLOOP_BIN` 默认为 `target/debug/termloop`。如需仿真其他架构，另传 `TERMLOOP_RUNNER` 指向对应 QEMU 用户态可执行文件。它只为测试服务加一个启动程序前缀，不改变被测版本的选择。

为保障输入隔离，普通测试和 CI 默认跳过唯一的写入测试。要验证时，请单独执行下方命令。用例只接受一行固定文本，经进程内的内存双工流和真实 PTY 到达固定的 Python 程序，不监听 TCP，也没有外部可写入口。

```sh
cargo test --locked -- --ignored --exact session::tests::isolated_input
```

## 浏览器与长连接

Playwright 使用隔离的无头浏览器。系统有 `chromium` 时，脚本会优先使用它。Firefox 使用 Playwright 管理的版本。Node 仅用于可选的语法检查。

```sh
.venv/bin/python -m pip install playwright==1.62.0 ruff==0.14.10
.venv/bin/ruff check bench scripts tests demo web
.venv/bin/ruff format --check bench scripts tests demo web
.venv/bin/python -m playwright install chromium firefox
node --check web/app.js
.venv/bin/python web/check_flow.py
.venv/bin/python demo/check_browser.py
.venv/bin/python demo/check_browser.py --browser firefox
.venv/bin/python tests/soak.py --seconds 900 > target/soak.json
```

稳定性测试每隔约 30 秒向标准错误打印服务进程的 RSS 与 FD 快照。只有完整通过后才把报告输出到标准输出。长连接与吞吐基准应分开执行，避免干扰计时。双向互操作与官方参考文件的校验方法见 [bench/README.md](bench/README.md)。

## 修改时的约束

- 每个修复至少配一个能在原代码上重现问题的用例。不要让测试读取当前用户的环境、密钥、浏览器配置或其他项目文件。
- 修改 WebSocket 协议时，同步更新 [HANDOFF.md](HANDOFF.md)、旧客户端互操作测试和前端流控测试。避免在 PTY 读出数据后、返回数据前引入可能被 `select!` 取消的等待。
- 更新依赖时核实许可证和已知安全通告。提交 Cargo.lock。按 [前端说明](web/README.md) 校验静态资源，运行 `cargo fetch --locked` 和 `python3 scripts/notices.py`，人工复核声明差异。不要提交用户输出、临时程序或本机路径。
- 发行前按 [发布流程](docs/RELEASING.md) 从干净提交打包。
