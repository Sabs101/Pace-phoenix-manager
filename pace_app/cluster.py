"""The SSH connection to PACE: signing in, running commands, moving files.

Nothing here saves a password. It is used once, to sign in.
"""
import contextlib
import re
import shlex
import socket
import threading
import time
from pathlib import Path

import paramiko

DEFAULT_HOST = "login-phoenix.pace.gatech.edu"
# PACE asks for the password alone; Duo is not part of it. The old app told people to type "password,1".
OLD_APP_SUFFIX = re.compile(r",\s*(\d{1,2}|\d{6,}|push|phone|sms)\s*$", re.IGNORECASE)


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
        self.scratch = self._search_path = ""
        self._idle, self._idle_lock = [], threading.Lock()      # file channels ready to be used again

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

    def connect(self, password):
        """Sign in with the GT password. PACE has no Duo step: the VPN already asked for Duo."""
        self.check_reachable()
        client = paramiko.SSHClient()
        if self.known_hosts.is_file():
            client.load_host_keys(str(self.known_hosts))
        client.set_missing_host_key_policy(_RememberFirstKey(self.known_hosts))
        try:
            client.connect(self.host, port=self.port, username=self.username, password=password,
                           timeout=15, banner_timeout=30, auth_timeout=30, look_for_keys=False, allow_agent=False)
        except paramiko.BadHostKeyException as exc:
            raise PaceError(
                "PACE's server identity has changed",
                "This happens when PACE replaces its login servers, but it can also mean something is pretending to be "
                "PACE. Check pace.gatech.edu for a maintenance notice before you trust the new identity.",
                code="host_changed", detail=f"New identity: {exc.key.fingerprint}") from exc
        except paramiko.AuthenticationException as exc:
            if OLD_APP_SUFFIX.search(password):
                raise PaceError("PACE didn't accept the sign-in",
                                "Your password ends in a comma part, like “,1”. PACE wants only your password, "
                                "so leave that off.", code="auth", detail=str(exc)) from exc
            raise PaceError(
                "PACE didn't accept the sign-in",
                "Check your username and password: the same ones you use for other GT sites. "
                "New to PACE? You need a PACE account first; ask your team lead.", code="auth", detail=str(exc)) from exc
        except (paramiko.SSHException, OSError, EOFError) as exc:
            raise PaceError("The connection to PACE dropped while signing in", "Wait a moment and try again.",
                            code="dropped", detail=str(exc)) from exc
        client.get_transport().set_keepalive(30)
        self.client = client
        try:
            self.scratch = self._find_scratch()
        except Exception:
            self.close()                                         # signed in, but there's nowhere to work
            raise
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
        with self._idle_lock:
            self._idle.clear()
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
    def run(self, command, timeout=60, quick=False):
        """Run a command in a login shell. Returns (output, errors, exit status).

        Starting a login shell loads PACE's whole environment, which is slow. quick=True uses a plain
        shell with the search path remembered from signing in: enough for Python and the queue commands."""
        # A missing PACE home folder breaks Slurm and STAR-CCM+, so fall back to scratch.
        fallback = shlex.quote(self.scratch or "/tmp")
        plain = quick and self._search_path
        shell, setup = ("bash -c ", f"export PATH={shlex.quote(self._search_path)}; ") if plain else ("bash -lc ", "")
        wrapped = shell + shlex.quote(setup + f'[ -d "$HOME" ] || export HOME={fallback}; {command}')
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
            # The last output and the exit status can arrive together, after the reads above.
            while channel.recv_ready():
                out.extend(channel.recv(65536))
            while channel.recv_stderr_ready():
                err.extend(channel.recv_stderr(65536))
            status = channel.recv_exit_status()
        finally:
            channel.close()
        errors = "\n".join(l for l in err.decode("utf-8", "replace").splitlines()
                           if not l.startswith("Could not chdir to home directory"))
        return out.decode("utf-8", "replace"), errors, status

    def _find_scratch(self):
        out, _, _ = self.run('[ -d "$HOME" ] || echo "no home: $HOME"; p=$(readlink -f "$HOME/scratch" 2>/dev/null); '
                             'echo "search path: $PATH"; [ -d "$p" ] || p=$(ls -d /storage/scratch1/*/"$USER" 2>/dev/null | head -n 1); echo "$p"')
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        self._search_path = next((l[13:] for l in lines if l.startswith("search path: ")), "")
        lines = [l for l in lines if not l.startswith("search path: ")]
        if not lines or not lines[-1].startswith("/"):
            home = next((l[len("no home: "):] for l in lines if l.startswith("no home: ")), "")
            if home:
                raise PaceError("Your PACE account isn't fully set up yet",
                                "PACE let you sign in, but your home folder doesn't exist, so there's nowhere to put runs. "
                                "Email pace-support@oit.gatech.edu with your GT username and ask them to finish setting up "
                                "your account.", code="no_scratch", detail=f"Missing folder: {home}")
            raise PaceError("Couldn't find your scratch folder on PACE",
                            "Your PACE account may still be getting set up. Email pace-support@oit.gatech.edu.",
                            code="no_scratch")
        return lines[-1]

    # ---- files ------------------------------------------------------------
    @contextlib.contextmanager
    def sftp(self, timeout=60, fresh=False):
        """A file channel. Short reads share a few open channels, because opening one costs several
        round trips and a new process on PACE. fresh=True is for streams that may be cut off part way."""
        transport, client = self._transport(), None
        while not fresh and client is None:
            with self._idle_lock:
                if not self._idle:
                    break
                owner, client = self._idle.pop()
            if owner is not transport or client.get_channel().closed:
                client.close()
                client = None
        if client is None:
            channel = transport.open_session(timeout=15)
            try:
                _close_if_stuck(channel, lambda: channel.invoke_subsystem("sftp"))
                client = paramiko.SFTPClient(channel)
            except Exception:
                channel.close()
                raise
        client.get_channel().settimeout(timeout)
        reusable = False
        try:
            yield client
            reusable = not fresh
        except (PaceError, FileNotFoundError):                   # an ordinary answer; the channel is fine
            reusable = not fresh
            raise
        finally:
            with self._idle_lock:
                keep = reusable and self.client is not None and len(self._idle) < 3 and not client.get_channel().closed
                if keep:
                    self._idle.append((transport, client))
            if not keep:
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
