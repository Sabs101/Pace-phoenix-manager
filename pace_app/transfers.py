"""Copies results from PACE to a folder on the laptop, in the background.

Solved simulations are several GB, so a copy that stops part way (the VPN drops,
the laptop sleeps) keeps what it has and carries on from there next time.
"""
import os
import hashlib
import json
import shutil
import re
import stat
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from .cluster import PaceError
from . import results

BLOCK = 1024 * 1024
PREFETCH_REQUESTS = 24
ACTIVE_STATES = {"copying", "stopping"}


def bounded_prefetch(source, size):
    """Older Paramiko versions lack bounded prefetch. Read normally on those."""
    try:
        source.prefetch(size, max_concurrent_requests=PREFETCH_REQUESTS)
    except TypeError:
        pass


def pick_folder(start=""):
    """Open the computer's own "choose a folder" window. Returns "" if it was cancelled."""
    code = ("import sys, tkinter; from tkinter import filedialog; r = tkinter.Tk(); r.withdraw(); "
            "r.attributes('-topmost', True); "
            "print(filedialog.askdirectory(parent=r, title='Choose where to save the results', "
            "initialdir=sys.argv[1] or None, mustexist=True))")
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    result = subprocess.run([sys.executable, "-c", code, start], capture_output=True, text=True, encoding="utf-8", env=env, **flags)
    if result.returncode != 0:
        raise PaceError("Couldn't open the folder window", "Type the folder's path instead.", code="no_picker", detail=result.stderr[-300:])
    return result.stdout.strip()


def safe_name(name):
    """A folder or file name that Windows, Mac and Linux all accept."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name).strip(" .") or "run"
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", cleaned.split(".")[0], re.I):
        cleaned = "_" + cleaned
    return cleaned


def destination_stamp(path):
    """Identify an actual directory, not a symlink to somebody else's results."""
    info = path.lstat()
    # Refuse junctions and symlinks, but not other reparse tags used by
    # ordinary synchronized folders (e.g. OneDrive).
    tag = getattr(info, "st_reparse_tag", 0)
    if not stat.S_ISDIR(info.st_mode) or tag in (0xA0000003, 0xA000000C):
        return None
    birth = getattr(info, "st_birthtime", info.st_ctime if os.name == "nt" else None)
    return [info.st_dev, info.st_ino, birth]


def destination_matches(path, stamp):
    try:
        return stamp is not None and destination_stamp(path) == stamp
    except OSError:
        return False


def reserve_destination(parent, title, identity, claims):
    """Return the existing owned directory or atomically make a fresh one.

    Keep the ownership receipt in app data, never in the results directory.
    No older/unowned directory is adopted, even if its name matches exactly.
    """
    parent = parent.resolve()
    key = hashlib.sha256(json.dumps({"parent": os.path.normcase(str(parent)), "run": identity},
                                    sort_keys=True).encode("utf-8")).hexdigest()
    claims.mkdir(parents=True, exist_ok=True)
    record = claims / (key + ".json")
    try:
        prior = json.loads(record.read_text(encoding="utf-8"))
        leaf = prior["leaf"]
        if isinstance(leaf, str) and safe_name(leaf) == leaf and leaf == Path(leaf).name:
            target = parent / leaf
            if destination_matches(target, prior["stamp"]):
                return target, prior["stamp"]
    except (OSError, ValueError, TypeError, KeyError):
        pass

    stem = safe_name(title)
    n = 1
    while True:
        target = parent / (stem if n == 1 else f"{stem}_{n}")
        try:
            # The directory creation itself is exclusive, even if another
            # app instance or an external program is creating a folder.
            target.mkdir()
            break
        except FileExistsError:
            n += 1
    temp = record.with_name(record.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        stamp = destination_stamp(target)
        if stamp is None:
            raise PaceError("The download folder has changed", "Choose a new folder.", code="changed")
        temp.write_text(json.dumps({"leaf": target.name, "stamp": stamp}), encoding="utf-8")
        os.replace(temp, record)
    except BaseException:
        temp.unlink(missing_ok=True)
        try:
            target.rmdir()  # only the empty directory we just made
        except OSError:
            pass
        raise
    return target, stamp


def local_plot_name(name):
    info = results.describe(name)
    folders = [f"{c['parameter']}_{c['value']}" for c in info["condition"]]
    return "/".join(["plots", *folders, safe_name(info["short"])])


def wanted_files(sftp, folder, cases, include):
    """[(path on PACE, path under the chosen folder, size)] for selected results."""
    patterns = {"solved": r".*_(solved|meshed|beta)\.sim|beta_\d.*\.sim",
                "plots": r".*\.png", "numbers": r"(reports|params)\.out|stage_\d+_reports\.out|beta_results\.csv",
                "logs": r"(starccm_.*\.log|slurm-.*\.out)"}
    matches = [(k, re.compile(patterns[k], re.I)) for k in dict.fromkeys(include) if k in patterns]
    found = []
    for number in cases:
        base = f"{folder}/case_{int(number)}"
        try:
            entries = sftp.listdir_attr(base)
        except FileNotFoundError:
            continue
        used = set()
        for entry in sorted(entries, key=lambda a: (a.filename.casefold(), a.filename)):
            name = entry.filename
            if (not stat.S_ISREG(entry.st_mode) or entry.st_size <= 0 or name.startswith("saving_")
                    or "/" in name or "\\" in name):
                continue
            kind = next((k for k, pattern in matches if pattern.fullmatch(name)), None)
            if not kind or (kind == "plots" and not results.valid_name(name)):
                continue
            relative = local_plot_name(name) if kind == "plots" else safe_name(name)
            if kind in ("numbers", "logs"):
                relative = f"{'results' if kind == 'numbers' else 'logs'}/{relative}"
            # Windows is case insensitive. Names may collide after stripping a
            # monitor suffix or trailing zeros. Keep both, deterministically.
            candidate = relative
            stem, ext = os.path.splitext(relative)
            n = 2
            while candidate.casefold() in used:
                candidate = f"{stem}_{n}{ext}"
                n += 1
            used.add(candidate.casefold())
            found.append((f"{base}/{name}", f"case_{int(number)}/{candidate}", entry.st_size))
    return sorted(found, key=lambda f: (f[1].lower().endswith(".sim"), f[1]))


class Transfer:
    def __init__(self, cluster, title, files, destination, run="", cases=(), on_finish=None, of=0, metadata_dir=None, *, destination_stamp=None):
        self.id = uuid.uuid4().hex[:10]
        self.cluster, self.title, self.files = cluster, title, files
        self.destination = Path(destination)
        self.destination_stamp = destination_stamp
        self.metadata_dir = Path(metadata_dir) if metadata_dir is not None else Path.home() / ".pace-app" / "transfer-metadata"
        self.run, self.cases, self.on_finish = run, list(cases), on_finish
        self.of, self.dropped = of, False
        self.total = sum(size for _, _, size in files)
        self.done, self.state, self.error = 0, "copying", ""
        self.current = ""
        self._cancel = threading.Event()
        self._lock = threading.RLock()
        self._channel = None
        self._samples = [(time.monotonic(), 0)]
        self._fresh = 0
        self.thread = threading.Thread(target=self._work, daemon=True)

    @property
    def active(self):
        return self.state in ACTIVE_STATES

    def start(self):
        self.thread.start()
        return self

    def cancel(self):
        # Close only this SFTP channel, never the shared SSH connection. This
        # interrupts a blocked read and any outstanding prefetch requests.
        with self._lock:
            if self.state != "copying":
                return
            self._cancel.set()
            self.state = "stopping"
            channel = self._channel
        if channel is not None:
            threading.Thread(target=channel.close, daemon=True).start()

    def _check_cancel(self):
        if self._cancel.is_set():
            raise InterruptedError("save stopped")

    def _work(self):
        try:
            self._check_cancel()
            if self.destination_stamp is not None and not destination_matches(self.destination, self.destination_stamp):
                raise PaceError("The download folder has moved or changed", "Start a new save to a folder you choose.", code="changed")
            with self.cluster.sftp(timeout=30, fresh=True) as sftp:
                with self._lock:
                    self._channel = sftp.get_channel()
                    self._check_cancel()
                for remote, local, size in self.files:
                    self._check_cancel()
                    self.current = local.rsplit("/", 1)[-1]
                    self._copy(sftp, remote, self.destination / local, size)
            with self._lock:
                self._check_cancel()
                if self.on_finish:
                    self.on_finish(self)
                self.state, self.current = "finished", ""
        except Exception as exc:
            with self._lock:
                if self._cancel.is_set():
                    self.state, self.error, self.dropped = "cancelled", "", False
                elif isinstance(exc, PaceError):
                    self.state, self.error, self.dropped = "failed", exc.title + (". " + exc.help if exc.help else ""), exc.code == "signed_out"
                elif isinstance(exc, OSError) and exc.errno == 28:
                    self.state, self.error, self.dropped = "failed", "There isn't enough space in that folder", False
                elif isinstance(exc, OSError) and exc.errno in (13, 30):
                    self.state, self.error, self.dropped = "failed", "Cannot write to the chosen folder", False
                else:
                    self.state, self.dropped, self.error = "failed", True, "The transfer was interrupted. Partial files are kept."
        finally:
            with self._lock:
                self._channel = None

    def _identity(self, sftp, remote, size):
        a = sftp.stat(remote)
        if a.st_size != size:
            raise PaceError("The file on PACE changed", "Start a new save to download the current file.", code="changed")
        return {"host": self.cluster.host, "user": self.cluster.username,
                "port": self.cluster.port, "remote": remote, "size": size, "mtime": a.st_mtime}

    @staticmethod
    def _read_meta(path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write_meta(path, identity):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(identity), encoding="utf-8")
        os.replace(tmp, path)

    def _verify_prefix(self, sftp, remote, target, have):
        # Legacy partials do not contain source metadata. Verify their entire
        # prefix rather than appending bytes from an unrelated simulation.
        if not have:
            return True
        with sftp.open(remote, "rb") as source, target.open("rb") as local:
            bounded_prefetch(source, have)
            left = have
            while left:
                self._check_cancel()
                n = min(BLOCK, left)
                block = source.read(n)
                self._check_cancel()
                if len(block) != n or block != local.read(n):
                    return False
                left -= n
        return True

    def _copy(self, sftp, remote, target, size):
        self._check_cancel()
        target.parent.mkdir(parents=True, exist_ok=True)
        identity = self._identity(sftp, remote, size)
        part = target.with_name(target.name + ".part")
        # Tracking belongs to the app, not the user's result folders.
        key = hashlib.sha256(os.path.normcase(str(target.resolve())).encode("utf-8")).hexdigest()
        meta = self.metadata_dir / (key + ".json")
        pmeta = self.metadata_dir / (key + ".partial.json")
        legacy_meta = target.with_name(target.name + ".pace-source.json")
        legacy_pmeta = part.with_name(part.name + ".json")
        previous = self._read_meta(meta) or self._read_meta(legacy_meta)
        if target.is_file() and target.stat().st_size == size and (
                previous == identity or (previous is None and self._verify_prefix(sftp, remote, target, size))):
            self._check_cancel()
            self._write_meta(meta, identity)
            with self._lock:
                self.done += size
            return
        have = part.stat().st_size if part.is_file() else 0
        prior = self._read_meta(pmeta) or self._read_meta(legacy_pmeta)
        if have > size or (have and prior != identity and
                            (prior is not None or not self._verify_prefix(sftp, remote, part, have))):
            # Keep a previous completed result intact; only reset an incompatible partial.
            self._check_cancel()
            part.unlink()
            have = 0
        if size - have > shutil.disk_usage(target.parent).free:
            raise OSError(28, "not enough disk space")
        self._write_meta(pmeta, identity)
        with self._lock:
            self.done += have
        with sftp.open(remote, "rb") as source, open(part, "ab") as out:
            source.seek(have)
            if have < size:
                bounded_prefetch(source, size)
            while have < size:
                self._check_cancel()
                block = source.read(min(BLOCK, size - have))
                self._check_cancel()
                if not block:
                    raise OSError("the file on PACE ended early")
                # Do not start a write after Stop has been accepted.
                with self._lock:
                    self._check_cancel()
                    out.write(block)
                    have += len(block)
                    self.done += len(block)
                    self._fresh += len(block)
                    now = time.monotonic()
                    if now - self._samples[-1][0] > 0.5:
                        self._samples = (self._samples + [(now, self._fresh)])[-20:]
        if self._identity(sftp, remote, size) != identity or part.stat().st_size != size:
            raise PaceError("The file on PACE changed", "Start a new save to download the current file.", code="changed")
        with self._lock:
            self._check_cancel()
            os.replace(part, target)
            self._write_meta(meta, identity)
            pmeta.unlink(missing_ok=True)

    def as_dict(self):
        with self._lock:
            now = time.monotonic()
            t0, b0 = self._samples[0]
            speed = (self._fresh - b0) / max(now - t0, 0.001) if self.state == "copying" else 0
            # An old sample must not make a stalled transfer look fast.
            if now - self._samples[-1][0] > 5:
                speed = 0
            left = (self.total - self.done) / speed if speed > 0 else None
            return {"id": self.id, "title": self.title, "state": self.state, "error": self.error, "file": self.current,
                    "done": self.done, "total": self.total, "speed": speed, "seconds_left": left,
                    "folder": str(self.destination), "files": len(self.files),
                    "run": self.run, "cases": self.cases, "solved": bool(self.cases), "of": self.of, "dropped": self.dropped}
