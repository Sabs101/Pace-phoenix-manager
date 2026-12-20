"""The SSH connection to PACE: signing in, running commands, moving files.

Nothing here saves a password or Duo code. They are used once, to sign in.
"""
import contextlib
import shlex
import socket
import threading
import time
from pathlib import Path

import paramiko

DEFAULT_HOST = "login-phoenix.pace.gatech.edu"


class PaceError(Exception):
    """A problem worth showing to the person, in plain words.

    title says what happened, help says what to do, code lets the screens react.
    """

    def __init__(self, title, help="", code="error", detail=""):
        super().__init__(title)
        self.title, self.help, self.code, self.detail = title, help, code, detail

    def as_dict(self):
        return {"title": self.title, "help": self.help, "code": self.code, "detail": self.detail}


class _RememberFirstKey(paramiko.MissingHostKeyPolicy):
    """Remember a server's identity the first time, so a different one is noticed later."""

    def __init__(self, path):
        self.path = path

    def missing_host_key(self, client, hostname, key):
        client.get_host_keys().add(hostname, key.get_name(), key)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        client.save_host_keys(str(self.path))


def _close_if_stuck(channel, action, seconds=15):
    """Paramiko's channel requests ignore socket timeouts, so close the channel instead."""
    timer = threading.Timer(seconds, channel.close)
    timer.daemon = True
    timer.start()
    try:
        return action()
    finally:
        timer.cancel()


class Cluster:
    def __init__(self, username, host=DEFAULT_HOST, port=22, known_hosts=None):
        self.username = username.strip()
        self.host, self.port = host.strip() or DEFAULT_HOST, int(port)
        self.known_hosts = Path(known_hosts or Path.home() / ".pace-app" / "known_hosts")
        self.client = None
        self.scratch = ""

    # ---- signing in -------------------------------------------------------
    def check_reachable(self, seconds=6):
        try:
            socket.create_connection((self.host, self.port), timeout=seconds).close()
        except OSError as exc:
            raise PaceError(
                "Can't reach PACE",
                "Turn on the Georgia Tech VPN (GlobalProtect), wait until it says Connected, then try again. "
                "On campus you don't need the VPN; check your Wi-Fi instead.",
                code="unreachable", detail=str(exc)) from exc

    def connect(self, password, duo="push"):
        """duo is "push" for a phone prompt, or the code from the Duo app."""
        self.check_reachable()
        client = paramiko.SSHClient()
        if self.known_hosts.is_file():
            client.load_host_keys(str(self.known_hosts))
        client.set_missing_host_key_policy(_RememberFirstKey(self.known_hosts))
        factor = "1" if duo == "push" else duo.strip().replace(" ", "")
        began = time.monotonic()
        try:
            client.connect(self.host, port=self.port, username=self.username, password=f"{password},{factor}",
                           timeout=15, banner_timeout=30, auth_timeout=120, look_for_keys=False, allow_agent=False)
        except paramiko.BadHostKeyException as exc:
            raise PaceError(
                "PACE's server identity has changed",
                "This happens when PACE replaces its login servers, but it can also mean something is pretending to be "
                "PACE. Check pace.gatech.edu for a maintenance notice before you trust the new identity.",
                code="host_changed", detail=f"New identity: {exc.key.fingerprint}") from exc
        except paramiko.AuthenticationException as exc:
            # PACE gives one answer for everything. A wrong password is refused at once; an ignored prompt takes much longer.
            if duo == "push" and time.monotonic() - began > 25:
                raise PaceError("The Duo prompt wasn't approved in time",
                                "Have your phone ready, then sign in again to get a new prompt. You can also type a code from the Duo app.",
                                code="duo", detail=str(exc)) from exc
            raise PaceError(
                "PACE didn't accept the sign-in",
                "Check your username and password" + (", and that you approved the Duo prompt. " if duo == "push" else ", and use a fresh Duo code. ") +
                "New to PACE? You need a PACE account first; ask your team lead.", code="auth", detail=str(exc)) from exc
        except (paramiko.SSHException, OSError, EOFError) as exc:
            raise PaceError("The connection to PACE dropped while signing in", "Wait a moment and try again.",
                            code="dropped", detail=str(exc)) from exc
        client.get_transport().set_keepalive(30)
        self.client = client
        self.scratch = self._find_scratch()
        return self

    def forget_identity(self):
        """Trust a changed server: drop the remembered identity so the next sign-in records the new one."""
        if self.known_hosts.is_file():
            keys = paramiko.HostKeys(str(self.known_hosts))
            name = self.host if self.port == 22 else f"[{self.host}]:{self.port}"
            if name in keys:
                del keys[name]
                keys.save(str(self.known_hosts))

    @property
    def connected(self):
        t = self.client.get_transport() if self.client else None
        return bool(t and t.is_active())

    def close(self):
        if self.client:
            self.client.close()
        self.client = None

    def _transport(self):
        if not self.connected:
            raise PaceError("You've been signed out of PACE",
                            "The connection closed, often because the laptop slept or the VPN dropped. "
                            "Your runs are still going. Sign in again to see them.", code="signed_out")
        return self.client.get_transport()

    # ---- commands ---------------------------------------------------------
    def run(self, command, timeout=60):
        """Run a command in a login shell. Returns (output, errors, exit status)."""
        # A missing PACE home folder breaks Slurm and STAR-CCM+, so fall back to scratch.
        fallback = shlex.quote(self.scratch or "/tmp")
        wrapped = "bash -lc " + shlex.quote(f'[ -d "$HOME" ] || export HOME={fallback}; {command}')
        channel = self._transport().open_session(timeout=15)
        channel.settimeout(15)
        out, err = bytearray(), bytearray()
        try:
            _close_if_stuck(channel, lambda: channel.exec_command(wrapped))
            deadline = time.monotonic() + timeout
            while True:
                idle = True
                if channel.recv_ready():
                    out.extend(channel.recv(65536)); idle = False
                if channel.recv_stderr_ready():
                    err.extend(channel.recv_stderr(65536)); idle = False
                if idle and channel.exit_status_ready():
                    break
                if time.monotonic() > deadline:
                    raise PaceError("PACE is taking too long to answer", "Try again in a minute.", code="timeout")
                if idle:
                    time.sleep(0.02)
            status = channel.recv_exit_status()
        finally:
            channel.close()
        errors = "\n".join(l for l in err.decode("utf-8", "replace").splitlines()
                           if not l.startswith("Could not chdir to home directory"))
        return out.decode("utf-8", "replace"), errors, status

    def _find_scratch(self):
        out, _, _ = self.run('p=$(readlink -f "$HOME/scratch" 2>/dev/null); '
                             '[ -d "$p" ] || p=$(ls -d /storage/scratch1/*/"$USER" 2>/dev/null | head -n 1); echo "$p"')
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        if not lines or not lines[-1].startswith("/"):
            raise PaceError("Couldn't find your scratch folder on PACE",
                            "Your PACE account may still be getting set up. Email pace-support@oit.gatech.edu.",
                            code="no_scratch")
        return lines[-1]

    # ---- files ------------------------------------------------------------
    @contextlib.contextmanager
    def sftp(self, timeout=60):
        channel = self._transport().open_session(timeout=15)
        channel.settimeout(timeout)
        try:
            _close_if_stuck(channel, lambda: channel.invoke_subsystem("sftp"))
            client = paramiko.SFTPClient(channel)
        except Exception:
            channel.close()
            raise
        try:
            yield client
        finally:
            client.close()

    def path(self, relative=""):
        """A path inside the person's scratch folder. Anything that climbs out of it is refused."""
        parts = [p for p in str(relative).replace("\\", "/").split("/") if p not in ("", ".")]
        if ".." in parts:
            raise PaceError("That folder is outside your scratch space", code="bad_path")
        return "/".join([self.scratch.rstrip("/")] + parts)


def exists(sftp, path):
    try:
        sftp.stat(path)
        return True
    except IOError:
        return False


def read_text(sftp, path, last=None):
    """A whole text file, or only its last `last` bytes."""
    with sftp.open(path, "rb") as f:
        if last:
            size = f.stat().st_size
            f.seek(max(0, size - last))
        return f.read().decode("utf-8", "replace").replace("\r\n", "\n")


def write_text(sftp, path, text):
    with sftp.open(path, "wb") as f:
        f.write(text.replace("\r\n", "\n").encode("utf-8"))
