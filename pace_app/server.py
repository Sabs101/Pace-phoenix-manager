"""The app's local web server. It listens only on this computer.

Screens live in static/. Everything they need comes from the /api addresses below.
"""
import contextlib
import functools
import hashlib
import json
import mimetypes
import math
import os
import posixpath
import re
import secrets
import shlex
import stat
import subprocess
import sys
import threading
import tempfile
import time
import traceback
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import engine, preset_import, results, runs, transfers
from .cluster import DEFAULT_HOST, Cluster, PaceError, exists, read_text

HERE = Path(__file__).resolve().parent
PRESETS = HERE.parent / "presets"
DEFAULT_PRESETS = ("first-simulation", "angle-sweep")
DEFAULT_PRESET_NAMES = {"first simulation", "parameter sweep"}
PRESET_LOCK = threading.RLock()
COOKIE = "pace_session"
mimetypes.add_type("text/javascript", ".js")      # some Windows setups call these plain text, and browsers then refuse them


class Session:
    """One person's sign-in and what the app remembers for them while it is open."""

    def __init__(self):
        self.cluster = None
        self.transfers = {}
        self.logs = {}                      # (run, case) -> parsed solver log, so only new lines are read
        self.plots = {}                     # (run, case) -> (history, version, plot data), rebuilt only when the log grows
        self.trends = {}                    # solver log -> convergence, for the results table
        self.status = {}                    # run id or "" -> (time, data)
        self.lock = threading.Lock()

    def need(self):
        if not self.cluster or not self.cluster.connected:
            raise PaceError("You're signed out of PACE", "Sign in again to see your runs. They keep going without you.", code="signed_out")
        return self.cluster


class App:
    def __init__(self, data_dir=None, practice=False):
        self.data = Path(data_dir or Path.home() / ".pace-app")
        self.practice = practice
        self.key = secrets.token_urlsafe(32)
        self.sessions = {}
        self.last_seen = time.monotonic()
        self.quit = lambda: None
        self.saved_lock = threading.Lock()
        self.settings_lock = threading.Lock()
        self.transfer_lock = threading.RLock()

    # ---- saved settings (never a password) ----
    @property
    def settings_file(self):
        return self.data / ("settings-practice.json" if self.practice else "settings.json")

    def settings(self):
        try:
            saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def remember(self, **changes):
        # Atomic replacement alone does not prevent lost updates. Serialize
        # the entire read/merge/write operation, not just the final rename.
        with self.settings_lock:
            merged = {**self.settings(), **changes}
            self.data.mkdir(parents=True, exist_ok=True)
            tmp = self.settings_file.with_suffix(f".{secrets.token_hex(4)}.tmp")
            tmp.write_text(json.dumps(merged, indent=2), encoding="utf-8")
            for attempt in range(5):            # OneDrive and antivirus tools can hold the file for a moment
                try:
                    os.replace(tmp, self.settings_file)
                    return
                except PermissionError:
                    time.sleep(0.1 * (attempt + 1))
            tmp.unlink(missing_ok=True)

    # ---- which solved files are already on this laptop ----
    def saved_cases(self, run_id, add=None, *, identity=None):
        """{case: folder} for a run, leaving out folders that have since been moved or deleted.

        Live run lookups use account and manifest identity; old unscoped records
        cannot establish that a downloaded result belongs to today's run.
        """
        if identity is not None:
            run_id = "v2:" + hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
        path = self.data / ("saved-cases-practice.json" if self.practice else "saved-cases.json")
        with self.saved_lock:
            try:
                everything = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(everything, dict):
                    everything = {}
            except (OSError, ValueError):
                everything = {}
            if add:
                everything.setdefault(run_id, {}).update(add)
                self.data.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(everything, indent=1), encoding="utf-8")
                os.replace(tmp, path)
        found = {}
        for n, item in everything.get(run_id, {}).items():
            try:
                folder = item["folder"] if isinstance(item, dict) else item
                case = Path(folder) / f"case_{n}"
                if isinstance(item, dict):
                    files = item["files"]
                    stamp = item.get("stamp")
                    if stamp is not None and not transfers.destination_matches(Path(folder), stamp):
                        continue
                    ready = bool(files) and all((case / name).is_file() and (case / name).stat().st_size == size for name, size in files.items())
                else:  # legacy record, before the app kept a file inventory
                    ready = any(f.is_file() and f.stat().st_size > 0 for f in case.glob("*.sim"))
                if ready:
                    found[n] = folder
            except (OSError, TypeError, KeyError):
                pass
        return found

    # ---- requests ----
    def session(self, request):
        return self.sessions.get(request.cookies.get(COOKIE, ""))

    def allowed_host(self, request):
        return request.headers.get("host", "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")

    def api(self, handler):
        """Check the request really comes from the app's own page, then run the handler off the main thread."""
        @functools.wraps(handler)
        async def wrapped(request):
            self.last_seen = time.monotonic()
            session = self.session(request)
            if not self.allowed_host(request) or session is None:
                return JSONResponse({"title": "This page is from an earlier session", "help": "Start the app from its Start Pace shortcut. It opens in a new tab, so you can close this one.", "code": "no_session"}, 403)
            if request.method != "GET" and request.headers.get("x-pace") != "1":
                return JSONResponse({"title": "That request was blocked", "code": "blocked"}, 403)
            try:
                if request.method == "GET" or getattr(handler, "raw", False):
                    body = None
                else:
                    raw = await request.body()
                    body = json.loads(raw) if raw else {}
                if getattr(handler, "raw", False):
                    result = await handler(self, session, request)
                else:
                    result = await run_in_threadpool(handler, self, session, request, body)
                return result if isinstance(result, Response) else JSONResponse(result if result is not None else {"ok": True})
            except PaceError as exc:
                return JSONResponse(exc.as_dict(), 401 if exc.code == "signed_out" else 400)
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                traceback.print_exc()
                return JSONResponse({"title": "The app didn't understand that request", "help": "Refresh the page and try again.", "code": "bad_request"}, 400)
            except Exception as exc:
                traceback.print_exc()
                if session.cluster and not session.cluster.connected:
                    return JSONResponse(PaceError("The connection to PACE dropped", "Check the VPN, then sign in again. Your runs keep going.", code="signed_out").as_dict(), 401)
                return JSONResponse({"title": "Something went wrong talking to PACE", "help": "Try again in a moment.", "code": "error", "detail": str(exc)[:300]}, 500)
        return wrapped


# ---------------------------------------------------------------- signing in
def state(app, s, request, body):
    saved = app.settings()
    connected = bool(s.cluster and s.cluster.connected)
    return {"connected": connected, "username": s.cluster.username if connected else saved.get("username", ""),
            "email": saved.get("email", ""), "save_folder": saved.get("save_folder", ""), "practice": bool(app.practice),
            "host": saved.get("host", DEFAULT_HOST), "theme": saved.get("theme", "system"), "defaults": runs.DEFAULTS}


def _cluster(app, body):
    host = (body.get("host") or app.settings().get("host") or DEFAULT_HOST).strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise PaceError("That server name isn't valid", code="field", detail="host")
    if app.practice:
        from .practice import PracticeCluster
        return PracticeCluster(body.get("username"), app.data / "practice")
    return Cluster(body.get("username", ""), host, known_hosts=app.data / "known_hosts")


def reachable(app, s, request, body):
    _cluster(app, body).check_reachable()


def connect(app, s, request, body):
    username, password = str(body.get("username", "")).strip(), str(body.get("password", ""))
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", username):
        raise PaceError("Enter your GT username", "It looks like gburdell3, not your email address.", code="field", detail="username")
    if not password:
        raise PaceError("Enter your GT password", code="field", detail="password")
    cluster = _cluster(app, body)
    if body.get("trust_new_identity") is True:
        cluster.forget_identity()
    cluster.connect(password)
    old, s.cluster = s.cluster, cluster
    s.logs.clear(), s.plots.clear(), s.trends.clear(), s.status.clear()
    if old:
        old.close()
    threading.Thread(target=_warm_up, args=(cluster,), daemon=True).start()
    saved = app.settings()
    app.remember(username=username, host=cluster.host if not app.practice else saved.get("host", DEFAULT_HOST),
                 email=saved.get("email") or f"{username}@gatech.edu")


def disconnect(app, s, request, body):
    with app.transfer_lock:
        active = [t for t in s.transfers.values() if t.active]
        if active and body.get("anyway") is not True:
            raise PaceError("A save is still going", "This pauses it. You can carry on from the same point later.", code="busy")
        for t in active:
            t.cancel()
        if s.cluster:
            s.cluster.close()
        s.cluster = None
        s.logs.clear(), s.plots.clear(), s.trends.clear(), s.status.clear()


def _warm_up(cluster):
    """Open the first file channel while the page is still loading, so the first folder opens sooner."""
    try:
        with cluster.sftp() as sftp:
            sftp.stat(cluster.scratch)
    except Exception:
        pass


def save_settings(app, s, request, body):
    changes = {}
    if "email" in body:
        email = str(body["email"]).strip()
        if not re.fullmatch(r"[^@\s,;'\"]+@[^@\s,;'\"]+\.[A-Za-z]{2,}", email):
            raise PaceError("Enter a valid email address", code="field", detail="email")
        changes["email"] = email
    if body.get("theme") in ("system", "light", "dark"):
        changes["theme"] = body["theme"]
    if "host" in body:
        if not re.fullmatch(r"[A-Za-z0-9.-]+", str(body["host"]).strip()):
            raise PaceError("That server name isn't valid", code="field", detail="host")
        changes["host"] = str(body["host"]).strip()
    app.remember(**changes)


# ---------------------------------------------------------------- runs
def _status(s, run_id="", fresh=4.0):
    cluster = s.need()
    with s.lock:
        when, data = s.status.get(run_id, (0, None))
        if data is None or time.monotonic() - when > fresh:
            data = runs.fetch(cluster, run_id)
            s.status[run_id] = (time.monotonic(), data)
        return data


def list_runs(app, s, request, body):
    data = _status(s, fresh=0 if request.query_params.get("fresh") else 4.0)
    slim = [{k: v for k, v in r.items() if k not in ("cases", "spec", "script", "watcher")} for r in data["runs"]]
    return {"runs": slim, "now": data["now"], "queue_problem": data["queue_problem"], "others": data.get("others", []), "lost": data.get("lost", [])}


def _one(s, run_id):
    if not re.fullmatch(runs.RUN_ID, run_id):
        raise PaceError("That run doesn't exist", code="missing")
    found = _status(s, run_id)["runs"]
    if not found:
        raise PaceError("That run doesn't exist on PACE any more", code="missing")
    return found[0]


def run_identity(cluster, run_id, run):
    """Keep distinct accounts, separate runs and recreated run IDs separate."""
    return {"host": cluster.host.lower(), "port": cluster.port, "user": cluster.username,
            "run": run_id, "created": run.get("created"),
            "remote": run.get("full_path") or cluster.path(f"{runs.RUNS}/{run_id}")}


def get_run(app, s, request, body):
    run = dict(_one(s, request.path_params["run"]))
    spec = run.get("spec") or {}
    run["saved"] = app.saved_cases(request.path_params["run"],
                                    identity=run_identity(s.need(), request.path_params["run"], run))
    run["table"] = {"columns": spec.get("columns", []), "rows": spec.get("rows", [])} if spec.get("rows") and run["kind"] in ("sweep", "rbv", "scripts") else None
    return run


def get_case(app, s, request, body):
    """Plots, latest lines, numbers and, if it failed, why, for one case."""
    run_id, number = request.path_params["run"], int(request.path_params["case"])
    run = _one(s, run_id)
    case = next((c for c in run["cases"] if c["case"] == number), None)
    if case is None:
        raise PaceError("That case doesn't exist", code="missing")
    cluster = s.need()
    folder = cluster.path(f"{runs.RUNS}/{run_id}/case_{number}")
    out = {"case": case, "plots": None, "native_plots": [], "lines": [], "source": "", "failure": None, "reports": {}, "points": None, "health": None, "warning": "", "ignored": []}
    with cluster.sftp() as sftp:
        try:
            entries = sftp.listdir_attr(folder)
        except IOError:
            return out
        out["native_plots"] = results.native_plots(entries)
        logs = [a for a in entries if re.fullmatch(r"starccm_.*\.log", a.filename)]
        job = case.get("job") or {}
        slurm_name, slurm_text, solver_name = results.current_attempt(
            entries, job.get("id", ""), lambda name: read_text(sftp, f"{folder}/{name}", 60_000))
        if logs:
            history = engine.update_case_history(sftp, folder, logs, s.logs.get((run_id, number)))
            s.logs[(run_id, number)] = history
            while len(s.logs) > 30:
                s.logs.pop(next(iter(s.logs)))
            version, drawn = _drawn(s, (run_id, number), history)
            out["plots"] = dict(drawn, version=version) if drawn else None
            if run["kind"] != "continuation":                   # that macro checks each angle itself
                out["health"] = results.judge(history["df"], (run.get("spec") or {}).get("stages") if run["kind"] == "rbv" else None,
                                                  finished=case["state"] == "finished")
            out["lines"], out["source"] = history["tail"].splitlines()[-25:], history["name"]
            if history.get("waiting_for_rows"):
                out["warning"] = "The latest attempt has not logged any valid iteration rows yet. The plots show previous-attempt data."
                if out["plots"]:
                    out["plots"]["previous_attempt"] = True
            if history["unresolved_headers"]:
                out["warning"] += (" " if out["warning"] else "") + "Some solver rows had an unusual layout and were left out of the plots."
        if slurm_name and not solver_name:
            # A recovery can fail before STAR creates a log. Show the new
            # allocation's output, not stale solver rows, while retaining plots.
            out["lines"], out["source"] = slurm_text.splitlines()[-25:], slurm_name
        elif solver_name and out["source"] != solver_name:
            out["lines"], out["source"] = read_text(sftp, f"{folder}/{solver_name}", 20_000).splitlines()[-25:], solver_name
        if logs and (job.get("id") or slurm_name) and not solver_name and out["plots"]:
            out["plots"]["previous_attempt"] = True
            out["warning"] = "No solver log could be matched to the current attempt. The plots show previous-attempt data."
        if logs and run["kind"] == "rbv":                       # these scripts carry on past a wrong name, so say it here
            first = min(logs, key=lambda a: a.st_mtime)
            with sftp.open(f"{folder}/{first.filename}", "rb") as f:
                ignored = re.findall(r"CSV column '([^']+)' matches no global parameter", f.read(200_000).decode("utf-8", "replace"))
            out["ignored"] = list(dict.fromkeys(ignored))
        if any(a.filename == "reports.out" for a in entries):
            out["reports"] = engine.parse_reports(read_text(sftp, f"{folder}/reports.out"))
        if any(a.filename == "beta_results.csv" for a in entries):
            out["points"] = engine.parse_points(read_text(sftp, f"{folder}/beta_results.csv"), run.get("spec") or {})
        if case["state"] == "failed":
            current_solver = read_text(sftp, f"{folder}/{solver_name}", 400_000) if solver_name else ""
            report = results.explain(current_solver, job.get("state", ""), slurm_log=slurm_text)
            out["failure"] = report
            if slurm_name and (not solver_name or (report["line"] and report["line"] in slurm_text)):
                out["lines"], out["source"] = slurm_text.splitlines()[-25:], slurm_name
                report["source"] = slurm_name
            elif solver_name:
                report["source"] = solver_name
    if out["plots"] and request.query_params.get("have") == out["plots"]["version"]:
        # The page already holds these curves; don't send, parse and compare them all again.
        out["plots"] = {k: v for k, v in out["plots"].items() if k in ("version", "previous_attempt")}
        out["plots"]["same"] = True
    return out


def _drawn(s, key, history):
    """(version, curves) for a case, worked out again only when its log has new rows."""
    old = s.plots.get(key)
    if old and old[0] is history["df"]:
        return old[1], old[2]
    s.plots[key] = (history["df"], secrets.token_hex(6), plot_data(history["df"]))
    while len(s.plots) > 30:
        s.plots.pop(next(iter(s.plots)))
    return s.plots[key][1:]


def get_plot(app, s, request, body):
    """Serve the original PNG bytes for a known case, not a rendered imitation."""
    run_id, number = request.path_params["run"], request.path_params["case"]
    run = _one(s, run_id)
    name = request.query_params.get("name", "")
    if not any(c["case"] == number for c in run["cases"]) or not results.valid_name(name):
        raise PaceError("That plot doesn't exist", code="missing")
    cluster = s.need()
    path = cluster.path(f"{runs.RUNS}/{run_id}/case_{number}") + "/" + name
    with cluster.sftp() as sftp:
        try:
            attr = sftp.lstat(path)
            if not stat.S_ISREG(attr.st_mode) or not 0 < attr.st_size <= results.PNG_LIMIT:
                raise PaceError("That image isn't available for preview", code="missing")
            with sftp.open(path, "rb") as f:
                data = f.read(attr.st_size + 1)
        except FileNotFoundError as exc:
            raise PaceError("That plot doesn't exist", code="missing") from exc
    if len(data) != attr.st_size or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise PaceError("That image is not ready", "Try again after STAR-CCM+ finishes writing it.")
    return Response(data, media_type="image/png", headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"})


def plot_data(df, points=8000):
    """Retain recent iterations and extrema for every monitor in older history.

    Uniform stride sampling can hide residual spikes and force excursions.
    All values remain original samples, not interpolated or rounded numbers.
    """
    if df is None or df.empty:
        return None
    if len(df) <= points:
        thin = df
    else:
        import numpy as np
        recent = min(500, points // 2)
        past = len(df) - recent
        cols = max(1, len(df.columns))
        bins = max(1, (points - recent - 2) // (2 * cols))
        selected = {0, past-1}
        arr = df.iloc[:past].to_numpy(dtype=float)
        for bucket in np.array_split(np.arange(past), bins):
            if not bucket.size:
                continue
            for j in range(cols):
                valid = bucket[np.isfinite(arr[bucket,j])]
                if valid.size:
                    selected.add(int(valid[np.argmin(arr[valid,j])]))
                    selected.add(int(valid[np.argmax(arr[valid,j])]))
        thin = df.iloc[sorted(selected) + list(range(past,len(df)))]
    clean = lambda values: [None if not math.isfinite(v) else float(v) for v in values]
    series = lambda want: {c: clean(thin[c]) for c in thin.columns if engine.is_solver_residual(c) == want}
    return {"iterations": [int(i) for i in thin.index], "residuals": series(True), "forces": series(False), "sampled": len(thin) < len(df)}


def get_log(app, s, request, body):
    run_id, number = request.path_params["run"], int(request.path_params["case"])
    cluster = s.need()
    run = _one(s, run_id)
    case = next((c for c in run["cases"] if str(c["case"]) == str(number)), None)
    if case is None:
        raise PaceError("That case doesn't exist", code="missing")
    folder = cluster.path(f"{runs.RUNS}/{run_id}/case_{number}")
    lines = min(5000, max(20, int(request.query_params.get("lines", 500))))
    with cluster.sftp() as sftp:
        names = sorted((a for a in sftp.listdir_attr(folder) if re.fullmatch(r"(starccm_.*\.log|slurm-.*\.out)", a.filename)), key=lambda a: a.st_mtime)
        if not names:
            return {"name": "", "lines": [], "names": []}
        wanted = request.query_params.get("name")
        if not wanted:
            job = case.get("job") or {}
            slurm_name, slurm_text, solver_name = results.current_attempt(
                names, job.get("id", ""), lambda name: read_text(sftp, f"{folder}/{name}", 60_000))
            wanted = solver_name or slurm_name
            if case["state"] == "failed" and slurm_name and solver_name:
                solver_text = read_text(sftp, f"{folder}/{solver_name}", 400_000)
                report = results.explain(solver_text, job.get("state", ""), slurm_log=slurm_text)
                if report["line"] and report["line"] in slurm_text:
                    wanted = slurm_name
            # Permit older files to be inspected if a new job has not written
            # anything yet, but never use those files to diagnose the new job.
            wanted = wanted or names[-1].filename
        if wanted not in [a.filename for a in names]:
            raise PaceError("That log doesn't exist", code="missing")
        text = read_text(sftp, f"{folder}/{wanted}", lines * 400)
    return {"name": wanted, "lines": text.splitlines()[-lines:], "names": [a.filename for a in reversed(names)]}


def check_run(app, s, request, body):
    return {"items": runs.check(s.need(), runs.read_spec(body))}


def preview_run(app, s, request, body):
    """The exact files a run would send, for anyone who wants to read them first."""
    files, script, _ = runs.build_files(runs.read_spec(body))
    return {"files": [{"name": n, "text": files[n]} for n in sorted(files, key=lambda n: (n != script, n))]}


def submit_run(app, s, request, body):
    spec = runs.read_spec(body)
    if spec["queue"] == "inferno" and body.get("paid_ok") is not True:
        raise PaceError("Confirm the paid queue first", "inferno charges the team's account.", code="paid")
    run_id = runs.submit(s.need(), spec, body.get("request_id"))
    s.status.clear()
    app.remember(email=spec["email"])
    return {"run": run_id}


def stop_run(app, s, request, body):
    runs.stop(s.need(), request.path_params["run"], body.get("case"))
    s.status.clear()


def restart_run(app, s, request, body):
    run_id = request.path_params["run"]
    # Fresh read, then the remote lock/queue guard in runs.restart checks again.
    if not re.fullmatch(runs.RUN_ID, run_id) or run_id in (".", ".."):
        raise PaceError("That run doesn't exist", code="missing")
    data = _status(s, run_id, fresh=0)
    if data.get("queue_problem"):
        raise PaceError("PACE's queue couldn't be checked", "Try again when the scheduler is responding.", code="busy")
    if not data["runs"]:
        raise PaceError("That run doesn't exist on PACE any more", code="missing")
    run = data["runs"][0]
    cases = body.get("cases")
    if cases is None:
        cases = [c["case"] for c in run["cases"] if c["state"] in ("failed", "stopped")]
    by_number = {c["case"]: c for c in run["cases"]}
    if not isinstance(cases, list) or not cases or any(type(n) is not int or n not in by_number for n in cases):
        raise PaceError("Choose valid cases", code="field")
    repair = [n for n in cases if by_number[n]["state"] == "incomplete" and by_number[n].get("checkpoint")
              and run.get("kind") in ("single", "mesh", "sweep", "rbv")]
    busy = [n for n in cases if by_number[n]["state"] not in ("failed", "stopped") and n not in repair]
    if busy:
        raise PaceError("A selected case is running, finished, or has no checkpoint to recover",
                        "Refresh the run. If its result and checkpoint are missing, submit a new run instead.")
    # Job scripts are shared by every case, including their recovery jobs.
    # Changing resource flags while another case runs would change its next retry.
    spec = run.get("spec") or {}
    changed = any(k in body and body[k] != spec.get(k, runs.DEFAULTS[k]) for k in ("nodes", "cores", "memory", "hours"))
    if changed and any(c["state"] not in ("failed", "stopped", "finished", "incomplete") for c in run["cases"]):
        raise PaceError("Wait for all other cases to stop or finish before changing resources",
                        "The cases share a job script. Existing checkpoints will be kept.")
    if (run.get("spec") or {}).get("queue") == "inferno" and body.get("paid_ok") is not True:
        raise PaceError("Confirm the paid queue first", "inferno charges the team's account.", code="paid")
    runs.restart(s.need(), request.path_params["run"], cases, body, recover_missing=repair)
    s.status.clear()


def adopt_run(app, s, request, body):
    run_id = runs.adopt(s.need(), str(body["folder"]))
    s.status.clear()
    return {"run": run_id}


def stage_results(sftp, folder, spec, case, base):
    """One row per stage, never label missing or earlier reports as a later stage."""
    schedule = spec.get("stages") or []
    parameter = spec.get("stage_parameter", "alpha")
    switch = spec.get("stage_switch_model", True)
    cumulative = 0
    rows = []
    for index, (value, iterations, qcr) in enumerate(schedule, 1):
        cumulative += iterations
        row = dict(base)
        row.update({parameter: value, "stage": index, "stage_parameter": parameter,
                    "stage_value": value, "stage_end_iteration": cumulative,
                    "constitutive": ("QCR" if qcr else "Linear") if switch else "as in file"})
        path = f"{folder}/stage_{index:03d}_reports.out"
        if exists(sftp, path):
            reports = engine.parse_reports(read_text(sftp, path))
            row["stage_status"] = "stage-end report" if reports else "report unavailable"
            row.update(reports)
        elif index == len(schedule) and case["state"] == "finished" and exists(sftp, f"{folder}/reports.out"):
            # Older runs only exported the final stage; never fabricate intermediate values.
            row["stage_status"] = "final report"
            row.update(engine.parse_reports(read_text(sftp, f"{folder}/reports.out")))
        else:
            row["stage_status"] = "report unavailable"
        rows.append(row)
    return rows


def _trend(s, sftp, folder, case, stages):
    """Were the forces still moving when a finished case ended? Reads only the end of its last log."""
    if case["state"] != "finished":
        return ""
    logs = [a for a in sftp.listdir_attr(folder) if re.fullmatch(r"starccm_.*\.log", a.filename)]
    if not logs:
        return ""
    last = max(logs, key=lambda a: a.st_mtime)
    key = (folder, last.filename, last.st_size, last.st_mtime)
    if key not in s.trends:
        tail = engine.parse_residual_log(read_text(sftp, f"{folder}/{last.filename}", 400_000))
        s.trends[key] = results.words(results.judge(tail, stages, finished=True))
    return s.trends[key]


def results_csv(app, s, request, body):
    """Every independent case or staged operating point in a spreadsheet."""
    run_id = request.path_params["run"]
    run, cluster = _one(s, run_id), s.need()
    spec, rows = run.get("spec") or {}, []
    with cluster.sftp() as sftp:
        for case in run["cases"]:
            n = case["case"]
            row = {"case": n, "status": case["label"]}
            if run["kind"] in ("sweep", "rbv", "scripts") and n < len(spec.get("rows", [])):
                row.update(zip(spec["columns"], spec["rows"][n]))
            folder = cluster.path(f"{runs.RUNS}/{run_id}/case_{n}")
            if run["kind"] == "continuation":
                path = f"{folder}/beta_results.csv"
                points = engine.parse_points(read_text(sftp, path), spec) if exists(sftp, path) else None
                rows.extend([{**row, **dict(zip(points["columns"], r))} for r in points["rows"]] if points else [row])
                continue
            row["convergence"] = _trend(s, sftp, folder, case, spec.get("stages") if run["kind"] == "rbv" else None)
            if run["kind"] == "rbv" and spec.get("stages"):
                staged = stage_results(sftp, folder, spec, case, row)
                for r in staged[:-1]:
                    r["convergence"] = ""                       # judged on the last stage only
                rows.extend(staged)
                continue
            path = f"{folder}/reports.out"
            if exists(sftp, path):
                row.update(engine.parse_reports(read_text(sftp, path)))
            rows.append(row)
    text = engine.pd.DataFrame(rows).to_csv(index=False)
    name = transfers.safe_name(run["name"]).encode("ascii", "replace").decode().replace("?", "_")
    return Response(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name} results.csv"'})


# ---------------------------------------------------------------- files on PACE
def list_files(app, s, request, body):
    cluster = s.need()
    relative = request.query_params.get("path", "").strip("/")
    here = cluster.path(relative)
    with cluster.sftp() as sftp:
        try:
            entries = sftp.listdir_attr(here)
        except FileNotFoundError as exc:
            raise PaceError("That folder doesn't exist any more", "It may have been renamed or moved.", code="missing") from exc
        except PermissionError as exc:
            raise PaceError("You don't have permission to open that folder", code="missing") from exc
        items = []
        for a in entries:
            if a.filename.startswith("."):
                continue
            item = {"name": a.filename, "folder": stat.S_ISDIR(a.st_mode or 0), "link": stat.S_ISLNK(a.st_mode or 0),
                    "protected": not relative and a.filename in (runs.RUNS, runs.SIMS), "size": a.st_size, "changed": a.st_mtime}
            if item["link"]:                                     # where does it lead?
                try:
                    target = sftp.stat(f"{here}/{a.filename}")
                    item.update(opens=stat.S_ISDIR(target.st_mode), size=target.st_size)
                except IOError:
                    item["broken"] = True
            items.append(item)
    items.sort(key=lambda i: (not (i["folder"] or i.get("opens")), i["name"].lower()))
    names = {i["name"] for i in items}
    return {"path": relative, "full_path": here, "items": items, "in_run": "run.json" in names or bool(re.search(r"(^|/)case_\d+(/|$)", relative))}


def find_sims(app, s, request, body):
    cluster = s.need()
    return runs.on_pace(cluster, ["sims", cluster.scratch], "Couldn't look for simulations on PACE")


def find_results(app, s, request, body):
    cluster = s.need()
    return runs.on_pace(cluster, ["folders", cluster.scratch], "Couldn't look for results folders on PACE")


def upload_target_exists(sftp, target):
    """Check the directory entry itself, including dangling links."""
    try:
        sftp.lstat(target)
        return True
    except FileNotFoundError:
        return False


def publish_upload(sftp, part, target, replace, name, relative):
    """An SFTP standard rename is no-clobber; POSIX rename is explicit replacement.

    The initial existence check is only a friendly early exit. The server-side
    no-clobber rename also protects against another computer/upload winning the
    race while we were streaming bytes. Never fall back to posix_rename on error.
    """
    if replace:
        sftp.posix_rename(part, target)
        return
    try:
        sftp.rename(part, target)
    except OSError:
        if upload_target_exists(sftp, target):
            raise PaceError(f"{name} is already on PACE",
                            "Another upload or file operation created it. Use that copy or confirm replacement.",
                            code="exists", detail=relative) from None
        raise


async def upload(app, s, request):
    """Stream a file from the browser straight to PACE, without a local copy."""
    cluster = s.need()
    name = re.sub(r"[^A-Za-z0-9_.()+ -]+", "_", posixpath.basename(request.query_params.get("name", "").replace("\\", "/"))).strip(" .")
    folder = request.query_params.get("folder", runs.SIMS)
    expected = int(request.headers.get("content-length") or -1)
    if not name:
        raise PaceError("That file name can't be used on PACE")
    target = cluster.path(f"{folder}/{name}")
    relative = posixpath.join(folder, name)
    replace = request.query_params.get("replace") == "1"
    part = f"{target}.{secrets.token_hex(12)}.uploading"
    manager = cluster.sftp(timeout=120, fresh=True)
    sftp = await run_in_threadpool(manager.__enter__)
    done = 0
    try:
        def begin():
            directory = cluster.path(folder)
            try:
                sftp.stat(directory)
            except FileNotFoundError:
                try:
                    sftp.mkdir(directory)
                except OSError:
                    # Another upload may have created the common folder.
                    if not stat.S_ISDIR(sftp.stat(directory).st_mode):
                        raise
            if not replace and upload_target_exists(sftp, target):
                raise PaceError(f"{name} is already on PACE", "Use the copy that's there, or replace it.",
                                code="exists", detail=relative)
            f = sftp.open(part, "wb")
            f.set_pipelined(True)
            return f
        f = await run_in_threadpool(begin)
        try:
            block = bytearray()
            async for chunk in request.stream():
                app.last_seen = time.monotonic()
                block += chunk
                done += len(chunk)
                if len(block) >= 1 << 20:
                    await run_in_threadpool(f.write, bytes(block))
                    block.clear()
            await run_in_threadpool(f.write, bytes(block))
        finally:
            await run_in_threadpool(f.close)
        size = (await run_in_threadpool(sftp.stat, part)).st_size
        if size != done or (expected >= 0 and done != expected):
            raise PaceError("The upload was cut short", "Try again. Keep the laptop awake and the VPN on.")
        await run_in_threadpool(publish_upload, sftp, part, target, replace, name, relative)
        return {"path": relative, "name": name, "size": size}
    except BaseException:
        try:
            await run_in_threadpool(sftp.remove, part)
        except Exception:
            pass
        raise
    finally:
        await run_in_threadpool(manager.__exit__, None, None, None)


upload.raw = True


def download(app, s, request, body):
    """One file through the browser's own download, for the PACE files page."""
    cluster = s.need()
    path = cluster.path(request.query_params["path"])
    manager = cluster.sftp(timeout=120, fresh=True)
    sftp = manager.__enter__()
    try:
        size = sftp.stat(path).st_size
        f = sftp.open(path, "rb")
        transfers.bounded_prefetch(f, size)
    except IOError as exc:
        manager.__exit__(None, None, None)
        raise PaceError("That file doesn't exist any more", code="missing") from exc

    def blocks():
        try:
            while block := f.read(1 << 20):
                app.last_seen = time.monotonic()
                yield block
        finally:
            try:
                f.close()
            finally:
                manager.__exit__(None, None, None)
    name = re.sub(r'[^A-Za-z0-9_.()+ -]+', "_", posixpath.basename(path))
    return StreamingResponse(blocks(), media_type="application/octet-stream",
                             headers={"Content-Length": str(size), "Content-Disposition": f'attachment; filename="{name}"'})


def _chosen_item(cluster, body, verb):
    """(path within scratch, full path, kind) for one item picked on the PACE files page."""
    relative, kind = body.get("path"), body.get("kind", "file")
    if not isinstance(relative, str) or not relative or relative.startswith("/") or "\\" in relative or any(p in ("", ".", "..") for p in relative.split("/")):
        raise PaceError(f"That item can't be {verb} here", code="bad_path")
    if kind not in ("file", "folder", "link"):
        raise PaceError("Choose a file or folder", code="bad_request")
    return relative, cluster.path(relative), kind


@contextlib.contextmanager
def _no_saves(app, cluster):
    """A save to the laptop can use a run shortcut rather than the physical folder, so wait for all of them."""
    with app.transfer_lock:
        if any(t.active and (t.cluster.host, t.cluster.username, t.cluster.port) ==
               (cluster.host, cluster.username, cluster.port)
               for session in app.sessions.values() for t in session.transfers.values()):
            raise PaceError("A save to your laptop is in progress", "Wait for it to finish or stop the save first.", code="busy")
        yield
    for session in app.sessions.values():
        session.status.clear()
        session.logs.clear()
        session.plots.clear()
        session.trends.clear()


def _change_item(cluster, args, done, failed):
    # Never repeated: a lost answer may still mean the change was made.
    source = (HERE / "remote.py").read_text(encoding="utf-8")
    out, _, status = cluster.run("python3 -c " + " ".join(map(shlex.quote, [source] + args)), timeout=180)
    try:
        result = json.loads(out.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise PaceError("PACE didn't confirm the change", "Refresh the file list before retrying.", code="failed") from None
    if status or not result.get(done):
        raise PaceError(result.get("title", failed), result.get("help", ""), code=result.get("code", "failed"), detail=result.get("detail", ""))
    return result


def delete_file(app, s, request, body):
    cluster = s.need()
    relative, path, kind = _chosen_item(cluster, body, "deleted")
    if kind == "folder" and body.get("confirmed_path") != relative:
        raise PaceError("Confirm the exact folder path before deleting its contents", code="confirm")
    with _no_saves(app, cluster):
        return _change_item(cluster, ["delete", cluster.scratch, path, kind], "deleted", "PACE couldn't delete the item")


def rename_file(app, s, request, body):
    cluster = s.need()
    relative, path, kind = _chosen_item(cluster, body, "renamed")
    name = str(body.get("name", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9_(][A-Za-z0-9_ .()+@=,-]{0,199}", name) or name.endswith("."):
        raise PaceError("That name can't be used", "Start with a letter or number. Use letters, numbers, spaces, dots, dashes and underscores.", code="field")
    if re.fullmatch(r"pace_runs/[^/]+", relative) and not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise PaceError("Runs can't have spaces or symbols in their folder names", "Use letters, numbers, dots, dashes and underscores.", code="field")
    with _no_saves(app, cluster):
        return _change_item(cluster, ["rename", cluster.scratch, path, kind, name], "renamed", "PACE couldn't rename the item")


# ---------------------------------------------------------------- saving to the laptop
def save_options(app, s, request, body):
    """How big each part of a save would be, so the person can decide before choosing a folder."""
    run, cluster = _one(s, request.path_params["run"]), s.need()
    asked = request.query_params.get("cases")
    known = {c["case"] for c in run["cases"]}
    cases = sorted({int(c) for c in asked.split(",")} & known) if asked else sorted(known)
    folder = cluster.path(f"{runs.RUNS}/{request.path_params['run']}")
    sizes = {}
    with cluster.sftp() as sftp:
        for part in ("solved", "plots", "numbers", "logs"):
            files = transfers.wanted_files(sftp, folder, cases, [part])
            sizes[part] = {"files": len(files), "size": sum(f[2] for f in files)}
    return {"parts": sizes, "folder": app.settings().get("save_folder", "")}


def choose_folder(app, s, request, body):
    folder = transfers.pick_folder(app.settings().get("save_folder", ""))
    if folder:
        app.remember(save_folder=folder)
    return {"folder": folder}


def save_run(app, s, request, body):
    run, cluster = _one(s, request.path_params["run"]), s.need()
    folder = str(body.get("folder", "")).strip()
    if not folder or not os.path.isabs(folder) or not os.path.isdir(folder):
        raise PaceError("Choose a folder on your laptop", "That folder doesn't exist.", code="field", detail="folder")
    known = {c["case"] for c in run["cases"]}
    cases = sorted({int(c) for c in body["cases"]} & known)
    remote = cluster.path(f"{runs.RUNS}/{request.path_params['run']}")
    with cluster.sftp() as sftp:
        files = transfers.wanted_files(sftp, remote, cases, body["include"])
    if not files:
        raise PaceError("There's nothing to save yet", "Solved files appear when a case finishes.")
    identity = run_identity(cluster, request.path_params["run"], run)
    app.remember(save_folder=folder)
    solved = sorted({int(f[1].split("/")[0][5:]) for f in files if f[1].lower().endswith(".sim")})
    def remember(t):
        if t.cases:
            app.saved_cases(t.run, {str(n): {"folder": str(t.destination), "stamp": t.destination_stamp, "files": {
                Path(local).name: size for _, local, size in t.files
                if local.startswith(f"case_{n}/") and local.lower().endswith(".sim")}} for n in t.cases}, identity=identity)
    with app.transfer_lock:
        if s.need() is not cluster:
            raise PaceError("PACE connection changed. Please try again.", code="signed_out")
        # Only reuse a folder that this exact run already reserved. Existing
        # (including legacy) folders with no provable owner are left alone.
        claims = app.data / ("save-destinations-practice" if app.practice else "save-destinations")
        target, stamp = transfers.reserve_destination(Path(folder), run["name"], identity, claims)
        check_destination(app, target)
        transfer = transfers.Transfer(cluster, run["name"], files, target, request.path_params["run"], solved, remember, len(run["cases"]), app.data / ("transfer-metadata-practice" if app.practice else "transfer-metadata"), destination_stamp=stamp)
        s.transfers[transfer.id] = transfer
        transfer.start()
    return {"transfer": transfer.as_dict()}


def check_destination(app, target):
    if any(t.active and t.destination.resolve() == target.resolve()
           for session in list(app.sessions.values()) for t in session.transfers.values()):
        raise PaceError("This destination is already being saved to", "Wait for that save to stop or finish.", code="busy")


def list_transfers(app, s, request, body):
    with app.transfer_lock:
        return {"transfers": [t.as_dict() for t in s.transfers.values()]}


def change_transfer(app, s, request, body):
    with app.transfer_lock:
        transfer = s.transfers.get(request.path_params["id"])
        if not transfer:
            raise PaceError("That save isn't listed any more", code="missing")
        action = body.get("action")
        if action == "cancel" and transfer.active:
            transfer.cancel()
        elif action == "resume" and transfer.state in ("failed", "cancelled"):
            cluster = s.need()
            if (cluster.host, cluster.username, cluster.port) != (transfer.cluster.host, transfer.cluster.username, transfer.cluster.port):
                raise PaceError("Sign in to the original PACE account to resume", code="signed_out")
            check_destination(app, transfer.destination)
            if transfer.destination_stamp is not None and not transfers.destination_matches(transfer.destination, transfer.destination_stamp):
                raise PaceError("The download folder has moved or changed", "Start a new save to a folder you choose.", code="changed")
            again = transfers.Transfer(cluster, transfer.title, transfer.files, transfer.destination, transfer.run, transfer.cases, transfer.on_finish, transfer.of, transfer.metadata_dir, destination_stamp=transfer.destination_stamp)
            del s.transfers[transfer.id]
            s.transfers[again.id] = again
            again.start()
        elif action == "clear" and not transfer.active:
            del s.transfers[transfer.id]
        elif action == "open" and transfer.state == "finished" and transfer.destination.is_dir():
            if os.name == "nt":
                os.startfile(transfer.destination)
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(transfer.destination)])
        else:
            raise PaceError("That action is not available for this save", code="busy")
        return {"transfer": transfer.as_dict()}


# ---------------------------------------------------------------- team presets
def list_presets(app, s, request, body):
    found = []
    with PRESET_LOCK:
        for path in sorted(PRESETS.glob("*.json")):
            try:
                if path.is_symlink():
                    continue
                preset = json.loads(path.read_text(encoding="utf-8"))
                found.append({"id": path.stem, "name": str(preset["name"]), "description": str(preset.get("description", "")),
                              "protected": path.stem in DEFAULT_PRESETS,
                              "spec": {k: v for k, v in preset["spec"].items() if k in runs.DEFAULTS and k not in ("name", "sim", "email", "planned", "folder")}})
            except (OSError, ValueError, KeyError, AttributeError, TypeError):
                continue
    found.sort(key=lambda p: (DEFAULT_PRESETS.index(p["id"]) if p["protected"] else len(DEFAULT_PRESETS), p["name"].casefold()))
    return {"presets": found}


def _preset_protected():
    raise PaceError("The built-in presets cannot be changed or removed", "Save a separate preset under a different name.", code="protected")


def save_preset(app, s, request, body):
    name = " ".join(str(body.get("name", "")).split())[:60]
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise PaceError("Give the preset a name", code="field", detail="preset_name")
    if slug in DEFAULT_PRESETS or name.casefold() in DEFAULT_PRESET_NAMES:
        _preset_protected()
    if not isinstance(body.get("spec"), dict):
        raise PaceError("The preset needs simulation settings")
    spec = {k: v for k, v in body["spec"].items() if k in runs.DEFAULTS and k not in ("name", "sim", "email", "planned", "folder")}
    spec = preset_import.validate_spec(spec)
    with PRESET_LOCK:
        path = PRESETS / f"{slug}.json"
        matching = []
        for candidate in PRESETS.glob("*.json"):
            if candidate.is_symlink():
                continue
            try:
                saved_name = json.loads(candidate.read_text(encoding="utf-8"))["name"]
                if isinstance(saved_name, str) and " ".join(saved_name.split()).casefold() == name.casefold():
                    matching.append(candidate)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        if len(matching) > 1 or (matching and path.exists() and path not in matching):
            raise PaceError("More than one preset matches that name", "Choose a different preset name.", code="field", detail="preset_name")
        if matching:
            path = matching[0]
        if path.stem in DEFAULT_PRESETS or path.is_symlink():
            _preset_protected()
        if path.exists() and body.get("replace") is not True:
            raise PaceError(f"There's already a preset called {name}", "Choose another name, or replace it.", code="exists")
        tmp = path.with_suffix(f".{secrets.token_hex(6)}.tmp")
        try:
            PRESETS.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"name": name, "description": " ".join(str(body.get("description", "")).split())[:200], "spec": spec}, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            raise PaceError("Couldn't save the preset", "Make sure the extracted Pace Manager folder is writable.") from exc
        finally:
            tmp.unlink(missing_ok=True)
        return {"id": path.stem}


def delete_preset(app, s, request, body):
    preset_id = body.get("id")
    if not isinstance(preset_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", preset_id):
        raise PaceError("Invalid preset")
    if preset_id in DEFAULT_PRESETS:
        _preset_protected()
    with PRESET_LOCK:
        path = PRESETS / f"{preset_id}.json"
        if not path.is_file() or path.is_symlink():
            raise PaceError("That preset no longer exists")
        try:
            path.unlink()
        except OSError as exc:
            raise PaceError("Couldn't remove the preset", "Make sure the extracted Pace Manager folder is writable.") from exc
    return {"ok": True}


async def import_preset_package(app, s, request):
    # Only read the bounded archive. No extraction, no execution and no PACE connection.
    size = 0
    limit = preset_import.MAX_ARCHIVE
    if int(request.headers.get("content-length") or 0) > limit:
        raise PaceError("This ZIP is larger than 256 MB", "Extract it and choose the script folder instead.", code="import")
    with tempfile.SpooledTemporaryFile(max_size=2*1024*1024) as source:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise PaceError("This ZIP is larger than 256 MB", "Extract it and choose the script folder instead.", code="import")
            await run_in_threadpool(source.write, chunk)
            app.last_seen = time.monotonic()
        source.seek(0)
        return await run_in_threadpool(preset_import.inspect_zip, source)


import_preset_package.raw = True


def import_preset_folder(app, s, request, body):
    return preset_import.inspect_folder(body)


def reread_package(app, s, request, body):
    return preset_import.reread(body)



def quit_app(app, s, request, body):
    disconnect(app, s, request, body)
    threading.Timer(0.4, app.quit).start()


# ---------------------------------------------------------------- putting it together
class FreshFiles(StaticFiles):
    """Serve the local interface without stale browser-cached assets."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def build(app):
    async def home(request):
        app.last_seen = time.monotonic()
        if not app.allowed_host(request):
            return Response("Not found", 404)
        key = request.query_params.get("key")
        if key and secrets.compare_digest(key, app.key):
            session_id = request.cookies.get(COOKIE)
            if session_id not in app.sessions:
                session_id = secrets.token_urlsafe(32)
                app.sessions[session_id] = Session()
            response = RedirectResponse("/", 303)
            response.set_cookie(COOKIE, session_id, httponly=True, samesite="strict")
            return response
        if app.session(request) is None:
            return HTMLResponse("<!doctype html><title>Pace</title><p style='font:18px sans-serif;margin:3em'>Open Pace from its shortcut to use this page.</p>", 403)
        page = (HERE / "static" / "index.html").read_text(encoding="utf-8")
        theme = app.settings().get("theme")
        if theme in ("light", "dark"):                          # set before the page draws, so it never flashes
            page = page.replace('<html lang="en">', f'<html lang="en" data-theme="{theme}">', 1)
        return HTMLResponse(page, headers={
            "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-ancestors 'none'"})

    r = lambda path, handler, *methods: Route("/api" + path, app.api(handler), methods=list(methods) or ["GET"])
    return Starlette(routes=[
        Route("/", home),
        r("/state", state), r("/reachable", reachable, "POST"), r("/connect", connect, "POST"), r("/disconnect", disconnect, "POST"),
        r("/settings", save_settings, "POST"), r("/quit", quit_app, "POST"),
        r("/runs", list_runs), r("/runs", submit_run, "POST"), r("/check", check_run, "POST"), r("/preview", preview_run, "POST"), r("/adopt", adopt_run, "POST"),
        r("/runs/{run}", get_run), r("/runs/{run}/stop", stop_run, "POST"), r("/runs/{run}/restart", restart_run, "POST"),
        r("/runs/{run}/results.csv", results_csv), r("/runs/{run}/cases/{case:int}", get_case), r("/runs/{run}/cases/{case:int}/log", get_log), r("/runs/{run}/cases/{case:int}/plot", get_plot),
        r("/runs/{run}/save", save_options), r("/runs/{run}/save", save_run, "POST"),
        r("/choose-folder", choose_folder, "POST"), r("/transfers", list_transfers), r("/transfers/{id}", change_transfer, "POST"),
        r("/files", list_files), r("/sims", find_sims), r("/results-folders", find_results), r("/files/rename", rename_file, "POST"), r("/upload", upload, "POST"), r("/download", download), r("/files/delete", delete_file, "POST"),
        r("/presets", list_presets), r("/presets", save_preset, "POST"),
        r("/presets/delete", delete_preset, "POST"), r("/presets/import-package", import_preset_package, "POST"),
        r("/presets/import-folder", import_preset_folder, "POST"), r("/presets/reread", reread_package, "POST"),
        Mount("/static", FreshFiles(directory=HERE / "static")),
    ])
