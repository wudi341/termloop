# 浏览器端

Rust 编译时嵌入这组资源。运行时只访问当前回环地址，不需要 Node、CDN 或字体下载。使用 xterm.js 的 DOM 渲染器和 FitAddon 的 `proposeDimensions()`，将列、行分别限制在 512 和 256 以内。窗口变化时用 `ResizeObserver` 重新测量。

页面使用 [ttyd 1.7.7](https://github.com/tsl0922/ttyd/blob/1.7.7/html/src/components/terminal/xterm/index.ts) 的 `tty` 子协议。连接 `/ws` 后发送含空 `AuthToken`、`columns`、`rows` 和 `outputWindow: 32` 的二进制 JSON。后续只发送尺寸变化 `1` 加 JSON、暂停 `2` 和恢复 `3`。这些前缀都是单个 ASCII 字节。服务器输出帧的首字节为 `0`，其余字节原样交给 xterm.js 解码。页面仅识别协商好的输出帧数，不允许远程修改标题或渲染选项，也不解析 URL 参数。禁用终端输入和 OSC 8 链接，不注册键盘转发或剪贴板插件。断开后保留输出，不自动重连。刷新页面会创建新会话。

## 背压

浏览器的网络线程有可能在 JavaScript 获得调度前收到大量数据。自带客户端请求可选的 `outputWindow`。服务端在偏好帧回送 32 后，每发 32 个输出帧就暂停读取 PTY，直到 xterm.js 完成这一批所有写入回调，客户端用原有的 `3` 恢复。每帧输出最多 8 KiB，单批最多 256 KiB。最后不足一批的尾部可以直接结束。30 秒没有恢复则断开。该扩展不要求原版客户端配合，未协商时不自动分批。

连接不支持此扩展的 ttyd 时，按尚未触发 `terminal.write` 回调的有效载荷字节数和写入次数计量。达到 256 KiB 或 128 次时发送一次暂停，降至 64 KiB **且** 32 次以内才恢复。两种路径都执行硬上限。如果在途数据将使积压超过 4 MiB 或 2048 次，立即停止入队并断开。浏览器发送缓冲已达 8 KiB 时也停止发送控制消息并断开。回滚历史保留 500 行。

回调表示终端已处理数据，无法测量屏幕绘制时间。上述上限仅针对应用向渲染器提交的待处理数据，浏览器原生 WebSocket 缓冲、DOM、xterm.js 内部状态及系统网络缓冲另计。只运行可信本地程序。

## 依赖与验证

- [@xterm/xterm 6.0.0](https://www.npmjs.com/package/@xterm/xterm/v/6.0.0) 提供 `xterm.js`、`xterm.css` 和 `LICENSE.xterm`。
- [@xterm/addon-fit 0.11.0](https://www.npmjs.com/package/@xterm/addon-fit/v/0.11.0) 提供 `fit.js` 和 `LICENSE.fit`，其中 JS 文件从 `addon-fit.js` 更名。
- 两包均使用 MIT 许可。xterm.js 包含源于 VS Code 的代码，另附 [Microsoft MIT 许可](https://github.com/microsoft/vscode/blob/1.100.0/LICENSE.txt) 的副本 `LICENSE.vscode`。再分发时保留这些声明。Source map 未打包。

在项目根目录执行下列命令。第一条可离线校验。第二条仅用于重新提取前端依赖，通过 Python 3 标准库下载并校验固定的 npm 压缩包 SHA-512，不执行安装脚本，保留已附的 Microsoft 许可。

```sh
(cd web && sha256sum -c SHA256SUMS)
python3 web/vendor.py && (cd web && sha256sum -c SHA256SUMS)
```

可选测试 `python3 web/check_flow.py` 需要 Playwright Python 和 Chromium，实测版本分别为 1.62.0 和 156.0.8078.79。脚本用 Playwright 拦截 HTTP 和 WebSocket，在无头浏览器内检查真实 xterm.js 的中文渲染、窗口变化和标题策略，再挂起写回调来模拟慢渲染器。协商窗口时检查连续两批都等第 32 次写回调才发送恢复。未协商时检查字节和条数阈值及 4 MiB 超限断开。整个测试无需监听端口或启动 PTY。
