//! This test never opens a TCP listener. Both ends live in the test process.
use super::*;
use axum::{Router, extract::WebSocketUpgrade, routing::get};
use futures_util::StreamExt;
use hyper_util::{rt::TokioIo, service::TowerToHyperService};
use tokio_tungstenite::{client_async, tungstenite::Message as Frame};

#[tokio::test]
#[ignore = "explicit isolated PTY input test, in-memory WebSocket only"]
async fn isolated_input() {
    let app = Router::new().route(
        "/ws",
        get(|ws: WebSocketUpgrade| async {
            ws.on_upgrade(|mut ws| async move {
                let argv = [
                    "/usr/bin/python3",
                    "-I",
                    "-S",
                    "-c",
                    "print('REPLY-' + input().upper())",
                ]
                .map(std::ffi::OsString::from);
                let pty = Pty::spawn(&argv, 80, 24).unwrap();
                let result = relay(&mut ws, &pty, false, true).await;
                assert!(pty.finish().unwrap().success());
                result.unwrap();
                ws.send(Message::Close(None)).await.unwrap();
            })
        }),
    );
    let (client, server) = tokio::io::duplex(16384);
    let http = tokio::spawn(
        hyper::server::conn::http1::Builder::new()
            .serve_connection(TokioIo::new(server), TowerToHyperService::new(app))
            .with_upgrades(),
    );
    timeout(Duration::from_secs(5), async {
        let (mut socket, _) = client_async("ws://127.0.0.1/ws", client).await.unwrap();
        socket
            .send(Frame::binary(b"0probe\n".to_vec()))
            .await
            .unwrap();
        let mut output = Vec::new();
        loop {
            match socket.next().await.unwrap().unwrap() {
                Frame::Binary(data) if data.starts_with(b"0") => {
                    output.extend_from_slice(&data[1..])
                }
                Frame::Close(_) => break,
                _ => {}
            }
        }
        assert!(output.ends_with(b"REPLY-PROBE\r\n"));
        http.await.unwrap().unwrap();
    })
    .await
    .unwrap();
}
