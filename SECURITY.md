# Security policy · 安全边界

Termloop is intended for trusted single-user Linux machines only. Anyone able
to connect locally can request a new instance of the preset program and
read its output. A local process can supply browser-like headers.

## Safe use

- Use an ordinary, unprivileged account. Choose a trusted executable with a trusted working directory. Expect repeated, simultaneous invocations and abrupt termination.
- Never run shells, credential prompts, privileged utilities, or programs that expose secrets or change important state. A read-only viewer does not restrict the operating-system permissions of a child.
- Keep the listener local. Do not forward the port, proxy it to other interfaces or publish it as a web service. An untrusted local user, compromised browser extension, or hostile child process is outside the security boundary.
- Keep output and logs private. Do not paste terminal transcripts, environment dumps, account data, or tokens into issues.

## Enforced by the service

The listener is IPv4 loopback only. HTTP requests require a matching Host,
and upgrades require an exact Origin, subprotocol and path. Query arguments
and unexpected application messages are rejected. There is no user database
or login. A credential-free token response exists for protocol compatibility.

The executable and argument vector are local configuration. The child gets
only `TERM=xterm-256color`, `LANG=C.UTF-8` and `PATH=/usr/bin:/bin`. Extra
descriptors are marked close-on-exec. The service cannot stop a trusted
program from reading files, making network requests or changing behavior
in response to terminal resize signals.

Disconnect, send timeout or orderly server shutdown terminates the original
process group. Detached processes, an uninterruptible kernel wait and sudden
server death are outside that guarantee. Limits on concurrent connections,
frame sizes and queues do not bound total memory or CPU usage of arbitrary
programs. No network deployment, sandbox or multi-user isolation is provided.

## Reporting

If GitHub offers **Report a vulnerability** in this repository, use the private
reporting form. Otherwise request a private contact route from the maintainer
without posting sensitive details. Include the affected version and a minimal
local reproduction with synthetic data. Do not test other people's machines.

请不要公开终端记录或泄露凭据。使用仓库提供的私密报告渠道，或先仅请求私下联系方式。
