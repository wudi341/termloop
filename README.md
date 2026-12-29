# Termloop

用 Rust 实现 [ttyd 1.7.7](https://github.com/tsl0922/ttyd/releases/tag/1.7.7) 的本地只读子集。每条通过校验的 WebSocket 连接启动一个预先指定的本地程序，浏览器用 xterm.js 显示 PTY 输出。窗口改变时，子进程会读到新的行列数。断开连接后服务回收该进程组，页面保留已有输出。

**仅限受信任的单用户机器。** 服务固定监听 IPv4 的 `127.0.0.1`。同机进程可以自行构造请求来启动预设程序并读取输出。只选择可重复运行、无敏感输出、不需要输入的程序。请勿使用 shell、真实凭据、端口转发、对外代理或公网部署。

## 构建与最小演示

需要 Linux 5.11+，系统支持 devpts、`pidfd_open`、`close_range(CLOSE_RANGE_CLOEXEC)`，以及 Rust 1.90+、Cargo 和系统链接器。已验证的组合是 Debian 13、Linux x86_64、Rust 1.90.0。项目提交了 Cargo.lock 和前端分发文件。首次构建需要 crates.io 访问或已有缓存，运行时没有 CDN、Node 或原版 ttyd 依赖。

在项目根目录运行。演示额外使用 `/usr/bin/python3` 和标准库。

```sh
cargo build --locked --release
./target/release/termloop --port 0 -- /usr/bin/python3 -I -S "$PWD/demo/output.py"
```

在**同一台机器**的浏览器打开标准输出的完整地址。保持数字 IP 和端口不变。调整窗口，在终端内查看子进程打印的尺寸与页脚是否一致。点击“断开”会结束当前子进程。演示约 30 秒后自行退出，刷新页面会新开一个进程。在启动服务的终端按 Ctrl+C 停止服务。

![Chromium 中的实际演示](demo/preview.png)

只看一行输出也可用 `./target/release/termloop -- /usr/bin/printf 'hello\n'`。省略 `--port` 时端口为 7681，传 0 让内核分配。分隔符 `--` 后必须给出可执行文件绝对路径，后续参数逐个原样传入。不会查找默认 shell。HTTP 请求和帧都不能指定程序、目录、环境或额外参数。

## 连接与资源边界

| 环节 | 运行规则 |
|---|---|
| HTTP | 单次 GET，只提供内嵌资源、`/token` 和 `/ws`。最多同时处理 32 个 HTTP 连接，每条限时 5 秒，48 个标头，16 KiB 连接读缓冲上限。禁止查询参数和请求体。 |
| WebSocket | 校验唯一 Host、精确同源 Origin 和 `tty` 子协议。最多 4 个会话，计入等待初始化的连接。第 5 个返回 503。初始化限 5 秒，入站帧及重组消息各限 4096 字节。 |
| PTY | 每条会话独立分配控制终端和进程组。初始尺寸与更新均限制在 1–512 列、1–256 行。标准流连接同一从端，正常构建没有 PTY 写入逻辑。 |
| 背压 | 每次最多读 8 KiB，加上帧前缀后等待发送完成才继续读。WS 写缓冲上限 32 KiB，发送超时 5 秒。TCP 请求 64 KiB 发送缓冲，实际大小由内核决定。暂停时停止读 PTY，仍处理控制帧。 |
| 超时 | 每 15 秒发 Ping，至下一次仍未收到 Pong 则断开。暂停最多 30 秒。组长退出后限时 35 秒收尾。若从端先关闭，等组长退出最多 1 秒。 |
| 浏览器 | [xterm.js 6.0.0 和 FitAddon 0.11.0](web/README.md)。待处理写入达到 256 KiB 或 128 次时暂停，降至 64 KiB 且不超过 32 次时恢复。硬上限 4 MiB 或 2048 次，滚动历史 500 行。 |

这些上限针对应用队列和会话数。浏览器原生队列、网络栈、终端内部数据和子进程本身的 CPU、内存另计。服务不提供身份认证、容器隔离或资源配额。浏览器同源检查不能防止其他本地程序伪造请求。

子进程沿用服务用户权限和当前目录，环境重建为 `TERM=xterm-256color`、`LANG=C.UTF-8`、`PATH=/usr/bin:/bin`。描述符 3 及以上在 exec 时关闭。断开或服务收到 INT、TERM、HUP 时会强制终止原进程组并等待回收，子进程没有保存文件的宽限期。请勿运行会脱离该组、守护化、修改重要文件或需要正常收尾的程序。详见 [HANDOFF.md](HANDOFF.md)。

## 验证与交接

- [测试报告和复现步骤](TEST_REPORT.md) 含协议、异常退出、资源、并发、安全边界、浏览器与单独启用的隔离输入测试。
- [基准说明](bench/README.md) 和 [逐轮结果](bench/results.json) 对照原版 ttyd 的启动、CPU、RSS、连续输出延迟。
- [交接文档](HANDOFF.md) 含上游对照、帧格式、兼容范围、清理机制和平台限制。

## 许可

本项目采用 [MIT](LICENSE)，保留 [ttyd 的原始版权和许可声明](https://github.com/tsl0922/ttyd/blob/40e79c706be14029b391f369bee6613c31667abb/LICENSE)。前端保留 [xterm.js](web/LICENSE.xterm)、[FitAddon](web/LICENSE.fit) 与 [VS Code](web/LICENSE.vscode) 的许可。Rust 依赖按各自许可证分发，[THIRD_PARTY.txt](THIRD_PARTY.txt) 收录锁定的 Linux x86_64 构建依赖声明。以上内容一并内嵌在 `/licenses.txt`。修改依赖后，在构建完成且依赖缓存可用时运行 `python3 scripts/notices.py` 并检查变更，再重新编译。
