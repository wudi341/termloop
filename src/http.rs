use std::{collections::HashSet, ffi::OsString, io, net::SocketAddr, sync::Arc, time::Duration};

use axum::{
    Router,
    extract::{FromRequestParts, Request, State, WebSocketUpgrade},
    http::{HeaderMap, HeaderName, HeaderValue, Method, StatusCode, Version, header::*},
    response::{IntoResponse, Response},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use hyper::server::conn::http1;
use hyper_util::{rt::TokioIo, service::TowerToHyperService};
use nix::sys::socket::{setsockopt, sockopt::SndBuf};
use tokio::{net::TcpListener, sync::Semaphore, time::timeout};

const SESSIONS: usize = 4;
const HTTP_CONNECTIONS: usize = 32;
const MAX_INPUT: usize = 4096;
const LICENSES: &str = concat!(
    include_str!("../LICENSE"),
    "\n\nxterm.js\n",
    include_str!("../web/LICENSE.xterm"),
    "\n\n@xterm/addon-fit\n",
    include_str!("../web/LICENSE.fit"),
    "\n\nVS Code\n",
    include_str!("../web/LICENSE.vscode"),
    "\n\n",
    include_str!("../THIRD_PARTY.txt"),
    "\nStatic musl builds\n",
    include_str!("../licenses/musl-COPYRIGHT"),
);

pub struct Config {
    pub argv: Vec<OsString>,
    host: String,
    origin: String,
    csp: HeaderValue,
    sessions: Arc<Semaphore>,
}

pub fn app(addr: SocketAddr, argv: Vec<OsString>) -> Router {
    assert!(addr.ip().is_loopback());
    let host = if addr.port() == 80 {
        addr.ip().to_string()
    } else {
        addr.to_string()
    };
    let origin = format!("http://{host}");
    let csp = format!(
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; \
        img-src http://{host}/favicon.svg; connect-src ws://{host}; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )
    .parse()
    .expect("numeric loopback address");
    Router::new().fallback(handle).with_state(Arc::new(Config {
        argv,
        host,
        origin,
        csp,
        sessions: Arc::new(Semaphore::new(SESSIONS)),
    }))
}

pub async fn serve(listener: TcpListener, app: Router) -> io::Result<()> {
    let connections = Arc::new(Semaphore::new(HTTP_CONNECTIONS));
    loop {
        let slot = connections
            .clone()
            .acquire_owned()
            .await
            .expect("open semaphore");
        let (socket, peer) = match listener.accept().await {
            Ok(pair) => pair,
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::Interrupted | io::ErrorKind::ConnectionAborted
                ) =>
            {
                continue;
            }
            Err(e) => {
                eprintln!("accept failed: {e}");
                tokio::time::sleep(Duration::from_millis(250)).await;
                continue;
            }
        };
        if !peer.ip().is_loopback()
            || socket.set_nodelay(true).is_err()
            || setsockopt(&socket, SndBuf, &65536).is_err()
        {
            continue;
        }
        let service = TowerToHyperService::new(app.clone());
        tokio::spawn(async move {
            let _slot = slot;
            // One HTTP request per connection. An upgrade has its own session
            // permit and moves the socket out of this HTTP future.
            let conn = http1::Builder::new()
                .keep_alive(false)
                .max_headers(48)
                .max_buf_size(16384)
                .serve_connection(TokioIo::new(socket), service)
                .with_upgrades();
            let _ = timeout(Duration::from_secs(5), conn).await;
        });
    }
}

fn single(headers: &HeaderMap, name: HeaderName) -> Option<&str> {
    let mut values = headers.get_all(name).iter();
    let value = values.next()?.to_str().ok()?;
    values.next().is_none().then_some(value)
}

// RFC 6455 §4.1 requires nonempty, unique HTTP tokens. Negotiation
// remains case-sensitive, including when tty is not the first offer.
fn offers_tty(value: &str) -> bool {
    if value == "tty" {
        return true;
    }
    let mut offers = HashSet::new();
    for token in value.split(',').map(str::trim) {
        if HeaderName::from_bytes(token.as_bytes()).is_err() || !offers.insert(token) {
            return false;
        }
    }
    offers.contains("tty")
}

async fn handle(State(cfg): State<Arc<Config>>, req: Request) -> Response {
    let mut resp = match dispatch(cfg.clone(), req).await {
        Ok(resp) => resp,
        Err(status) => status.into_response(),
    };
    let headers = resp.headers_mut();
    headers.insert(CONTENT_SECURITY_POLICY, cfg.csp.clone());
    headers.insert(X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    headers.insert(X_FRAME_OPTIONS, HeaderValue::from_static("DENY"));
    headers.insert(REFERRER_POLICY, HeaderValue::from_static("no-referrer"));
    headers.insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    headers.insert(
        "cross-origin-resource-policy",
        HeaderValue::from_static("same-origin"),
    );
    resp
}

async fn dispatch(cfg: Arc<Config>, req: Request) -> Result<Response, StatusCode> {
    let (mut parts, _) = req.into_parts();
    let h = &parts.headers;
    if parts.method != Method::GET {
        return Err(StatusCode::METHOD_NOT_ALLOWED);
    }
    if parts.version != Version::HTTP_11
        || parts.uri.query().is_some()
        || parts.uri.authority().is_some()
        || h.contains_key(TRANSFER_ENCODING)
        || h.contains_key(CONTENT_LENGTH) && single(h, CONTENT_LENGTH) != Some("0")
    {
        return Err(StatusCode::BAD_REQUEST);
    }
    if single(h, HOST) != Some(&cfg.host)
        || (h.contains_key(ORIGIN) && single(h, ORIGIN) != Some(&cfg.origin))
        || (h.contains_key("sec-fetch-site")
            && !matches!(
                single(h, HeaderName::from_static("sec-fetch-site")),
                Some("none" | "same-origin")
            ))
    {
        return Err(StatusCode::FORBIDDEN);
    }

    let (mime, body) = match parts.uri.path() {
        "/" | "/index.html" => (
            "text/html; charset=utf-8",
            include_str!("../web/index.html"),
        ),
        "/app.js" => ("text/javascript", include_str!("../web/app.js")),
        "/style.css" => ("text/css", include_str!("../web/style.css")),
        "/xterm.css" => ("text/css", include_str!("../web/xterm.css")),
        "/xterm.js" => ("text/javascript", include_str!("../web/xterm.js")),
        "/fit.js" => ("text/javascript", include_str!("../web/fit.js")),
        "/licenses.txt" => ("text/plain; charset=utf-8", LICENSES),
        "/token" => ("application/json", r#"{"token":""}"#),
        "/favicon.svg" => ("image/svg+xml", include_str!("../web/favicon.svg")),
        "/favicon.ico" => return Ok(StatusCode::NO_CONTENT.into_response()),
        "/ws" => {
            if single(h, ORIGIN) != Some(&cfg.origin) {
                return Err(StatusCode::FORBIDDEN);
            }
            if !single(h, SEC_WEBSOCKET_PROTOCOL).is_some_and(offers_tty)
                || !single(h, CONNECTION).is_some_and(|s| {
                    s.split(',')
                        .any(|v| v.trim().eq_ignore_ascii_case("upgrade"))
                })
                || !single(h, SEC_WEBSOCKET_KEY).is_some_and(|s| {
                    s.len() == 24 && STANDARD.decode(s).is_ok_and(|v| v.len() == 16)
                })
                || single(h, SEC_WEBSOCKET_VERSION) != Some("13")
                || single(h, UPGRADE).is_none_or(|v| !v.eq_ignore_ascii_case("websocket"))
            {
                return Err(StatusCode::BAD_REQUEST);
            }
            let ws = WebSocketUpgrade::from_request_parts(&mut parts, &())
                .await
                .map_err(|_| StatusCode::BAD_REQUEST)?;
            let slot = cfg
                .sessions
                .clone()
                .try_acquire_owned()
                .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
            return Ok(ws
                .protocols(["tty"])
                .read_buffer_size(8192)
                .write_buffer_size(0)
                .max_write_buffer_size(32768)
                .max_message_size(MAX_INPUT)
                .max_frame_size(MAX_INPUT)
                .on_upgrade(move |socket| crate::session::run(socket, cfg, slot)));
        }
        _ => return Err(StatusCode::NOT_FOUND),
    };
    Ok(([(CONTENT_TYPE, mime)], body).into_response())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn subprotocol_tokens_are_unique_and_case_sensitive() {
        for valid in ["tty", "other, tty", "tty,TTY", "a.b,\ttty"] {
            assert!(offers_tty(valid));
        }
        for invalid in [
            "TTY",
            "tty,",
            "tty, tty",
            "a,tty,a",
            ",tty",
            "n one,tty",
            "x:y,tty",
        ] {
            assert!(!offers_tty(invalid));
        }
    }
}
