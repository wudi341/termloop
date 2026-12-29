"use strict";

const container = document.getElementById("terminal");
const disconnect = document.getElementById("disconnect");
const statusLine = document.getElementById("status");
const size = document.getElementById("size");
document.getElementById("host").textContent = location.host;

const terminal = new Terminal({
  disableStdin: true,
  scrollback: 500,
  fontSize: 14,
  fontFamily: 'ui-monospace, "DejaVu Sans Mono", monospace',
  lineHeight: 1.25,
  cursorInactiveStyle: "none",
  theme: {
    background: "#0c1118",
    foreground: "#dce6ee",
    green: "#65e2c1",
    blue: "#89baff",
    cyan: "#73d8eb",
    red: "#ff968d",
    yellow: "#ffd18a",
  },
});
// Keep OSC 8 hyperlinks inert. No WebLinks or clipboard add-ons.
terminal.parser.registerOscHandler(8, () => true);
const fit = new FitAddon.FitAddon();
terminal.loadAddon(fit);
terminal.open(container);

function fitWindow() {
  const dims = fit.proposeDimensions();
  if (dims) {
    terminal.resize(Math.min(512, dims.cols), Math.min(256, dims.rows));
  }
  size.textContent = terminal.cols + " × " + terminal.rows;
}

fitWindow();
new ResizeObserver(fitWindow).observe(container);

const socket = new WebSocket("ws://" + location.host + "/ws", "tty");
socket.binaryType = "arraybuffer";
const encoder = new TextEncoder();
const outputWindow = 32;
let windowed = false;
let completed = 0;
let stopped = false;

function showStatus(message, state) {
  statusLine.textContent = message;
  statusLine.dataset.state = state;
}

function stop(message, state) {
  if (stopped) return;
  stopped = true;
  disconnect.disabled = true;
  socket.close(1000);
  showStatus(message, state);
}

function send(control) {
  if (socket.readyState !== WebSocket.OPEN || stopped) return;
  if (socket.bufferedAmount >= 8192) {
    stop("控制消息积压，已断开", "error");
    return;
  }
  socket.send(encoder.encode(control));
}

function dimensions() {
  return { columns: terminal.cols, rows: terminal.rows };
}

socket.onopen = () => {
  if (stopped) return;
  send(JSON.stringify({ AuthToken: "", ...dimensions(), outputWindow }));
  terminal.onResize(() => send("1" + JSON.stringify(dimensions())));
  disconnect.disabled = false;
  showStatus("已连接", "live");
};

// Bound outstanding xterm.write calls by byte count and callback count.
// PAUSE is advisory; messages already in flight can still arrive.
let pendingBytes = 0;
let pendingWrites = 0;
let paused = false;

socket.onmessage = ({ data }) => {
  if (stopped || !(data instanceof ArrayBuffer)) return;
  const frame = new Uint8Array(data);
  // Only accept confirmation of the requested window. Never apply remote
  // renderer preferences or a title to this read-only page.
  if (frame[0] === 0x32 && frame.length <= 128) {
    try {
      const options = JSON.parse(new TextDecoder().decode(frame.subarray(1)));
      windowed = options.outputWindow === outputWindow;
    } catch {
      // An upstream ttyd without this extension uses PAUSE/RESUME below.
    }
    return;
  }
  if (frame[0] !== 0x30 || frame.length < 2) return;
  const bytes = frame.length - 1;
  if (pendingBytes + bytes > 4 * 1024 * 1024 || pendingWrites >= 2048) {
    stop("输出积压，已断开", "error");
    return;
  }
  pendingBytes += bytes;
  pendingWrites++;
  if (!windowed && !paused && (pendingBytes >= 256 * 1024 || pendingWrites >= 128)) {
    paused = true;
    send("2");
  }
  terminal.write(frame.subarray(1), () => {
    pendingBytes -= bytes;
    pendingWrites--;
    if (windowed && ++completed === outputWindow) {
      completed = 0;
      send("3");
    } else if (paused && pendingBytes <= 64 * 1024 && pendingWrites <= 32) {
      paused = false;
      send("3");
    }
  });
};

socket.onclose = ({ code }) => {
  if (code === 1000) stop("会话结束", "closed");
  else if (code === 1011) stop("进程或服务异常退出", "error");
  else stop("连接中断 (" + code + ")", "error");
};
disconnect.onclick = () => stop("已断开", "closed");
window.addEventListener("pagehide", () => stop("已断开", "closed"));
