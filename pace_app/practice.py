"""A pretend PACE that lives in a folder on this computer: python pace.py --practice

Nothing here touches the network. It stands in for Cluster, so every screen, upload, submission,
stop, restart, plot and download works the same way, with a whole run squeezed into two minutes.
The solver numbers are invented. Put one of these words in a run's name to rehearse a problem:

    diverge   the solution blows up and the reports come out as NaN
    drift     it finishes with the lift still climbing
    fail      STAR-CCM+ can't get a license
"""
import contextlib
import getpass
import json
import math
import os
import random
import re
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import paramiko

from . import remote
from .cluster import Cluster, PaceError

QUEUED, SETUP, MESH, SOLVE = 4, 2, 8, 90                        # seconds
RESIDUALS = ("Continuity", "X-momentum", "Y-momentum", "Z-momentum", "Energy", "Tke", "Sdr")
MONITORS = ("Coefficient of Lift Monitor", "Coefficient of Drag Monitor", "Pitching Moment Coefficient Monitor")
BLOCK = threading.RLock()


class _File:
    def __init__(self, path, mode):
        self.f, self.path = open(path, mode), path

    def __getattr__(self, name):
        return getattr(self.f, name)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.f.close()

    def stat(self):
        self.f.flush()
        return os.stat(self.path)

    def readv(self, chunks, max_concurrent_prefetch_requests=None):
        for offset, size in chunks:
            self.f.seek(offset)
            yield self.f.read(size)

    def prefetch(self, *_, **__):
        pass

    def set_pipelined(self, *_):
        pass


class _Files:
    """The parts of an SFTP connection the app uses, on local folders."""
    stat, lstat, mkdir, remove, listdir = map(staticmethod, (os.stat, os.lstat, os.mkdir, os.remove, os.listdir))
    normalize = staticmethod(lambda path: Path(path).resolve(strict=True).as_posix())
    posix_rename = staticmethod(os.replace)

    def open(self, path, mode="r", *_):
        return _File(path, mode if "b" in mode else mode + "b")

    def listdir_attr(self, path):
        return [paramiko.SFTPAttributes.from_stat(e.stat(follow_symlinks=False), e.name) for e in os.scandir(path)]

    def rename(self, old, new):
        if os.path.lexists(new):
            raise OSError("exists")
        os.rename(old, new)

    def symlink(self, target, link):
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError as exc:
            raise PaceError("Practice mode can only use the pace_runs folder on this computer",
                            "Set Folder on PACE back to pace_runs.", code="field", detail="folder") from exc

    def get_channel(self):
        return SimpleNamespace(close=lambda: None, closed=False)


def _write(path, text, mode="w"):
    with open(path, mode, encoding="utf-8", newline="\n") as f:
        f.write(text)


class PracticeCluster(Cluster):
    def __init__(self, username, folder):
        super().__init__(username or getpass.getuser(), "practice.local", known_hosts=Path(folder) / "unused")
        self.root = Path(folder).resolve()
        self.on = False
        self.jobs_file = self.root / ".jobs.json"

    # ---- signing in: any password will do, and none is looked at
    def check_reachable(self, seconds=6):
        pass

    def connect(self, password):
        self.root.mkdir(parents=True, exist_ok=True)
        self.scratch, self.on = self.root.as_posix(), True
        sample = self.root / "pace_sims" / "practice_wing.sim"
        if not sample.exists():
            sample.parent.mkdir(exist_ok=True)
            sample.write_bytes(b"practice file, not a simulation\n" * 40_000)
        return self

    @property
    def connected(self):
        return self.on

    def close(self):
        self.on = False

    @contextlib.contextmanager
    def sftp(self, timeout=60, fresh=False):
        if not self.on:
            self._transport()                                    # raises the usual "signed out"
        self.advance()
        yield _Files()

    # ---- the few commands the app sends
    def run(self, command, timeout=60, quick=False):
        if not self.on:
            self._transport()
        with BLOCK:
            self.advance()
            if command.startswith("python3 -c "):
                return self._script(shlex.split(command))
            if "<<'PACE_EOF'" in command:
                start = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 60))
                return "", f"sbatch: Job 1 to start at {start}", 0
            folder = Path(shlex.split(re.search(r"(?m)^cd (.+)$", command)[1])[0])
            if "scancel $ids" in command:
                return self._stop(folder, re.search(r"touch \.pace_stop_case_(\d+)", command))
            if "mv run.json.new run.json" in command:
                sim = shlex.split(re.search(r"(?m)^link (.+) base\.sim$", command)[1])[0]
                shutil.copyfile(sim, folder / "base.sim")
                os.replace(folder / "run.json.new", folder / "run.json")
                return self._submit(folder, json.loads((folder / "run.json").read_text(encoding="utf-8"))["cases"])
            if "PACE_RESTART_REJECTED" in command:
                cases = [int(n) for n in re.search(r"for i in ([\d ]+); do touch", command)[1].split()]
                if any(j["run"] == str(folder.resolve()) and j["case"] in cases and j["state"] in ("PENDING", "RUNNING") for j in self._jobs()):
                    return "", "PACE_CASE_BUSY", 45
                for old, new in re.findall(r"(?m)^mv -f -- (\S+) (\S+)$", command):
                    os.replace(folder / old, folder / new)
                return self._submit(folder, cases)
        raise PaceError("Practice mode doesn't know how to do that")

    def _script(self, args):
        action, rest = args[3], args[4:]
        jobs = self._jobs()
        line = lambda j, live: "|".join([j["id"], j["name"], j["state"], self._elapsed(j), j["run"]] + ([""] if live else []))
        queue = "\n".join(line(j, True) for j in jobs if j["state"] in ("PENDING", "RUNNING"))
        if action in ("status", "sims", "folders"):
            history = "\n".join(line(j, False) for j in jobs)
            out = []
            old = remote.command, getattr(remote, "print", print)
            remote.command = lambda a: ((queue if a[0] == "squeue" else history if a[0] == "sacct" else self.username), "")
            remote.print = out.append
            try:
                {"status": remote.status, "sims": remote.simulations, "folders": remote.result_folders}[action](*rest)
            finally:
                remote.command, remote.print = old
            return "\n".join(out), "", 0
        if action in ("delete", "rename"):
            where = "\n".join(f"{j['id']}|{j['run']}" for j in jobs if j["state"] in ("PENDING", "RUNNING"))
            old, remote.subprocess = remote.subprocess, SimpleNamespace(
                run=lambda *_, **__: SimpleNamespace(returncode=0, stdout=where.encode(), stderr=b""),
                check_output=lambda *_, **__: self.username.encode(), PIPE=None, SubprocessError=subprocess.SubprocessError)
            try:
                result = (remote.remove if action == "delete" else remote.rename)(*rest)
            except ValueError as exc:
                result = json.loads(str(exc))
            finally:
                remote.subprocess = old
            return json.dumps(result), "", 0
        raise PaceError("Practice mode doesn't know how to do that")

    # ---- a very small Slurm
    def _jobs(self):
        try:
            return json.loads(self.jobs_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _save(self, jobs):
        tmp = self.jobs_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(jobs[-2000:]), encoding="utf-8")
        os.replace(tmp, self.jobs_file)

    @staticmethod
    def _elapsed(job):
        n = int((job.get("ended") or time.time()) - job["started"]) if job.get("started") else 0
        return f"{n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}"

    def _submit(self, folder, cases):
        jobs, now = self._jobs(), time.time()
        number = max([int(j["id"].split("_")[0]) for j in jobs] + [1000]) + 1
        name = re.sub(r"\W+", "-", json.loads((folder / "run.json").read_text(encoding="utf-8"))["name"])
        for n in cases:
            case = folder / f"case_{n}"
            case.mkdir(exist_ok=True)
            for f in (".pace_recovery_start",):
                (case / f).touch()
                os.utime(case / f)
            _write(case / ".pace_last_job", f"{number}_{n}\n")
            jobs.append({"id": f"{number}_{n}", "case": n, "run": str(folder.resolve()), "name": name, "state": "PENDING", "submitted": now, "done": 0})
        self._save(jobs)
        return f"job={number}", "", 0

    def _stop(self, folder, one):
        jobs = self._jobs()
        (folder / (f".pace_stop_case_{one[1]}" if one else ".pace_stop_all")).touch()
        for j in jobs:
            if j["run"] == str(folder.resolve()) and j["state"] in ("PENDING", "RUNNING") and (not one or j["case"] == int(one[1])):
                j.update(state="CANCELLED", ended=time.time())
        self._save(jobs)
        return "", "", 0

    def advance(self):
        """Bring every job up to the present moment."""
        with BLOCK:
            jobs, now = self._jobs(), time.time()
            if not any(j["state"] in ("PENDING", "RUNNING") for j in jobs):
                return
            for j in jobs:
                if j["state"] not in ("PENDING", "RUNNING"):
                    continue
                try:
                    spec = json.loads((Path(j["run"]) / "run.json").read_text(encoding="utf-8"))["spec"]
                    if j["state"] == "PENDING":
                        busy = sum(k["run"] == j["run"] and k["state"] == "RUNNING" for k in jobs)
                        if now - j["submitted"] < QUEUED or busy >= max(1, spec.get("at_once") or 1):
                            continue
                        j.update(state="RUNNING", started=now)
                    self._work(j, spec, now - j["started"])
                except (OSError, ValueError, KeyError):
                    j["state"] = "FAILED"
                if j["state"] != "RUNNING":
                    j["ended"] = now
            self._save(jobs)

    # ---- a pretend solver
    def _work(self, j, spec, t):
        kind, case, n = spec["kind"], Path(j["run"]) / f"case_{j['case']}", j["case"]
        master = j["id"].split("_")[0]
        log, stage = case / f"starccm_{master}_r0.log", case / "pace_stage.txt"
        name = spec["name"].lower()
        slurm = case / f"slurm-{j['id']}.out"
        if not slurm.exists():
            _write(slurm, f"PACE_ATTEMPT job={master} restart=0\nCase {n} on practice, {spec['cores']} cores\n")
            _write(log, "Simcenter STAR-CCM+ (practice)\n")
        if "fail" in name:
            _write(log, "error: License checkout failed: ccmppower not available\n", "a")
            j["state"] = "FAILED"
            return
        meshes = kind != "continuation" and (spec.get("mesh") or kind in ("rbv", "mesh", "scripts"))
        if t < SETUP:
            return _write(stage, "parameters\n") if kind != "continuation" else None
        t -= SETUP
        if meshes:
            if t < MESH:
                return _write(stage, "meshing\n")
            t -= MESH
        if kind == "mesh":
            return self._finish(j, case, f"case{n}_meshed.sim")
        plan = self._plan(spec)
        total = sum(p[1] for p in plan)
        now_at = min(total, int(total * t / SOLVE))
        if kind != "continuation" and j["done"] == 0:
            _write(stage, "solving\nfrom=0\n")
        rows, at = [], 0
        for index, (angle, length) in enumerate(plan):
            for i in range(max(at, j["done"]) + 1, min(at + length, now_at) + 1):
                rows += self._row(i, i - at, length, angle, index, name)
                if i % 10 == 0 or i == total:
                    rows.append(f"[pace] iteration {i} of {total}" if kind != "rbv" else
                                f"    [progress] iteration {i} / {total}   (0.1 s/iteration average; about {(total - i) / total * SOLVE / 3600:.3f} h left at this pace)")
            at += length
            if j["done"] < at <= now_at:                         # an angle or stage has just ended
                values = self._forces(length, length, angle, name, at)
                if kind == "rbv":
                    self._reports(case / f"stage_{index + 1:03d}_reports.out", values)
                if kind == "continuation":
                    csv = case / "beta_results.csv"
                    outer = f"{spec['outer_start'] + n * spec['outer_step']}," if spec["outer_name"] else ""
                    if not csv.exists():
                        _write(csv, ("outer," if outer else "") + "beta,status,iterations,Coefficient of Lift,Coefficient of Drag,Pitching Moment Coefficient\n")
                    _write(csv, f"{outer}{angle},converged,{length}," + ",".join(f"{v:.6f}" for v in values) + "\n", "a")
        if rows:
            _write(log, "\n".join(rows) + "\n", "a")
        j["done"] = now_at
        if now_at >= total:
            if kind != "continuation":
                self._reports(case / "reports.out", self._forces(plan[-1][1], plan[-1][1], plan[-1][0], name, total))
            self._finish(j, case, "case_beta.sim" if kind == "continuation" else f"case{n}_solved.sim")

    @staticmethod
    def _plan(spec):
        """[(angle, iterations)]: one part for an ordinary case, one per stage or angle otherwise."""
        if spec["kind"] == "rbv":
            return [(a, i) for a, i, _ in spec["stages"]]
        if spec["kind"] == "continuation":
            first = spec["beta_start"] if spec["beta_start"] is not None else 0.0
            return [(round(first + k * spec["beta_step"], 6), 200) for k in range(int(round((spec["beta_end"] - first) / spec["beta_step"])) + 1)]
        return [(4.0, spec["iterations"])]

    @staticmethod
    def _forces(i, length, angle, name, seed):
        settle, wobble = math.exp(-i / (length * .12)), random.Random(seed).gauss(0, 1) * (2e-5 + .004 * math.exp(-i / (length * .1)))
        if "diverge" in name and i > length * .7:
            return [math.nan] * 3
        lift = .08 + .045 * angle * (1 - .6 * settle * math.cos(i / (length * .03))) + wobble + (.25 * i / length if "drift" in name else 0)
        return [lift, .021 + .0007 * angle ** 2 + .35 * settle + wobble / 5, -.012 * angle * (1 - settle) + wobble / 3]

    def _row(self, i, within, length, angle, index, name):
        r, out = random.Random(i), []
        widths = [max(14, len(c) + 3) for c in RESIDUALS + MONITORS]
        if i % 20 == 1:
            out.append("     Iteration" + "".join(c.rjust(w) for c, w in zip(RESIDUALS + MONITORS, widths)))
        floor = (2e-6, 7e-7, 9e-7, 4e-7, 3e-6, 5e-6, 2e-7)
        start = 1.0 if index == 0 else .02
        cells = []
        for k, low in enumerate(floor):
            value = start * math.exp(-within / (length * (.055 + .007 * k))) + low * math.exp(r.gauss(0, .12))
            value *= math.exp(.22 * math.sin(i / (length * .021) + k) + .1 * math.sin(i / (length * .008) + 2 * k) + r.gauss(0, .03))
            if i == 1:
                value = (1, .01, .008, .02, 1, 1, 1)[k]
            if "diverge" in name and within > length * .55:
                value = value * math.exp((within - length * .55) / (length * .012)) if within <= length * .7 else math.nan
            cells.append(f"{value:.6e}" if math.isfinite(value) else "NaN")
        cells += [f"{v:.6e}" if math.isfinite(v) else "NaN" for v in self._forces(within, length, angle, name, i)]
        return out + [str(i).rjust(14) + "".join(c.rjust(w) for c, w in zip(cells, widths))]

    @staticmethod
    def _reports(path, values):
        _write(path, "".join(f"{m[:-8]}, {v if math.isfinite(v) else 'NaN'}, \n" for m, v in zip(MONITORS, values)))

    @staticmethod
    def _finish(j, case, result):
        (case / result).write_bytes(b"practice result, not a simulation\n" * 60_000)
        if result != "case_beta.sim":
            _write(case / "pace_stage.txt", "finished\n")
        _write(case / ("sweep_finished.flag" if result == "case_beta.sim" else "case_finished.flag"), "finished\n")
        j["state"] = "COMPLETED"
