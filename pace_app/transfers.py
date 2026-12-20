"""Copies results from PACE to a folder on the laptop, in the background.

Solved simulations are several GB, so a copy that stops part way (the VPN drops,
the laptop sleeps) keeps what it has and carries on from there next time.
"""
import os
import re
import stat
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from .cluster import PaceError

BLOCK = 1024 * 1024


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
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name).strip(" .")
    return cleaned or "run"


def wanted_files(sftp, folder, cases, include):
    """[(path on PACE, path under the chosen folder, size)] for the parts the person ticked."""
    patterns = {"solved": r".*_(solved|meshed|beta)\.sim|beta_\d.*\.sim", "plots": r".*\.png",
                "numbers": r"(reports|params)\.out|beta_results\.csv", "logs": r"(starccm_.*\.log|slurm-.*\.out)"}
    match = re.compile("|".join(f"(?:{patterns[k]})" for k in include if k in patterns) or r"(?!)")
    found = []
    for number in cases:
        base = f"{folder}/case_{int(number)}"
        for entry in sftp.listdir_attr(base):
            if stat.S_ISREG(entry.st_mode) and match.fullmatch(entry.filename) and not entry.filename.startswith("saving_"):
                found.append((f"{base}/{entry.filename}", f"case_{int(number)}/{safe_name(entry.filename)}", entry.st_size))
    return found


class Transfer:
    def __init__(self, cluster, title, files, destination, run="", cases=(), on_finish=None, of=0):
        self.id = uuid.uuid4().hex[:10]
        self.cluster, self.title, self.files = cluster, title, files
        self.destination = Path(destination)
        self.run, self.cases, self.on_finish = run, list(cases), on_finish      # cases whose solved file is included
        self.of, self.dropped = of, False                       # how many cases the run has; whether the connection was lost
        self.total = sum(size for _, _, size in files)
        self.done, self.state, self.error = 0, "copying", ""
        self.current = ""
        self._cancel = threading.Event()
        self._samples = [(time.monotonic(), 0)]
        self._fresh = 0                     # bytes moved this time, not counting what was already here
        self.thread = threading.Thread(target=self._work, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def cancel(self):
        self._cancel.set()

    def _work(self):
        try:
            with self.cluster.sftp(timeout=120) as sftp:
                for remote, local, size in self.files:
                    self.current = local.rsplit("/", 1)[-1]
                    self._copy(sftp, remote, self.destination / local, size)
                    if self._cancel.is_set():
                        self.state = "cancelled"
                        return
            if self.on_finish:
                self.on_finish(self)
            self.state, self.current = "finished", ""
        except PaceError as exc:
            self.state, self.error, self.dropped = "failed", exc.title, exc.code == "signed_out"
        except OSError as exc:
            full = getattr(exc, "errno", 0) == 28
            self.state, self.dropped = "failed", not full
            self.error = "There isn't enough space in that folder" if full else "The connection dropped. What's copied so far is kept."
        except Exception:                                       # paramiko raises several unrelated types
            self.state, self.dropped, self.error = "failed", True, "The connection dropped. What's copied so far is kept."

    def _copy(self, sftp, remote, target, size):
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and target.stat().st_size == size:  # already saved earlier
            self.done += size
            return
        part = target.with_name(target.name + ".part")
        have = part.stat().st_size if part.is_file() else 0
        if have > size:
            part.unlink()
            have = 0
        self.done += have
        with sftp.open(remote, "rb") as source, open(part, "ab") as out:
            source.seek(have)
            source.prefetch(size)
            while have < size:
                if self._cancel.is_set():
                    return
                block = source.read(min(BLOCK, size - have))
                if not block:
                    raise OSError("the file on PACE ended early")
                out.write(block)
                have += len(block)
                self.done += len(block)
                self._fresh += len(block)
                now = time.monotonic()
                if now - self._samples[-1][0] > 0.5:
                    self._samples = (self._samples + [(now, self._fresh)])[-20:]
        os.replace(part, target)

    def as_dict(self):
        (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
        speed = (b1 - b0) / (t1 - t0) if t1 > t0 else 0
        left = (self.total - self.done) / speed if speed and self.state == "copying" else None
        return {"id": self.id, "title": self.title, "state": self.state, "error": self.error, "file": self.current,
                "done": self.done, "total": self.total, "speed": speed, "seconds_left": left,
                "folder": str(self.destination), "files": len(self.files),
                "run": self.run, "cases": self.cases, "solved": bool(self.cases), "of": self.of, "dropped": self.dropped}
