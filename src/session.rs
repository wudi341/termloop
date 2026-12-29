use std::{sync::Arc, time::Duration};

use axum::extract::ws::{CloseFrame, Message, WebSocket};
use futures_util::SinkExt;
use tokio::{
    sync::OwnedSemaphorePermit,
    time::{Instant, sleep, sleep_until, timeout},
};

use crate::{
    http::Config,
    protocol::{self, Control, OUTPUT_WINDOW, Size},
    pty::Pty,
};

const IO_TIMEOUT: Duration = Duration::from_secs(5);
const MAX_PAUSE: Duration = Duration::from_secs(30);
const PING_INTERVAL: Duration = Duration::from_secs(15);

#[derive(Debug)]
enum Fault {
    Closed,
    Transport,
    Policy,
    Process,
}

// The session permit covers startup, child reaping and the close handshake.
pub async fn run(mut ws: WebSocket, cfg: Arc<Config>, _slot: OwnedSemaphorePermit) {
    let (code, reason) = match serve(&mut ws, cfg).await {
        Ok(()) => (1000, "process exited"),
        Err(Fault::Policy) => (1008, "invalid control or timeout"),
        Err(Fault::Process) => (1011, "process failed"),
        Err(Fault::Closed) => {
            // Tungstenite has queued the peer's Close response. Flush outside
            // select! so PTY readiness cannot cancel the closing handshake.
            let _ = timeout(IO_TIMEOUT, ws.flush()).await;
            return;
        }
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

async fn receive(ws: &mut WebSocket) -> Result<Message, Fault> {
    match ws.recv().await {
        Some(Ok(Message::Close(_))) => Err(Fault::Closed),
        Some(Ok(Message::Text(_))) => Err(Fault::Policy),
        Some(Ok(msg)) => Ok(msg),
        _ => Err(Fault::Transport),
    }
}

async fn init(ws: &mut WebSocket) -> Result<(Size, bool), Fault> {
    loop {
        if let Message::Binary(data) = receive(ws).await? {
            return protocol::initial(&data).ok_or(Fault::Policy);
        }
    }
}

async fn serve(ws: &mut WebSocket, cfg: Arc<Config>) -> Result<(), Fault> {
    let (size, windowed) = timeout(IO_TIMEOUT, init(ws))
        .await
        .map_err(|_| Fault::Policy)??;
    let pty = tokio::task::spawn_blocking(move || Pty::spawn(&cfg.argv, size.columns, size.rows))
        .await
        .map_err(|_| Fault::Process)?
        .map_err(|err| {
            eprintln!("PTY startup failed: {err}");
            Fault::Process
        })?;

    let result = relay(
        ws,
        &pty,
        windowed,
        #[cfg(test)]
        false,
    )
    .await;
    // A child in a slow system call must not block unrelated sessions.
    let status = tokio::task::spawn_blocking(move || pty.finish())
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

async fn relay(
    ws: &mut WebSocket,
    pty: &Pty,
    windowed: bool,
    #[cfg(test)] probe: bool,
) -> Result<(), Fault> {
    send(ws, Message::binary("1Termloop")).await?;
    let preferences = if windowed {
        Message::binary(format!(r#"2{{"outputWindow":{OUTPUT_WINDOW}}}"#))
    } else {
        Message::binary("2{}")
    };
    send(ws, preferences).await?;
    let mut sent = 0;
    let mut chunk = [0u8; 8193];
    chunk[0] = b'0';
    let mut exited = std::pin::pin!(pty.exited());
    let mut drain_deadline = None;
    let mut paused_until = None;
    let mut ping = std::pin::pin!(sleep(PING_INTERVAL));
    let mut sequence = 0u64;
    let mut awaiting_pong = false;
    loop {
        tokio::select! {
            msg = receive(ws) => match msg? {
                Message::Pong(data) if data.as_ref() == sequence.to_be_bytes() => {
                    awaiting_pong = false;
                }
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
            _ = &mut ping => {
                if awaiting_pong { return Err(Fault::Policy); }
                sequence = sequence.wrapping_add(1);
                send(ws, Message::Ping(sequence.to_be_bytes().to_vec().into())).await?;
                awaiting_pong = true;
                // A stalled scheduler must not replay missed ticks and time
                // out a Ping before its peer had a chance to answer.
                ping.as_mut().reset(Instant::now() + PING_INTERVAL);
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
                // Native browser WebSocket queues can run ahead of JavaScript.
                // For opted-in clients, pause before sending another batch.
                if windowed {
                    sent += 1;
                    if sent == OUTPUT_WINDOW {
                        sent = 0;
                        paused_until = Some(Instant::now() + MAX_PAUSE);
                    }
                }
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
