# Termloop 交接

## 从这里接手

项目是独立的本地 Rust 工程。先看 [README](README.md) 里的构建与 30 秒只读演示，再按 [测试报告](TEST_REPORT.md) 跑回归。入口在 [src/main.rs](src/main.rs)。`cargo build --locked --release` 的结果是单个嵌入前端的服务程序。更改 `web/` 之后需要重新编译。项目不需要服务安装、线上部署或凭据配置。

开发时先用简化的 HTTP 路由、WebSocket 与真实 PTY 建立可编译原型，在回环地址收到了 `1Termloop`、`2{}` 和 `0hello\r\n`。随后补齐帧状态、退出处理、资源上限、前端和回归测试。保留的是完成版源码。

## v0.1.0 发布检查清单

工程基线为 `ce289a0`。第一轮单独检查源码、依赖、测试、分发物，不改生产行为。后续每阶段在本文件记录复现方法、变更、验证状态和剩余风险，提交记录以 `git log --oneline` 为准。

- [x] **审查**。检查 HTTP 升级、PTY 所有权、子进程和取消路径、前端积压、基准口径、构建可移植性和许可证。仓库没有旧标签，Cargo 版本 0.1.0。
- [x] **P0 生命周期**。复现并修复会话内的孤儿僵尸积累。确保不会提前回收组长、误收其他会话或将退出状态丢失。验证退出和突发断连。
- [x] **P0 数据和协议**。检查流控、终端积压、心跳、HTTP 和 WS 边界。只对确认的问题改行为，补回归用例。正常构建不开放输入。
- [ ] **P1 验证**。补并发压力、长连接、资源观测、跨目标构建和独立复审。记录原生、仿真、仅编译、未验证之间的差异。
- [ ] **P1 性能**。锁定发行构建，和官方 ttyd 同机交替运行。补不限速吞吐量、字节校验、启动、CPU、内存、连续输出延迟和变异范围。
- [ ] **P1 分发**。完善 README、示例、作者署名、许可证及 CI。生成可复现包、校验和和发布说明。使用独立目录验包。
- [ ] **最终验收**。核对提交历史、源文件及打包内容，复核依赖告警、敏感信息、测试与实际平台。所有本地门槛通过后才可创建新的个人公开仓库。已有同名仓库、授权不足或验收失败均停止发布。绝不覆盖已有引用。

### 第一轮审查记录

- 原进程组的中间子进程退出后，由 subreaper 接管的孙进程在会话存续期间退出。基线在两秒后仍可读到其状态 Z，断开才清除。现有测试覆盖组长先退出和断线，缺少组长存活时的回收断言。
- WebSocket 使用周期定时器且未区分主动的 Pong。单轮测试不足以确认系统挂起或阻塞恢复后的行为。浏览器队列用 mock 验证过，仍需检查真实突发输出。基准只覆盖定速，不能推算吞吐。
- 基线二进制含本地构建目录字符串。发布构建需重映射路径并重新核对。Git 历史作者使用 GitHub noreply 地址。Gitleaks 8.30.1 初扫三处匹配均在压缩后的 `web/xterm.js`，已按 npm 锁定 SHA-512 验证上游包并逐字节比对 JS、CSS 和许可，均为上游原件。最终扫描需单独复核匹配，不能对所有 JS 放行。
- cargo-audit 0.23.0 使用 RustSec 库 `a55cc7f`，扫描 80 个锁定依赖未报告已知漏洞。npm audit 对两项固定前端包也未报告已知漏洞。这些扫描不覆盖业务逻辑。

### 生命周期修复

`test_live_session_reaps_adopted_children_without_consuming_leader` 在基线上超过 3 秒仍看到退出的孤儿。现在先订阅 SIGCHLD，再用按 PGID 限定的 waitid 查看已退出进程，只回收非组长 PID。用 pidfd 观察组长，保持其 PID 到发完组信号之后。只读取 si_pid 以支持实时信号退出。退出观察在整个转发循环中保持同一个 future，暂停期间也能处理子进程通知。

在原生 x86_64 glibc 上资源套件通过，追加的 INT、TERM、HUP 测试各同时终止 4 个会话，部分处于暂停状态。原生 x86_64 musl 和 QEMU 用户态 AArch64 musl 上，孤儿、组长退出和末尾字节三项回归通过。这里的 QEMU 只仿真服务程序，子进程和内核仍由本机提供。

### 协议和流控复审

基线在 SIGSTOP 暂停 31 秒、首次发 Ping 前恢复的测试里，会补发积压的 tick 并立即以 1008 误断。修复后从每次实际发送完成起计时，只接受带有对应序号的 Pong。关闭应答移出可被取消的转发分支，许可持有到关闭完成。对重复子协议、空项、非法 token 逐项拒绝，仍允许 `other, tty` 协商。对应四项端到端回归及 5 项默认 Rust 测试通过，Clippy 通过。真实 Chromium 突发输出试验在约 8 MiB 负载下观察到暂停与恢复，最终标记可读。

### 基准工具复核

新增独立进程的 32 MiB 不限速输出，记录帧数、有效字节、端到端耗时及吞吐。初次对照使用官方 1.7.7 与基线程序，双方均通过数据摘要和正常关闭校验。此时旧版 results.json 仍是初始定速数据，待发行构建锁定后替换。不得用不同环境的单轮数据推断性能提升。

## 上游研究与对应关系

基线为 [tsl0922/ttyd 1.7.7](https://github.com/tsl0922/ttyd/tree/40e79c706be14029b391f369bee6613c31667abb)，提交 `40e79c706be14029b391f369bee6613c31667abb`。对照该版本的 C 服务端和 TypeScript 客户端，用 Rust 重写会话管理。未链接 C 服务端，未移植终端解析或渲染算法。

| 原实现 | 本项目 | 取舍 |
|---|---|---|
| [server.c](https://github.com/tsl0922/ttyd/blob/1.7.7/src/server.c) 和 [http.c](https://github.com/tsl0922/ttyd/blob/1.7.7/src/http.c) | [main.rs](src/main.rs)、[http.rs](src/http.rs) | 用 Tokio、Hyper 和 Axum 处理 HTTP/1.1 与升级。只允许确定的资源路径，保留无凭据的空令牌响应。 |
| [server.h](https://github.com/tsl0922/ttyd/blob/1.7.7/src/server.h) 和 [protocol.c](https://github.com/tsl0922/ttyd/blob/1.7.7/src/protocol.c) | [protocol.rs](src/protocol.rs)、[session.rs](src/session.rs) | 保留 `tty`、二进制消息、握手顺序、尺寸和流控。用有界消息与异步发送代替 libwebsockets 的可写回调。 |
| [pty.c](https://github.com/tsl0922/ttyd/blob/1.7.7/src/pty.c) | [pty.rs](src/pty.rs) | 原版 Unix 路径采用 forkpty、libuv 和等待线程。此处显式分配主从端、建立控制终端，用 AsyncFd 和 pidfd 等待就绪。 |
| [xterm 客户端](https://github.com/tsl0922/ttyd/blob/1.7.7/html/src/components/terminal/xterm/index.ts) | [app.js](web/app.js) 与 [前端说明](web/README.md) | 上游 1.7.7 使用 xterm.js 5 系列。这里使用独立打包的 6.0.0 和兼容 FitAddon。原版前端另作互操作测试，分发包不含上游整页。 |

## 协议契约

1. 浏览器从 `http://127.0.0.1:端口/` 读取内嵌页面。上游无认证客户端可先请求 `GET /token`，返回 `{"token":""}`。这里没有身份认证。服务检查唯一 Host，对 WS 强制精确同源 Origin，拒绝含查询串的请求。若存在 `Sec-Fetch-Site`，只接受 `same-origin` 或 `none`。
2. 客户端在 `/ws` 发起标准 WebSocket 升级，必须提供 `tty` 子协议。升级本身不启动子进程。5 秒内首个应用消息应为二进制 UTF-8 JSON，例如 `{"AuthToken":"","columns":80,"rows":24}`。必须以左花括号开头，令牌可省略或为空字符串。行列必须是范围内的整数，未知字段、重复字段、缺失尺寸和再次初始化均拒绝。
3. 创建 PTY 成功后，服务先发二进制 `1Termloop` 和 `2{}`，避免透露主机名或命令行。后续每条消息第一个字节是 ASCII 指令，消息边界与文本行、UTF-8 字符边界无关。

| 方向 | 前缀及负载 | 行为 |
|---|---|---|
| 服务到浏览器 | `0` 加 PTY 原始字节 | 标准输出、错误和终端控制序列合流。终端行规程可能把 LF 转成 CRLF。 |
| 浏览器到服务 | `1{"columns":120,"rows":32}` | 校验后调用 TIOCSWINSZ。前台进程组可接收 SIGWINCH。 |
| 浏览器到服务 | 单字节 `2` 或 `3` | 暂停或恢复对主端的读取。重复暂停不会延长期限。已发送的数据可能仍在途中。 |
| 浏览器到服务 | `0` 加字节 | 正常构建一律丢弃。前端也禁用了输入。仅隔离测试可写入固定探针。 |

4. 文本帧、非法应用消息或策略超时关闭码为 1008。正常退出为 1000。启动失败、非零退出、被信号终止或 PTY 异常为 1011。原版 C 代码在部分异常路径设置 1006，[RFC 6455 §7.4.1](https://www.rfc-editor.org/rfc/rfc6455#section-7.4.1) 将其保留给本地异常报告。本服务不会在线路上发送 1006。帧超长、套接字写超时、网络错误或进程被强制结束时，客户端可能收不到关闭帧。

## 生命周期与安全边界

- 监听器、会话控制和异步 PTY 读取运行在单线程 Tokio 运行时。启动和正常回收通过阻塞线程池处理。会话许可从升级前占用到回收完成。每次 PTY 读后等待 WS 刷新，客户端停读时背压传到内核 PTY 队列，写出方会阻塞。具体上限见 [README](README.md)。
- 用绝对路径和独立参数调用 `Command`，不拼接 shell 文本。exec 前创建新会话并设置控制终端，通过 [close_range](https://man7.org/linux/man-pages/man2/close_range.2.html) 的 CLOEXEC 标记关闭多余描述符。预设程序继承当前目录和本机用户权限，须由本地操作者选择。只读仅约束输入，程序仍能产生本地副作用。
- 通过 [pidfd_open](https://man7.org/linux/man-pages/man2/pidfd_open.2.html) 观察组长退出，不提前 wait 复用 PID。即使同组后代占有从端，也会先结束该组并读完内核已有输出。Linux 的主端 EIO 按从端关闭处理。断开、错误和任务取消路径最终都由进程组守卫回收。正常清理先发 SIGKILL 再 wait，绝不在回收组长后再按旧组号发信号。
- 服务只在自身进程设置 [child subreaper](https://man7.org/linux/man-pages/man2/PR_SET_CHILD_SUBREAPER.2const.html)，以便对同组孤儿执行 waitid。不改宿主机安全策略。保证范围是**原进程组**。更改进程组、另建会话或守护化的后代可能继续运行或留下僵尸。服务本身遭 SIGKILL、机器掉电，或任务陷入不可中断的内核等待时，无法保证立即回收。
- HTTP Host、Origin、Fetch Metadata、禁止嵌入及 CSP 用于约束浏览器来源。无令牌或用户认证。本地原生进程可伪造这些头并重复启动配置好的命令。严禁转发到其他机器，不要用会读取私密文件的程序。
- 不支持远程命令、URL 参数、可写生产模式、文件传输、TLS、登录、跨连接复用、后台会话、管理平台、用户系统或 Herdr。不存在后台自动重连或部署任务。

## 已知限制与维护

只在 Linux x86_64 上验证。依赖 `/dev/ptmx`、devpts、Linux pidfd、进程级 subreaper 与 close_range。Linux 5.11 是所用接口的最低内核要求，未在最低版本实测。在限制这些系统调用的容器中可能无法启动会话。先查看本地服务错误，不要为此放宽系统安全设置。其他 Linux 架构、musl 和 WSL 未验证。macOS、BSD、Windows ConPTY 没有后端，非 Linux 目标会拒绝编译。浏览器仅测过 Chromium，窄视口测试也在桌面 Chromium 内完成。

若更新上游版本，先核对协议常量、初始化顺序、客户端尺寸字段与默认权限。然后更新 [原版前端测试](demo/check_upstream.py) 和 [基准](bench/compare.py) 内经核实的文件摘要，重跑同一组负载。不要将本文的单机数字当作跨机器性能门槛。
