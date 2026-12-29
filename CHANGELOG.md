# Changelog

## v0.1.0 (unreleased)

First standalone version of Termloop.

- View the PTY of a fixed local program from an embedded xterm.js client.
- Bind only to IPv4 loopback, check Host and WebSocket Origin, and keep production input disabled.
- Support the read-only ttyd 1.7.7 binary protocol, resize events and pause/resume. The bundled viewer also requests 32-frame render windows.
- Bound concurrent sessions, message sizes, renderer backlog and blocked writes. Reap the original process group on disconnect or shutdown.
- Provide reproducible Linux musl packages for x86_64 and AArch64, a finite demo, integration tests, and benchmark tooling.

Linux 5.11+ is required. Local peers can trigger the preset program. Detached
descendants, multi-user authentication, remote administration and production
write access are outside the supported scope.
