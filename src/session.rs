use std::{sync::Arc, time::Duration};

use axum::extract::ws::{CloseFrame, Message, WebSocket};
use futures_util::SinkExt;
use tokio::{
    sync::OwnedSemaphorePermit,
    time::{Instant, interval_at, sleep_until, timeout},
};

use crate::{
    http::Config,
    protocol::{self, Control, Size},
    pty::Pty,
};

const IO_TIMEOUT: Duration = Duration::from_secs(5);
const MAX_PAUSE: Duration = Duration::from_secs(30);
const PING_INTERVAL: Duration = Duration::from_secs(15);

#[derive(Debug)]
enum Fault {
    Transport,
    Policy,
    Process,
}

pub async fn run(mut ws: WebSocket, cfg: Arc<Config>, slot: OwnedSemaphorePermit) {
    let (code, reason) = match serve(&mut ws, cfg, slot).await {
        Ok(()) => (1000, "process exited"),
        Err(Fault::Policy) => (1008, "invalid control or timeout"),
        Err(Fault::Process) => (1011, "process failed"),
        Err(Fault::Transport) => return,
    };
    let _ = send(
        &mut ws,
        Message::Close(Some(CloseFrame {
            code,
            reason: reason.into(),
        })),
    )
    .await;
}

async fn send(ws: &mut WebSocket, msg: Message) -> Result<(), Fault> {
    timeout(IO_TIMEOUT, ws.send(msg))
        .await
        .map_err(|_| Fault::Transport)?
        .map_err(|_| Fault::Transport)
}

// Skip WS-level controls. Tungstenite queues automatic pong/close replies.
async fn receive(ws: &mut WebSocket) -> Result<Message, Fault> {
    match ws.recv().await {
        Some(Ok(Message::Close(_))) => {
            let _ = timeout(IO_TIMEOUT, ws.flush()).await;
            Err(Fault::Transport)
        }
        Some(Ok(Message::Text(_))) => Err(Fault::Policy),
        Some(Ok(msg)) => Ok(msg),
        _ => Err(Fault::Transport),
    }
}

async fn init(ws: &mut WebSocket) -> Result<Size, Fault> {
    loop {
        if let Message::Binary(data) = receive(ws).await? {
            return protocol::initial(&data).ok_or(Fault::Policy);
        }
    }
}

async fn serve(
    ws: &mut WebSocket,
    cfg: Arc<Config>,
    slot: OwnedSemaphorePermit,
) -> Result<(), Fault> {
    let size = timeout(IO_TIMEOUT, init(ws))
        .await
        .map_err(|_| Fault::Policy)??;
    let (pty, slot) = tokio::task::spawn_blocking(move || {
        let pty = Pty::spawn(&cfg.argv, size.columns, size.rows).map_err(|err| {
            eprintln!("PTY startup failed: {err}");
            Fault::Process
        })?;
        Ok((pty, slot))
    })
    .await
    .map_err(|_| Fault::Process)??;

    let result = relay(
        ws,
        &pty,
        #[cfg(test)]
        false,
    )
    .await;
    // A child in a slow system call must not block unrelated sessions.
    // Keep the permit until this group has been waited for.
    let status = tokio::task::spawn_blocking(move || {
        let _slot = slot;
        pty.finish()
    })
    .await
    .map_err(|_| Fault::Process)?
    .map_err(|_| Fault::Process)?;
    result?;
    if status.success() {
        Ok(())
    } else {
        Err(Fault::Process)
    }
}

async fn relay(ws: &mut WebSocket, pty: &Pty, #[cfg(test)] probe: bool) -> Result<(), Fault> {
    for init in ["1Termloop", "2{}"] {
        send(ws, Message::binary(init)).await?;
    }
    let mut chunk = [0u8; 8193];
    chunk[0] = b'0';
    let mut exited = std::pin::pin!(pty.exited());
    let mut drain_deadline = None;
    let mut paused_until = None;
    let mut pings = interval_at(Instant::now() + PING_INTERVAL, PING_INTERVAL);
    let mut awaiting_pong = false;
    loop {
        tokio::select! {
            msg = receive(ws) => match msg? {
                Message::Pong(_) => awaiting_pong = false,
                Message::Binary(data) => match protocol::control(&data).ok_or(Fault::Policy)? {
                    Control::Pause => { paused_until.get_or_insert_with(|| Instant::now()+MAX_PAUSE); },
                    Control::Resume => paused_until = None,
                    Control::Resize(size) => pty.resize(size.columns,size.rows).map_err(|_| Fault::Process)?,
                    Control::Input(_bytes) => {
                        // The isolated test uses an in-memory socket and one literal.
                        // No PTY writes are compiled into the server.
                        #[cfg(test)]
                        if probe && _bytes == b"probe\n" {
                            pty.test_write(_bytes).await.map_err(|_| Fault::Process)?;
                        }
                    }
                },
                _ => {}
            },
            _ = pings.tick() => {
                if awaiting_pong { return Err(Fault::Policy); }
                send(ws, Message::Ping(Default::default())).await?;
                awaiting_pong = true;
            },
            _ = deadline(paused_until) => return Err(Fault::Policy),
            _ = deadline(drain_deadline) => return Err(Fault::Process),
            state = &mut exited, if drain_deadline.is_none() => {
                state.map_err(|_| Fault::Process)?;
                // Bound the tail even if a child moved into another group
                // and kept the slave open. Allow a full renderer pause.
                drain_deadline = Some(Instant::now() + MAX_PAUSE + IO_TIMEOUT);
            }
            len = pty.read(&mut chunk[1..]), if paused_until.is_none() => {
                let len = len.map_err(|_| Fault::Process)?;
                if len == 0 {
                    if drain_deadline.is_none() {
                        // Linux may report slave EIO just before the leader exits.
                        timeout(Duration::from_secs(1), &mut exited).await
                            .map_err(|_| Fault::Process)?.map_err(|_| Fault::Process)?;
                    }
                    return Ok(());
                }
                // One flushed message per read, no unbounded intermediate queue.
                send(ws, Message::binary(chunk[..=len].to_vec())).await?;
            }
        }
    }
}

async fn deadline(at: Option<Instant>) {
    match at {
        Some(at) => sleep_until(at).await,
        None => std::future::pending().await,
    }
}

#[cfg(test)]
mod tests;
