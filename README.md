# Termloop

A read-only, loopback-only PTY viewer written in Rust. Run one trusted local program per browser tab and watch its output in xterm.js. Build with `cargo build --locked --release` on Linux and run `target/release/termloop`. [English quick start](docs/BINARY.md) · [Protocol and design](HANDOFF.md) · [Test report](TEST_REPORT.md)

Termloop 实现了 [ttyd 1.7.7](https://github.com/tsl0922/ttyd/releases/tag/1.7.7) 的只读协议子集。它把一个预先指定的本地程序接到伪终端，在浏览器中显示带颜色的输出，并随窗口变化同步行列数。终端由 xterm.js 渲染。前端已嵌入可执行文件，运行时无需 Node、CDN 或原版 ttyd。

![真实 Chromium 会话，页脚和子进程均显示 105 列、18 行](demo/preview.png)

**只在受信任的单用户本机使用。** 服务固定监听 `127.0.0.1`，不提供身份认证。每次打开或刷新页面都会尝试重新运行指定程序。其他本地进程也能触发运行并获取输出。只使用可安全重复执行的非交互程序。不要转发端口、配置对外代理、运行 shell 或传入真实凭据。[安全边界](SECURITY.md)

## 运行

需要 Linux 5.11+、devpts、`pidfd_open` 和 `close_range(CLOSE_RANGE_CLOEXEC)`。内核版本号只是接口要求，容器仍可能限制系统调用。若系统不支持，请更换兼容环境，保留原有安全策略。

### 使用发布包

在 Releases 中选择对应架构的压缩包和 `SHA256SUMS`。以下示例适用于 x86_64。ARM64 使用 `aarch64` 替换文件名里的 `x86_64`。

```sh
archive=termloop-0.1.0-x86_64-unknown-linux-musl.tar.gz
grep -F "  $archive" SHA256SUMS | sha256sum -c - &&
tar -xzf "$archive" &&
cd "${archive%.tar.gz}" &&
./termloop --port 0 -- /usr/bin/printf 'hello from the PTY\n'
```

### 从源码构建

安装 Rust 1.90 或更新版本、Cargo 和系统链接器。在项目根目录运行。首次构建需要访问 crates.io 或已有依赖缓存。Python 只用于演示和相关测试。

```sh
cargo build --locked --release
./target/release/termloop --port 0 -- /usr/bin/python3 -I -S "$PWD/demo/output.py"
```

在**同一台机器**的浏览器打开服务输出的完整数字 IP 地址。调整窗口，比较子进程打印的尺寸和页脚。演示约 30 秒后自行结束。点击“断开”立即结束当前会话，在启动服务的终端按 Ctrl+C 停止服务。二进制包也附带此演示，把上面的程序路径换成 `./termloop` 即可。

## 命令行与限制

```text
termloop [--port PORT] -- /absolute/program [args...]
```

- 省略 `--port` 时使用 7681，指定 0 由内核分配端口。分隔符 `--` 之后必须是可执行文件绝对路径。后续参数按字面传入，不拼接命令行。只有本地启动者可以选择程序及参数。
- 每个有效会话有独立的 PTY 和进程组，最多 4 个会话。输出、错误和终端控制序列合流。窗口范围是 1–512 列、1–256 行。正常构建不包含往 PTY 写入输入的代码。
- 每次最多读取 8 KiB，等待 WebSocket 写出再继续。自带页面协商每批 32 帧，xterm.js 完成处理后再请求下一批。入站消息限 4096 字节，初始化和单次发送各限 5 秒，暂停最多 30 秒。前端滚动历史为 500 行。[流控细节](web/README.md)
- 子进程沿用服务用户权限和当前目录。断开时强制终止原进程组，没有保存文件的宽限期。主动改变进程组或守护化的后代可能存活。不要运行不能中途停止的任务。

## 兼容性与验证

支持二进制 `tty` 子协议、`/token` 空响应令牌、初始化、标题、偏好、输出、调整窗口和暂停恢复。已用上游原版前端验证。分批发送是自带页面选择启用的扩展。没有远程命令、写入开关、文件传输、登录、会话复用或管理接口。

| 平台 | 实测范围 |
|---|---|
| Linux x86_64 | Debian 13、内核 6.18.64，原生 glibc 构建和静态 musl 发行文件 |
| Linux AArch64 | 在 x86_64 Linux 上用 QEMU 用户态仿真运行静态程序。测试子进程是宿主的原生程序 |
| 浏览器 | Linux 无头 Chromium 156、Firefox 153，含窄视口与突发输出 |
| 其他 | macOS、BSD、Windows 尚无后端。WSL、原生 ARM 设备、真实手机和其他浏览器未在本地验证 |

[测试与性能报告](TEST_REPORT.md) · [基准工具](bench/README.md) · [开发与回归](CONTRIBUTING.md) · [发行流程](docs/RELEASING.md) · [交接文档](HANDOFF.md)

## 许可与署名

Termloop 由 [wudi341](https://github.com/wudi341) 及项目贡献者维护，采用 [MIT](LICENSE)。本项目独立于上游，保留 [Shuanglei Tao 的 ttyd 版权与 MIT 许可](https://github.com/tsl0922/ttyd/blob/40e79c706be14029b391f369bee6613c31667abb/LICENSE)。

自带前端使用 [xterm.js](web/LICENSE.xterm) 和 [FitAddon](web/LICENSE.fit)，同时保留 [VS Code](web/LICENSE.vscode) 许可。另附 [Rust 依赖声明](THIRD_PARTY.txt) 和 [musl 声明](licenses/musl-COPYRIGHT)。可在运行中访问同源 `/licenses.txt`。静态包内还包含构建所用 Rust 标准库的版权声明。
