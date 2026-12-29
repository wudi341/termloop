# Termloop 测试报告

2026-12-29，Debian 13 x86_64，内核 6.18.64，Rust 1.90.0，Python 3.12.14，websockets 16.0，Playwright 1.62.0，Chromium 156.0.8078.79。基准负载和演示使用系统 Python 3.13.5。所有实际监听器只绑定 IPv4 回环。未使用真实凭据、外部端口映射或可写 shell。

## 验收结果

| 检查 | 结果 | 可观测证据 |
|---|---|---|
| 编译与静态检查 | 通过 | Debug 和 release 均使用 Cargo.lock 编译。rustfmt、Clippy 全目标零警告、JS 语法及 6 个前端文件的 SHA-256 校验通过。 |
| Rust 单元测试 | 4 通过，1 默认忽略 | CLI 无外部绑定、可写、URL 参数选项。命令参数按字面传递。初始 JSON 和控制帧的类型、重复键、越界和额外字段按预期处理。 |
| 单独启用的隔离交互 | 1 通过 | [隔离用例](src/session/tests.rs) 只用内存双工流做 HTTP 升级，不开监听端口。固定 Python 程序从 PTY 收到 `probe`，返回 `REPLY-PROBE`，排除终端本地回显造成的误判。正常构建不含该写入分支。 |
| 协议与安全边界 | 10 通过 | [test_protocol.py](tests/test_protocol.py) 检查进程实际监听地址、静态路径、Host、Origin、重复头、来源、子协议、查询参数、初始化时限、分片、4096/4097 字节边界、二进制输出、启动失败、非法控制帧隔离。注入只读探针后用 SIGWINCH 作同步点，子进程读到 512×256，stdin 不可读。 |
| 退出与资源 | 8 通过 | [test_resources.py](tests/test_resources.py) 覆盖正常、非零和信号退出时的 49,155 字节尾部，正常及突然断线、服务 SIGTERM、组长先退出、忽略 HUP/TERM 的同组后代、全部标准流先关闭、继承 FD 隔离。检查 PID 从 /proc 消失，连续 12 次会话后 FD 数回到基线。4 条并发 PTY 相互独立，第 5 条收到 503，释放后可补位。 |
| 流量与背压 | 3 通过 | [test_flow.py](tests/test_flow.py) 暂停后生产者受阻，恢复后 512 KiB 按字节一致。客户端停读时尝试写 64 MiB，写入未完成，进程在 8 秒检查窗口内被回收。30 秒暂停超时后关闭 1008，另一个会话仍能响应 Ping。 |
| 自带前端与真实服务 | 通过 | [check_browser.py](demo/check_browser.py) 在 920×480 和 390×700 视口核对中文显示及子进程报告的 105×18、43×29。点击断开后 PID 消失，服务继续运行。见[实测截图](demo/preview.png)。 |
| 原版前端与 Rust 服务 | 通过 | [check_upstream.py](demo/check_upstream.py) 校验并解压 1.7.7 的原始 `src/html.h`。临时回环 HTTP 服务只提供该页面，随后将端口交给未修改的 release 程序。原客户端访问真实 `/token`、`/ws`，从其 xterm 缓冲区核对 114×31 和 87×25 两次 PTY 尺寸，未发送输入帧。 |
| 慢渲染器 | 通过 | [check_flow.py](web/check_flow.py) 在 Chromium 中使用模拟 WebSocket 和可控写回调，核对字节数与条数两组暂停、恢复阈值，超出 4 MiB 断开且不再入队。此项独立于真实套接字停读测试。 |

发布版 Linux 黑盒套件共 **21 项，全部通过，44.285 秒**。其中不存在的可执行文件测试会产生预期的 `PTY startup failed` 日志。原版页面最初通过 Playwright 模拟 HTTP 响应，Chromium 拒绝其连接本地 WS。最终使用上表的真实回环页面交接方式，无需更改浏览器权限或服务 CSP。

## 对照结果

比较 [ttyd 1.7.7 官方 Linux x86_64 静态程序](https://github.com/tsl0922/ttyd/releases/tag/1.7.7) 和 Rust release 动态链接程序。两者使用同一无交互负载、同一 Python WebSocket 客户端。串行交替先后执行 6 对测量，每次计划每 1 ms 发送一行 1,024 字节，共 2,000 行。两端各验证 12,000 行，顺序和数据均正确。以下是各轮指标的中位数，括号内为最小值到最大值。

| 指标 | ttyd 1.7.7 | Termloop |
|---|---:|---:|
| 启动到首个完整 /token 响应，ms | 5.27（3.37–13.19） | 9.71（4.55–15.86） |
| 空闲 CPU，单核 % | 0.0067（0.0029–0.1384） | 0.0000（0–0） |
| 输出中 CPU，单核 % | 15.68（12.90–18.82） | 13.90（6.22–18.17） |
| 空闲 RSS，KiB | 1,304（1,296–1,308） | 2,338（2,192–2,356） |
| 输出中 RSS，KiB | 1,332（1,324–1,340） | 2,604（2,512–2,640） |
| 逐行延迟 p50，ms | 0.319（0.249–0.607） | 0.303（0.163–0.516） |
| 逐行延迟 p95，ms | 24.98（2.50–146.22） | 9.59（0.70–121.87） |
| 逐行延迟 p99，ms | 68.80（10.37–238.13） | 24.01（2.77–155.80） |

Rust 版工作时 RSS 中位数高出 1,272 KiB，六对测量中均较高。启动时间中位数较长，按轮比较两端各有三次先就绪。两端 p50 只相差约 0.016 ms。Rust 版工作 CPU、p95、p99 的中位数较低，但尾延迟波动明显，六轮短样本不足以断言稳定的速度优势。

计时从子进程在生成每行时记录单调时钟，到客户端取得含行尾的 WS 消息。包含 PTY、传输和客户端调度，不含浏览器渲染。CPU 和 RSS 只计服务进程。空闲 CPU 为零表示约 1 秒采样窗口内未测到增量。RSS 是单点快照，不能推算峰值。共享虚拟机允许调度 5 个逻辑 CPU，cgroup 配额相当于 4 核。未固定核、清除系统缓存或修改机器设置。

[原始 JSON](bench/results.json) 保存每轮数据、二进制摘要和平台信息。[方法与复现命令](bench/README.md) 说明计时点及上游程序校验。未测最大吞吐、长时间稳定性、屏幕绘制时延、其他内核或真实移动设备。平台限制见 [HANDOFF](HANDOFF.md)。

## 复现

从工程根目录开始，安装 Python 测试依赖到项目虚拟环境。使用系统已有的 Chromium 或 Playwright 管理的 Chromium。需要可读的 Linux /proc。请勿使用 Python 的 `-O` 模式运行测试。

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo build --locked --release
cargo test --locked
(cd web && sha256sum -c SHA256SUMS)
node --check web/app.js

python3 -m venv .venv
.venv/bin/python -m pip install -r tests/requirements.txt playwright==1.62.0
export TERMLOOP_BIN="$PWD/target/release/termloop"
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python web/check_flow.py
.venv/bin/python demo/check_browser.py
```

仅在要验证固定探针时，显式运行默认忽略的隔离测试。无须启动外部服务。

```sh
cargo test --locked -- --ignored --exact session::tests::isolated_input
```

可选的原版浏览器互操作检查需要已核验版本的上游源文件。该脚本在解压执行前检查 SHA-256，页面不会被打包进服务。

```sh
git clone --depth 1 --branch 1.7.7 https://github.com/tsl0922/ttyd.git target/upstream-1.7.7
.venv/bin/python demo/check_upstream.py target/upstream-1.7.7/src/html.h
```
