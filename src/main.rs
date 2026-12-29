//! Termloop deliberately has no non-loopback bind or remotely supplied argv.
#[cfg(not(target_os = "linux"))]
compile_error!("Termloop currently requires Linux with pidfd_open and CLOSE_RANGE_CLOEXEC (5.11+)");

mod http;
mod protocol;
mod pty;
mod session;

use std::{ffi::OsString, io, net::Ipv4Addr, path::Path, process::ExitCode};
use tokio::{
    net::TcpListener,
    signal::unix::{SignalKind, signal},
};

const USAGE: &str = "Usage: termloop [--port PORT] -- /absolute/program [args...]
Read-only local PTY viewer, always 127.0.0.1. Default port 7681, 0 for automatic.
Each connection runs a new copy. Only use a trusted, non-interactive program.";

struct Options {
    port: u16,
    argv: Vec<OsString>,
}

fn parse(args: impl Iterator<Item = OsString>) -> Result<Options, &'static str> {
    let mut args = args.peekable();
    let port = if args.next_if(|s| s == "--port").is_some() {
        args.next()
            .and_then(|s| s.to_str()?.parse().ok())
            .ok_or("invalid port")?
    } else {
        7681
    };
    if args.next_if(|s| s == "--").is_none() {
        return Err("expected -- before the local program");
    }
    let argv: Vec<_> = args.collect();
    if argv.first().is_none_or(|s| !Path::new(s).is_absolute()) {
        return Err("an absolute program path is required");
    }
    Ok(Options { port, argv })
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> io::Result<ExitCode> {
    let mut args = std::env::args_os().skip(1).peekable();
    if args.peek().is_some_and(|s| s == "--help" || s == "-h") {
        println!("{USAGE}");
        return Ok(ExitCode::SUCCESS);
    }
    let options = match parse(args) {
        Ok(options) => options,
        Err(reason) => {
            eprintln!("{reason}\n{USAGE}");
            return Ok(ExitCode::from(2));
        }
    };
    // SAFETY: reset the process-local disposition before creating any children.
    // An inherited SIG_IGN would let Linux recycle a leader PID before wait().
    unsafe {
        use nix::sys::signal::{SigHandler, Signal, signal};
        signal(Signal::SIGCHLD, SigHandler::SigDfl)?;
    }
    // Adopt orphaned group members for waitpid. This is per process.
    nix::sys::prctl::set_child_subreaper(true)?;
    let mut term = signal(SignalKind::terminate())?;
    let mut intr = signal(SignalKind::interrupt())?;
    let mut hup = signal(SignalKind::hangup())?;
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, options.port)).await?;
    let app = http::app(listener.local_addr()?, options.argv);
    println!("http://{}/", listener.local_addr()?);
    // Runtime shutdown drops outstanding sessions, including their PTY guards.
    tokio::select! {
        result = http::serve(listener, app) => result?,
        _ = term.recv() => {},
        _ = intr.recv() => {},
        _ = hup.recv() => {},
    }
    Ok(ExitCode::SUCCESS)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn options(argv: &[&str]) -> Result<Options, &'static str> {
        parse(argv.iter().map(OsString::from))
    }

    #[test]
    fn local_arguments_stay_literal() {
        let args = options(&["--", "/usr/bin/printf", "%s", "a b", "$HOME"]).unwrap();
        assert_eq!(args.port, 7681);
        assert_eq!(args.argv, ["/usr/bin/printf", "%s", "a b", "$HOME"]);
        assert_eq!(
            options(&["--port", "0", "--", "/bin/true"]).unwrap().port,
            0
        );
    }

    #[test]
    fn no_public_bind_or_interactive_mode() {
        for bad in [
            &[][..],
            &["--"],
            &["--", "relative"],
            &["--port", "65536", "--", "/bin/true"],
            &["--bind", "0.0.0.0", "--", "/bin/true"],
            &["-W", "--", "/bin/true"],
            &["--writable", "--", "/bin/true"],
            &["--url-arg", "--", "/bin/true"],
        ] {
            assert!(options(bad).is_err());
        }
    }
}
