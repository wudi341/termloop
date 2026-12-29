# Termloop v0.1.0

Read-only browser viewer for one trusted local program per connection.
Linux 5.11+ with devpts, pidfd and close_range support is required. See
`SOURCE.txt` for the architecture and Git commit. The x86_64 package was
tested on native Linux. The AArch64 package was exercised under QEMU user-mode
emulation with an x86_64 Linux kernel and native child programs.

## Quick start · 快速开始

```sh
./termloop --port 0 -- /usr/bin/printf 'hello from the PTY\n'
```

Open the printed **127.0.0.1** address on the same machine. Each connection
runs a new process. Ctrl+C stops the server. To see resizing in action,
stop the first server and run the 30-second Python demo.

```sh
./termloop --port 0 -- /usr/bin/python3 -I -S "$PWD/demo/output.py"
```

请在同一台机器上打开终端打印的地址。调整浏览器窗口，对照子进程输出与页脚的尺寸。刷新会重新运行程序，点击“断开”会结束当前进程组，在启动服务的终端按 Ctrl+C 停止服务。

## Trust boundary · 安全边界

Use on a trusted single-user machine only. There is no authentication.
Other local programs can launch the configured command and see its output.
Never expose the listener, forward its port, or use a shell, real credentials,
sensitive output or state-changing commands. The child inherits the working
directory and user permissions. Disconnect kills its original process group,
without a grace period. Detached descendants can survive. The viewer is not a
sandbox.

仅供受信任的单用户本机使用，不提供鉴权。其他本地进程可触发预设程序并读取输出。不要转发端口，不要传入 shell、真实凭据、敏感内容或修改重要状态的命令。子进程沿用用户权限和当前目录。断开后原进程组会被强制终止，脱离该组的后代可能继续运行。

The project uses MIT. Keep `LICENSE`, `THIRD_PARTY.txt` and `licenses/`
with redistributions. Upstream protocol and attribution come from
[tsl0922/ttyd](https://github.com/tsl0922/ttyd/tree/1.7.7).
