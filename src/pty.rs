use std::{
    ffi::OsString,
    io::{self, Read},
    os::{
        fd::{AsRawFd, FromRawFd, OwnedFd},
        unix::process::CommandExt,
    },
    process::{Child, Command, ExitStatus},
};

use nix::{
    errno::Errno,
    fcntl::{OFlag, open},
    pty::{PtyMaster, grantpt, posix_openpt, ptsname_r, unlockpt},
    sys::{
        signal::{Signal, killpg},
        stat::Mode,
    },
    unistd::Pid,
};
use tokio::{
    io::unix::AsyncFd,
    signal::unix::{SignalKind, signal},
};

pub struct Pty {
    master: AsyncFd<PtyMaster>,
    pidfd: AsyncFd<OwnedFd>,
    group: Group,
}

impl Pty {
    pub fn spawn(argv: &[OsString], cols: u16, rows: u16) -> io::Result<Self> {
        let flags = OFlag::O_RDWR | OFlag::O_NOCTTY | OFlag::O_CLOEXEC;
        let master = posix_openpt(flags | OFlag::O_NONBLOCK)?;
        grantpt(&master)?;
        unlockpt(&master)?;
        let slave = open(ptsname_r(&master)?.as_str(), flags, Mode::empty())?;
        // SAFETY: PtyMaster owns a stable FD, only borrowed until deregistration.
        let master = unsafe { AsyncFd::register(master)? };
        set_size(master.get_ref(), cols, rows)?;

        let mut cmd = Command::new(&argv[0]);
        cmd.args(&argv[1..])
            .env_clear()
            .env("TERM", "xterm-256color")
            .env("PATH", "/usr/bin:/bin")
            .env("LANG", "C.UTF-8")
            .stdin(slave.try_clone()?)
            .stdout(slave.try_clone()?)
            .stderr(slave);
        // SAFETY: after fork use raw Linux syscalls and errno, without allocation.
        // Command has mapped the slave to 0, 1, 2. Preserve its exec error pipe
        // until exec while preventing inherited caller FDs from surviving exec.
        unsafe {
            cmd.pre_exec(|| {
                if libc::syscall(
                    libc::SYS_close_range,
                    3u32,
                    u32::MAX,
                    libc::CLOSE_RANGE_CLOEXEC,
                ) == -1
                    || libc::setsid() == -1
                    || libc::ioctl(0, libc::TIOCSCTTY, 0) == -1
                {
                    return Err(io::Error::last_os_error());
                }
                Ok(())
            });
        }
        let group = Group(Some(cmd.spawn()?));
        // A pidfd notifies us even if a grandchild keeps the slave open.
        // SAFETY: pidfd_open takes a pid and zero flags. A successful call
        // returns a new, owned FD that stays open while registered.
        let pidfd = unsafe {
            let fd = libc::syscall(libc::SYS_pidfd_open, group.id().as_raw(), 0u32);
            if fd < 0 {
                return Err(io::Error::last_os_error());
            }
            AsyncFd::register(OwnedFd::from_raw_fd(fd as i32))?
        };
        Ok(Self {
            master,
            pidfd,
            group,
        })
    }

    pub fn resize(&self, cols: u16, rows: u16) -> io::Result<()> {
        set_size(self.master.get_ref(), cols, rows)
    }

    pub async fn exited(&self) -> io::Result<()> {
        // Subscribe before scanning: an orphan may exit during startup, or
        // while this session is paused. SIGCHLD notifications may coalesce.
        let mut changes = signal(SignalKind::child())?;
        loop {
            self.group.reap_orphans()?;
            tokio::select! {
                ready = self.pidfd.readable() => {
                    let _ready = ready?;
                    break;
                }
                _ = changes.recv() => {}
            }
        }
        // Keep the leader waitable until we have signalled the whole group.
        self.group.kill();
        Ok(())
    }

    pub fn finish(mut self) -> io::Result<ExitStatus> {
        self.group.reap()
    }

    #[cfg(test)]
    pub async fn test_write(&self, data: &[u8]) -> io::Result<()> {
        use std::io::Write;
        let mut remaining = data;
        while !remaining.is_empty() {
            let mut ready = self.master.writable().await?;
            if let Ok(n) = ready.try_io(|fd| fd.get_ref().write(remaining)) {
                let n = n?;
                if n == 0 {
                    return Err(io::ErrorKind::WriteZero.into());
                }
                remaining = &remaining[n..];
            }
        }
        Ok(())
    }

    pub async fn read(&self, buf: &mut [u8]) -> io::Result<usize> {
        loop {
            let mut ready = self.master.readable().await?;
            match ready.try_io(|fd| fd.get_ref().read(buf)) {
                Ok(Err(e)) if e.raw_os_error() == Some(libc::EIO) => return Ok(0),
                Ok(Err(e)) if e.kind() == io::ErrorKind::Interrupted => continue,
                Ok(res) => return res,
                Err(_) => continue,
            }
        }
    }
}

fn set_size(master: &PtyMaster, cols: u16, rows: u16) -> io::Result<()> {
    let size = libc::winsize {
        ws_col: cols,
        ws_row: rows,
        ws_xpixel: 0,
        ws_ypixel: 0,
    };
    // SAFETY: master is live, and TIOCSWINSZ reads a single winsize.
    if unsafe { libc::ioctl(master.as_raw_fd(), libc::TIOCSWINSZ, &size) } == -1 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

// Dropping the group also covers a failed pidfd setup, task cancellation
// and runtime shutdown. Never signal a numeric group ID after reaping its leader.
struct Group(Option<Child>);

impl Group {
    fn id(&self) -> Pid {
        Pid::from_raw(self.0.as_ref().expect("live group").id() as i32)
    }

    fn kill(&self) {
        let _ = killpg(self.id(), Signal::SIGKILL);
    }

    fn reap_orphans(&self) -> io::Result<()> {
        let leader = self.id().as_raw() as u32;
        loop {
            let pid = wait_exit(libc::P_PGID, leader, libc::WNOWAIT | libc::WNOHANG)?;
            if pid == 0 || pid == leader {
                return Ok(());
            }
            // Only this guard waits on children from this process group.
            wait_exit(libc::P_PID, pid, libc::WNOHANG)?;
        }
    }

    fn reap(&mut self) -> io::Result<ExitStatus> {
        let pgid = self.id();
        self.kill();
        let status = self.0.take().expect("live group").wait()?;
        // Only this session's newly adopted descendants, never other sessions.
        loop {
            match wait_exit(libc::P_PGID, pgid.as_raw() as u32, 0) {
                Ok(_) => continue,
                Err(Errno::ECHILD) => return Ok(status),
                Err(e) => return Err(e.into()),
            }
        }
    }
}

// Only need si_pid, not the exit signal (which can be a real-time signal
// outside nix::Signal). A successful nonblocking poll returns zero if idle.
fn wait_exit(kind: libc::idtype_t, id: libc::id_t, flags: i32) -> nix::Result<u32> {
    // SAFETY: waitid writes a siginfo_t. Zero initialization keeps si_pid
    // defined even when WNOHANG reports no waitable child.
    unsafe {
        let mut info = std::mem::zeroed::<libc::siginfo_t>();
        loop {
            match Errno::result(libc::waitid(kind, id, &mut info, libc::WEXITED | flags)) {
                Ok(_) => return Ok(info.si_pid() as u32),
                Err(Errno::EINTR) => continue,
                Err(e) => return Err(e),
            }
        }
    }
}

impl Drop for Group {
    fn drop(&mut self) {
        if self.0.is_some() {
            let _ = self.reap();
        }
    }
}
