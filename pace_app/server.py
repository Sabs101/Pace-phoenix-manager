"""The app's local web server. It listens only on this computer.

Screens live in static/. Everything they need comes from the /api addresses below.
"""
import functools
import json
import mimetypes
import os
import posixpath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import engine, failures, runs, transfers
from .cluster import DEFAULT_HOST, Cluster, PaceError, exists, read_text

HERE = Path(__file__).resolve().parent
PRESETS = HERE.parent / "presets"
COOKIE = "pace_session"
mimetypes.add_type("text/javascript", ".js")      # some Windows setups call these plain text, and browsers then refuse them


class Session:
    """One person's sign-in and what the app remembers for them while it is open."""

    def __init__(self):
        self.cluster = None
        self.transfers = {}
        self.logs = {}                      # (run, case) -> parsed solver log, so only new lines are read
        self.status = {}                    # run id or "" -> (time, data)
        self.lock = threading.Lock()

    def need(self):
        if not self.cluster or not self.cluster.connected:
            raise PaceError("You're signed out of PACE", "Sign in again to see your runs. They keep going without you.", code="signed_out")
        return self.cluster


class App:
    def __init__(self, data_dir=None, practice_port=None):
        self.data = Path(data_dir or Path.home() / ".pace-app")
        self.practice = practice_port
        self.key = secrets.token_urlsafe(32)
        self.sessions = {}
        self.last_seen = time.monotonic()
        self.quit = lambda: None
        self.saved_lock = threading.Lock()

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
    def saved_cases(self, run_id, add=None):
        """{case: folder} for a run, leaving out folders that have since been moved or deleted."""
        path = self.data / "saved-cases.json"
        with self.saved_lock:
            try:
                everything = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                everything = {}
            if add:
                everything.setdefault(run_id, {}).update(add)
                path.write_text(json.dumps(everything, indent=1), encoding="utf-8")
        return {n: folder for n, folder in everything.get(run_id, {}).items() if os.path.isdir(os.path.join(folder, f"case_{n}"))}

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
            "host": saved.get("host", DEFAULT_HOST), "theme": saved.get("theme", "system"), "defaults": runs.DEFAULTS, "stages": engine.rbv_default_stages(),
            "rbv_table": engine.rbv_file("userParamsSweep.csv")}


def _cluster(app, body):
    host = (body.get("host") or app.settings().get("host") or DEFAULT_HOST).strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise PaceError("That server name isn't valid", code="field", detail="host")
    if app.practice:
        return Cluster(body.get("username") or "student", "127.0.0.1", app.practice, app.data / "known_hosts_practice")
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
    s.logs.clear(), s.status.clear()
    if old:
        old.close()
    saved = app.settings()
    app.remember(username=username, host=cluster.host if not app.practice else saved.get("host", DEFAULT_HOST),
                 email=saved.get("email") or f"{username}@gatech.edu")


def disconnect(app, s, request, body):
    if any(t.state == "copying" for t in s.transfers.values()) and body.get("anyway") is not True:
        raise PaceError("A save is still going", "This pauses it. You can carry on from the same point later.", code="busy")
    if s.cluster:
        s.cluster.close()
    s.cluster = None
    s.logs.clear(), s.status.clear()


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
    return {"runs": slim, "now": data["now"], "queue_problem": data["queue_problem"], "others": data.get("others", [])}


def _one(s, run_id):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", run_id):
        raise PaceError("That run doesn't exist", code="missing")
    found = _status(s, run_id)["runs"]
    if not found:
        raise PaceError("That run doesn't exist on PACE any more", code="missing")
    return found[0]


def get_run(app, s, request, body):
    run = dict(_one(s, request.path_params["run"]))
    spec = run.get("spec") or {}
    run["saved"] = app.saved_cases(request.path_params["run"])
    run["table"] = {"columns": spec.get("columns", []), "rows": spec.get("rows", [])} if run["kind"] in ("sweep", "rbv") else None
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
    out = {"case": case, "plots": None, "lines": [], "source": "", "failure": None, "reports": {}, "warning": "", "ignored": []}
    with cluster.sftp() as sftp:
        try:
            entries = sftp.listdir_attr(folder)
        except IOError:
            return out
        logs = [a for a in entries if re.fullmatch(r"starccm_.*\.log", a.filename)]
        slurm = sorted((a for a in entries if re.fullmatch(r"slurm-.*\.out", a.filename)), key=lambda a: a.st_mtime)
        if logs:
            history = engine.update_case_history(sftp, folder, logs, s.logs.get((run_id, number)))
            s.logs[(run_id, number)] = history
            while len(s.logs) > 30:
                s.logs.pop(next(iter(s.logs)))
            out["plots"] = plot_data(history["df"])
            out["lines"], out["source"] = history["tail"].splitlines()[-25:], history["name"]
            if history["unresolved_headers"]:
                out["warning"] = "Some solver rows had an unusual layout and were left out of the plots."
        elif slurm:
            out["lines"], out["source"] = read_text(sftp, f"{folder}/{slurm[-1].filename}", 8000).splitlines()[-25:], slurm[-1].filename
        if logs and run["kind"] == "rbv":                       # these scripts carry on past a wrong name, so say it here
            first = min(logs, key=lambda a: a.st_mtime)
            with sftp.open(f"{folder}/{first.filename}", "rb") as f:
                ignored = re.findall(r"CSV column '([^']+)' matches no global parameter", f.read(200_000).decode("utf-8", "replace"))
            out["ignored"] = list(dict.fromkeys(ignored))
        if any(a.filename == "reports.out" for a in entries):
            out["reports"] = engine.parse_reports(read_text(sftp, f"{folder}/reports.out"))
        if case["state"] == "failed":
            text = ""
            if slurm:
                text += read_text(sftp, f"{folder}/{slurm[-1].filename}", 60_000)
            if logs:
                newest = max(logs, key=lambda a: a.st_mtime)
                text += "\n" + read_text(sftp, f"{folder}/{newest.filename}", 400_000)
            out["failure"] = failures.explain(text, (case.get("job") or {}).get("state", ""))
    return out


def plot_data(df, points=700):
    """The residual table as plain lists, thinned for drawing but always keeping the newest row."""
    if df is None or df.empty:
        return None
    step = max(1, len(df) // points)
    thin = df.iloc[::step]
    if thin.index[-1] != df.index[-1]:
        thin = engine.pd.concat([thin, df.iloc[[-1]]])
    clean = lambda values: [None if v != v else float(f"{v:.5g}") for v in values]
    series = lambda want: {c: clean(thin[c]) for c in thin.columns if engine.is_solver_residual(c) == want}
    return {"iterations": [int(i) for i in thin.index], "residuals": series(True), "forces": series(False)}


def get_log(app, s, request, body):
    run_id, number = request.path_params["run"], int(request.path_params["case"])
    cluster = s.need()
    _one(s, run_id)
    folder = cluster.path(f"{runs.RUNS}/{run_id}/case_{number}")
    lines = min(5000, max(20, int(request.query_params.get("lines", 500))))
    with cluster.sftp() as sftp:
        names = sorted((a for a in sftp.listdir_attr(folder) if re.fullmatch(r"(starccm_.*\.log|slurm-.*\.out)", a.filename)), key=lambda a: a.st_mtime)
        if not names:
            return {"name": "", "lines": [], "names": []}
        wanted = request.query_params.get("name") or next((a.filename for a in reversed(names) if a.filename.startswith("starccm")), names[-1].filename)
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
    run_id = runs.submit(s.need(), spec)
    s.status.clear()
    app.remember(email=spec["email"])
    return {"run": run_id}


def stop_run(app, s, request, body):
    runs.stop(s.need(), request.path_params["run"], body.get("case"))
    s.status.clear()


def restart_run(app, s, request, body):
    run = _one(s, request.path_params["run"])
    cases = body.get("cases") or [c["case"] for c in run["cases"] if c["state"] in ("failed", "stopped")]
    busy = [c["case"] for c in run["cases"] if c["case"] in cases and c["state"] not in ("failed", "stopped")]
    if busy:
        raise PaceError("That case is already running or finished")
    if (run.get("spec") or {}).get("queue") == "inferno" and body.get("paid_ok") is not True:
        raise PaceError("Confirm the paid queue first", "inferno charges the team's account.", code="paid")
    runs.restart(s.need(), request.path_params["run"], cases, body)
    s.status.clear()


def adopt_run(app, s, request, body):
    run_id = runs.adopt(s.need(), str(body["folder"]))
    s.status.clear()
    return {"run": run_id}


def results_csv(app, s, request, body):
    """Every case's settings and results in one table, ready for a spreadsheet."""
    run_id = request.path_params["run"]
    run, cluster = _one(s, run_id), s.need()
    spec, rows = run.get("spec") or {}, []
    with cluster.sftp() as sftp:
        for case in run["cases"]:
            n = case["case"]
            row = {"case": n, "status": case["label"]}
            if run["kind"] in ("sweep", "rbv") and n < len(spec.get("rows", [])):
                row.update(zip(spec["columns"], spec["rows"][n]))
            path = cluster.path(f"{runs.RUNS}/{run_id}/case_{n}/reports.out")
            if exists(sftp, path):
                row.update(engine.parse_reports(read_text(sftp, path)))
            rows.append(row)
    text = engine.pd.DataFrame(rows).to_csv(index=False)
    name = transfers.safe_name(run["name"]).encode("ascii", "replace").decode().replace("?", "_")
    return Response(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name} results.csv"'})


# ---------------------------------------------------------------- files on PACE
def list_files(app, s, request, body):
    cluster = s.need()
    relative = request.query_params.get("path", "")
    with cluster.sftp() as sftp:
        try:
            entries = sftp.listdir_attr(cluster.path(relative))
        except IOError as exc:
            raise PaceError("That folder doesn't exist any more", code="missing") from exc
    items = [{"name": a.filename, "folder": stat.S_ISDIR(a.st_mode), "size": a.st_size, "changed": a.st_mtime}
             for a in entries if not a.filename.startswith(".")]
    items.sort(key=lambda i: (not i["folder"], i["name"].lower()))
    return {"path": relative.strip("/"), "full_path": cluster.path(relative), "items": items}


def find_sims(app, s, request, body):
    """.sim files worth starting a run from: uploads, and anything near the top of scratch."""
    cluster, found = s.need(), []
    with cluster.sftp() as sftp:
        for folder, depth in ((runs.SIMS, 0), ("", 1)):
            stack = [(folder, depth)]
            while stack:
                here, left = stack.pop()
                try:
                    entries = sftp.listdir_attr(cluster.path(here))
                except IOError:
                    continue
                for a in entries:
                    path = posixpath.join(here, a.filename)
                    if stat.S_ISDIR(a.st_mode):
                        if left and not a.filename.startswith(".") and a.filename not in (runs.RUNS, runs.SIMS) and len(stack) < 60:
                            stack.append((path, left - 1))
                    elif a.filename.lower().endswith(".sim") and not re.search(r"@|_checkpoint|_solved|^saving_", a.filename):
                        found.append({"path": path, "name": a.filename, "size": a.st_size, "changed": a.st_mtime})
    unique = {f["path"]: f for f in found}
    return {"sims": sorted(unique.values(), key=lambda f: -f["changed"])[:200]}


async def upload(app, s, request):
    """Stream a file from the browser straight to PACE, without keeping a copy on the laptop's disk."""
    cluster = s.need()
    name = re.sub(r"[^A-Za-z0-9_.()+ -]+", "_", posixpath.basename(request.query_params.get("name", "").replace("\\", "/"))).strip(" .")
    folder = request.query_params.get("folder", runs.SIMS)
    expected = int(request.headers.get("content-length") or -1)
    if not name:
        raise PaceError("That file name can't be used on PACE")
    target = cluster.path(f"{folder}/{name}")
    part = f"{target}.{secrets.token_hex(3)}.uploading"
    manager = cluster.sftp(timeout=120)
    sftp = await run_in_threadpool(manager.__enter__)
    done = 0
    try:
        def begin():
            if not exists(sftp, cluster.path(folder)):
                sftp.mkdir(cluster.path(folder))
            if exists(sftp, target) and request.query_params.get("replace") != "1":
                raise PaceError(f"{name} is already on PACE", "Use the copy that's there, or replace it.", code="exists", detail=posixpath.join(folder, name))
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
        await run_in_threadpool(sftp.posix_rename, part, target)
        return {"path": posixpath.join(folder, name), "name": name, "size": size}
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
    manager = cluster.sftp(timeout=120)
    sftp = manager.__enter__()
    try:
        size = sftp.stat(path).st_size
        f = sftp.open(path, "rb")
        f.prefetch(size)
    except IOError as exc:
        manager.__exit__(None, None, None)
        raise PaceError("That file doesn't exist any more", code="missing") from exc

    def blocks():
        try:
            while block := f.read(1 << 20):
                app.last_seen = time.monotonic()
                yield block
        finally:
            f.close()
            manager.__exit__(None, None, None)
    name = re.sub(r'[^A-Za-z0-9_.()+ -]+', "_", posixpath.basename(path))
    return StreamingResponse(blocks(), media_type="application/octet-stream",
                             headers={"Content-Length": str(size), "Content-Disposition": f'attachment; filename="{name}"'})


def delete_file(app, s, request, body):
    cluster = s.need()
    relative = str(body["path"]).strip("/")
    path = cluster.path(relative)
    if not relative or path == cluster.scratch:
        raise PaceError("That can't be deleted here")
    with cluster.sftp() as sftp:
        if stat.S_ISDIR(sftp.stat(path).st_mode):
            raise PaceError("Folders can't be deleted here", "Open the folder and delete the files inside it.")
        sftp.remove(path)


# ---------------------------------------------------------------- saving to the laptop
def save_options(app, s, request, body):
    """How big each part of a save would be, so the person can decide before choosing a folder."""
    run, cluster = _one(s, request.path_params["run"]), s.need()
    asked = request.query_params.get("cases")
    cases = [int(c) for c in asked.split(",")] if asked else [c["case"] for c in run["cases"]]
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
    cases = [int(c) for c in body["cases"] if int(c) in known]
    remote = cluster.path(f"{runs.RUNS}/{request.path_params['run']}")
    with cluster.sftp() as sftp:
        files = transfers.wanted_files(sftp, remote, cases, body["include"])
    if not files:
        raise PaceError("There's nothing to save yet", "Solved files appear when a case finishes.")
    total, free = sum(f[2] for f in files), shutil.disk_usage(folder).free
    if total > free - 200e6:
        raise PaceError(f"That folder doesn't have enough space", f"This needs {runs.human(total)}, and {runs.human(free)} is free.", code="space")
    target = Path(folder) / transfers.safe_name(run["name"])
    if any(t.state == "copying" and t.destination == target for t in s.transfers.values()):
        raise PaceError("This run is already being saved there")
    app.remember(save_folder=folder)
    solved = sorted({int(f[1].split("/")[0][5:]) for f in files if f[1].endswith(".sim")})
    remember = lambda t: t.cases and app.saved_cases(t.run, {str(n): str(t.destination) for n in t.cases})
    transfer = transfers.Transfer(cluster, run["name"], files, target, request.path_params["run"], solved, remember, len(run["cases"])).start()
    s.transfers[transfer.id] = transfer
    return {"transfer": transfer.as_dict()}


def list_transfers(app, s, request, body):
    return {"transfers": [t.as_dict() for t in s.transfers.values()]}


def change_transfer(app, s, request, body):
    transfer = s.transfers.get(request.path_params["id"])
    if not transfer:
        raise PaceError("That save isn't listed any more", code="missing")
    action = body.get("action")
    if action == "cancel":
        transfer.cancel()
    elif action == "resume" and transfer.state in ("failed", "cancelled"):
        again = transfers.Transfer(s.need(), transfer.title, transfer.files, transfer.destination, transfer.run, transfer.cases, transfer.on_finish, transfer.of).start()
        del s.transfers[transfer.id]
        s.transfers[again.id] = again
    elif action == "clear" and transfer.state != "copying":
        del s.transfers[transfer.id]
    elif action == "open" and transfer.destination.is_dir():
        if os.name == "nt":
            os.startfile(transfer.destination)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(transfer.destination)])


# ---------------------------------------------------------------- team presets
def list_presets(app, s, request, body):
    found = []
    for path in sorted(PRESETS.glob("*.json")):
        try:
            preset = json.loads(path.read_text(encoding="utf-8"))
            found.append({"id": path.stem, "name": str(preset["name"]), "description": str(preset.get("description", "")),
                          "spec": {k: v for k, v in preset["spec"].items() if k in runs.DEFAULTS}})
        except (OSError, ValueError, KeyError, AttributeError):
            continue                        # one bad file shouldn't hide the rest
    return {"presets": found}


def save_preset(app, s, request, body):
    name = " ".join(str(body.get("name", "")).split())[:60]
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise PaceError("Give the preset a name", code="field", detail="preset_name")
    path = PRESETS / f"{slug}.json"
    if path.exists() and body.get("replace") is not True:
        raise PaceError(f"There's already a preset called {name}", "Choose another name, or replace it.", code="exists")
    # A preset is for everyone, so it leaves out the person's own details.
    spec = {k: v for k, v in body["spec"].items() if k in runs.DEFAULTS and k not in ("name", "sim", "email", "planned") and v != runs.DEFAULTS[k]}
    PRESETS.mkdir(exist_ok=True)
    path.write_text(json.dumps({"name": name, "description": " ".join(str(body.get("description", "")).split())[:200], "spec": spec}, indent=2) + "\n", encoding="utf-8")
    return {"id": slug}


def quit_app(app, s, request, body):
    disconnect(app, s, request, body)
    threading.Timer(0.4, app.quit).start()


# ---------------------------------------------------------------- putting it together
class FreshFiles(StaticFiles):
    """Browsers check for a newer copy each time, so an update from GitHub shows up straight away."""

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
        r("/runs/{run}/results.csv", results_csv), r("/runs/{run}/cases/{case:int}", get_case), r("/runs/{run}/cases/{case:int}/log", get_log),
        r("/runs/{run}/save", save_options), r("/runs/{run}/save", save_run, "POST"),
        r("/choose-folder", choose_folder, "POST"), r("/transfers", list_transfers), r("/transfers/{id}", change_transfer, "POST"),
        r("/files", list_files), r("/sims", find_sims), r("/upload", upload, "POST"), r("/download", download), r("/files/delete", delete_file, "POST"),
        r("/presets", list_presets), r("/presets", save_preset, "POST"),
        Mount("/static", FreshFiles(directory=HERE / "static")),
    ])
