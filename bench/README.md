# 在本机对照 ttyd 1.7.7

## 复现

在 Linux x86_64 上，从项目根目录执行。使用可读的 `/proc`、glibc、Python 3.11 或更新版本及 `websockets==16.0`。负载由 `/usr/bin/python3` 独立运行，只用标准库。请等编译、其他测试结束后再测量。

```sh
./scripts/build-linux.sh x86_64-unknown-linux-musl
python3 -m venv .venv
.venv/bin/python -m pip install websockets==16.0
(
  set -eu
  mkdir -p target/reference
  cd target/reference
  base=https://github.com/tsl0922/ttyd/releases/download/1.7.7
  curl -fLsS "$base/SHA256SUMS" -o SHA256SUMS
  curl -fLsS "$base/ttyd.x86_64" -o ttyd.x86_64
  grep '  ttyd\.x86_64$' SHA256SUMS | sha256sum --check -
  echo '8a217c968aba172e0dbf3f34447218dc015bc4d5e59bf51db2f2cd12b7be4f55  ttyd.x86_64' | sha256sum --check -
  chmod u+x ttyd.x86_64
  ./ttyd.x86_64 --version
)
.venv/bin/python bench/compare.py --ttyd target/reference/ttyd.x86_64 --termloop target/x86_64-unknown-linux-musl/release/termloop --rounds 10 > target/results.json
```

对照程序来自 [ttyd 1.7.7 官方发行页](https://github.com/tsl0922/ttyd/releases/tag/1.7.7)。Linux x86_64 静态二进制显示 `ttyd version 1.7.7-40e79c7`，对应[上游源码](https://github.com/tsl0922/ttyd/tree/40e79c706be14029b391f369bee6613c31667abb)。脚本会在运行之前再检查文件摘要。原版二进制不随项目分发。

## 运行条件

每轮每个服务使用两个独立的新进程，先定速、再不限速，串行执行。奇数轮先测 ttyd，偶数轮先测 termloop，默认 6 轮。可用 `--rounds 1 --baseline-only` 单独验证参考程序。JSON 的 `runs` 记录每一次测量，`medians` 取每个字段的跨轮中位数，也保留平台和两份程序的摘要。缓存不清空，不修改内核配置。

- 两端均为默认只读。ttyd 使用 `-i 127.0.0.1 -O -p PORT -m 1`，termloop 使用 `--port PORT`。每次取空闲临时端口。脚本通过 `/proc` 检查服务只监听目标回环地址和端口，再建立一个同源连接。禁用客户端代理和 WebSocket 压缩。不发键盘输入。
- 启动服务时环境仅含 `PATH` 和 `LANG`。定速场景的固定命令是 `/usr/bin/python3 -I -S /绝对路径/emit.py`，无交互，无凭据。该脚本用单调时钟按 1 ms 周期计划写出 2,000 行，每行 1,024 字节（含换行，PTY 可能另加 CR）。若调度落后，会追赶原计划。最后等 100 ms 让缓冲发完再退出。
- 不限速场景使用相同的 Python 和脚本，固定附加 `bulk`。进程先写出 20 字节单调时钟时间戳，再尽快写 4,096 个带序号、每个 8 KiB 的 ASCII 块。数据无换行，消除 PTY 的 CR 展开。客户端流式校验 32 MiB 总长度及 SHA-256。启动、CPU、RSS 和逐行延迟只取定速进程。
- 客户端以 `tty` 子协议连接 `/ws`，发送 80×24 和空令牌的二进制 JSON，依次核对标题与偏好帧。将输出帧按字节拼回行，验证顺序、填充内容和总行数，要求连接正常结束。试验超时、丢行或数据错误即失败。每次运行都在 `finally` 中终止并等待服务进程，超时强制终止并报告错误。

## 指标口径与局限

| JSON 字段 | 含义 |
|---|---|
| `startup_ms` | 从调用 `Popen` 前到完整收到 HTTP `GET /token` 的首个 200 响应。拒绝连接后等待 0.2 ms 重试。包含调度与探测误差，不含静态资源下载。 |
| `idle_cpu_pct`、`active_cpu_pct` | 由 `clock_getcpuclockid` 取得服务进程所有线程的 CPU 时间，增量除以墙钟时间，100% 等于一个核心。排除 Python 客户端和 PTY 子进程。空闲窗口约 1 秒，工作窗口从连接前至收到最后一行，含 WS 握手及子进程启动。 |
| `idle_rss_kib`、`active_rss_kib` | `/proc/PID/smaps_rollup` 中服务进程的 RSS。空闲窗口末尾和接收第 1,000 行时各采样一次，包含共享页。两次快照无法表示峰值或单会话增量。 |
| `latency_p50_us`、`latency_p95_us`、`latency_p99_us` | 从子进程生成行时间戳到 Python 客户端拿到含行尾的 WebSocket 消息，使用同一台机器的 `monotonic_ns`。每轮按向上取整的百分位秩统计，再取跨轮中位数。 |
| `bulk_mib_s`、`bulk_ms` | 从发送端生成前导时间戳到客户端取到最后一个输出帧，分子仅含 32 MiB 数据。含发送端生成数据及接收端流式校验开销，排除建连及关闭等待。 |
| `bulk_frames`、`verified_bytes` | 含时间戳的输出帧总数、经摘要核验的有效字节数。 |
| `active_ms`、`verified_rows` | 工作窗口时长和核验完成的行数。 |

此负载覆盖 PTY、服务、回环传输和 Python 客户端调度。浏览器下载、xterm.js 绘制与前端暂停机制未参与计时。单连接的应用层吞吐包含 Python 两端和系统调度，无法推断服务单独的吞吐上限。静态链接方式、依赖库、虚拟机调度和共享宿主机负载都可能影响结果，尤其是尾延迟。

## 两个方向的浏览器互操作

安装 [开发说明](../CONTRIBUTING.md) 中的 Playwright 和 Chromium，在工程根目录运行。第一项使用精确提交的上游 HTML 头文件，SHA-256 验证后解压。仅上游原页面由临时回环服务提供，后续请求由 Rust 接管相同端口。`/token` 和 `/ws` 都走真实服务。第二项使用上文已校验的官方 ttyd 作为服务端，以 `-I` 载入自带页面，仅通过 Playwright 提供其 JS、CSS 和图标。两项均保持默认只读。

```sh
git clone --depth 1 --branch 1.7.7 https://github.com/tsl0922/ttyd.git target/upstream-1.7.7
export TERMLOOP_BIN="$PWD/target/x86_64-unknown-linux-musl/release/termloop"
.venv/bin/python demo/check_upstream.py target/upstream-1.7.7/src/html.h
.venv/bin/python bench/check_client.py --ttyd target/reference/ttyd.x86_64
```
