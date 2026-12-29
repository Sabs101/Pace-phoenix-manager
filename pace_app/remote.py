"""Runs ON PACE, not on the laptop: the app sends this file as `python3 -c`.

It uses only the standard library and stays compatible with old Python 3 versions.
    status <folder holding the runs> [run id]     the state of every run in one trip; only reads
    delete <scratch> <path> <file|folder|link>    remove one confirmed item
"""
import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time


def command(args):
    try:
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = p.communicate()
        return (out.decode("utf-8", "replace"), "") if p.returncode == 0 else ("", err.decode("utf-8", "replace").strip())
    except OSError as exc:
        return "", str(exc)


def text(path, last=None):
    try:
        with open(path, "rb") as f:
            if last:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - last))
            return f.read().decode("utf-8", "replace")
    except (IOError, OSError):
        return ""


def stamp(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def order(job_id):
    return int(re.match(r"\d+", job_id).group())


def live_jobs(user):
    return command(["squeue", "-h", "-r", "-u", user, "-o", "%i|%j|%T|%M|%Z|%R"])


def past_jobs(user, wanted):
    """Slurm's accounting database is slow and shared by all of PACE, so ask only about the
    jobs that matter. wanted is a list of job ids, or None for everything in the last 30 days."""
    if wanted is not None and not wanted:
        return "", ""
    which = ["-S", "now-30days", "-u", user] if wanted is None or len(wanted) > 1000 else ["-j", ",".join(wanted)]
    return command(["sacct", "-X", "-n", "-P"] + which + ["-o", "JobID,JobName,State,Elapsed,WorkDir"])


def jobs_by_case(queue, history=""):
    """{(run folder, case number): newest job}, from the live queue and Slurm's history,
    plus every job in the queue right now."""
    found, watchers, queued = {}, set(), []
    for live, out in ((False, history), (True, queue)):
        for line in out.splitlines():
            parts = line.split("|", 5)
            if len(parts) < 5:
                continue
            job, name, state, elapsed, folder = parts[:5]
            if live:
                queued.append({"id": job, "name": name, "state": state.split()[0].rstrip("+"), "elapsed": elapsed,
                               "folder": os.path.realpath(folder)})
            m = re.match(r"^\d+_(\d+)$", job)
            if not m:
                continue
            key = (os.path.realpath(folder), int(m.group(1)))
            if name.startswith("pace-recover") or name == "pace-rbv-recovery":
                if live:
                    watchers.add(key)
                continue
            old = found.get(key)
            if old is None or live or order(job) > order(old["id"]):
                found[key] = {"id": job, "state": state.split()[0].rstrip("+"), "elapsed": elapsed, "live": live,
                              "reason": parts[5] if live and len(parts) > 5 else ""}
    return found, watchers, queued


def inside(path, scratch):
    """path relative to the scratch folder, with / between folders, or "" if it's elsewhere."""
    try:
        rel = os.path.relpath(path, scratch)
    except ValueError:
        return ""
    return "" if rel == "." or rel.startswith("..") else rel.replace(os.sep, "/")


def others(queued, known, scratch):
    """Jobs in the queue that aren't part of any run the app lists, grouped by the folder they run in."""
    groups = {}
    for job in queued:
        if job["folder"] in known or job["name"].startswith("pace-recover") or job["name"] == "pace-rbv-recovery":
            continue
        group = groups.setdefault(job["folder"], {"path": job["folder"], "jobs": []})
        group["jobs"].append({k: job[k] for k in ("id", "name", "state", "elapsed")})
    for group in groups.values():
        # The original app ran jobs in the results folder, or one level above it in Results/.
        found = next((d for d in (group["path"], os.path.join(group["path"], "Results"))
                      if glob.glob(os.path.join(d, "case_[0-9]*"))), "")
        group["where"] = inside(group["path"], scratch) or group["path"]
        group["add"] = inside(found, scratch) if found else ""      # a results folder the app can list
    return sorted(groups.values(), key=lambda g: g["path"])


PROGRESS = re.compile(r"\[(?:pace|progress)\] iteration (\d+) (?:of|/) (\d+)(?:.*about ([\d.]+) h left)?")


def not_numbers(d):
    """Names of the reports whose final value is NaN or infinite. A report that simply
    couldn't be evaluated (unit ERROR or MISSING) says nothing about the solution."""
    bad = []
    for line in text(os.path.join(d, "reports.out"), 200000).splitlines():
        parts = [p.strip() for p in line.rsplit(",", 2)]
        if len(parts) == 3 and parts[2] not in ("ERROR", "MISSING") and parts[1].lower().lstrip("+-") in ("nan", "inf", "infinity"):
            bad.append(parts[0])
    return bad


def sweep_points(d, spec):
    """(angles solved, angles planned or None) for a continuation case, from the file its macro appends to."""
    try:
        first, last, step = spec.get("beta_start"), float(spec["beta_end"]), float(spec["beta_step"])
    except (KeyError, TypeError, ValueError):
        first = last = step = None
    lines = text(os.path.join(d, "beta_results.csv")).splitlines()
    header = lines[0].split(",") if lines else []
    done, baseline = set(), None
    for line in lines[1:]:
        cells = line.split(",")
        try:
            angle, status = round(float(cells[header.index("beta")]), 6), cells[header.index("status")]
        except (ValueError, IndexError):
            continue
        if status == "baseline":
            baseline = angle if baseline is None else baseline
        elif status in ("converged", "fixed_iterations"):
            done.add(angle)
    total = None
    if step:
        if first not in (None, ""):
            total = int(round((last - float(first)) / step)) + 1
        elif baseline is not None:
            total = int(round((last - baseline) / step))
    return len(done), total


def case_state(folder, number, kind="existing", strict=False, spec=None, brief=False):
    d = os.path.join(folder, "case_%d" % number)
    info = {"case": number}
    stage = text(os.path.join(d, "pace_stage.txt")).split("\n")
    info["stage"] = stage[0].strip()
    info["stage_at"] = stamp(os.path.join(d, "pace_stage.txt"))
    for line in stage[1:]:
        if line.startswith("from="):
            info["from"] = int(line[5:])
    flags = ["case_finished.flag", "sweep_finished.flag"] + ([] if strict or info["stage"] else ["reports.out"])
    marked = any(os.path.exists(os.path.join(d, f)) for f in flags)
    info["submission_pending"] = os.path.isfile(os.path.join(d, ".pace_submit_pending"))
    info["last_job"] = text(os.path.join(d, ".pace_last_job")).strip()
    info["watcher_missing"] = os.path.isfile(os.path.join(d, ".pace_watcher_missing"))
    count = text(os.path.join(d, "resubmit_count")).strip()
    info["restarts"] = int(count) if count.isdigit() else 0
    def nonempty(path):
        try:
            return os.path.isfile(path) and os.path.getsize(path) > 0
        except OSError:
            return False
    if kind in ("rbv", "scripts"):
        candidates = [p for p in glob.glob(os.path.join(d, "*@*.sim")) if re.search(r"@\d+\.sim$", p)]
    elif kind == "continuation":
        candidates = glob.glob(os.path.join(d, "*_beta.sim"))
    else:
        candidates = glob.glob(os.path.join(d, "*_checkpoint.sim"))
    info["checkpoint"] = any(nonempty(p) for p in candidates if not os.path.basename(p).startswith("saving_"))
    logs = [(stamp(p) or 0, p) for p in glob.glob(os.path.join(d, "starccm_*.log"))]
    if logs and kind == "continuation":
        info["log_at"] = max(logs)[0]
        info["stage"] = info["stage"] or "solving"               # its macro doesn't write a stage file
        done, total = sweep_points(d, spec or {})
        info["points"], info["points_total"] = done, total
    elif logs and not (brief and marked):                        # the list doesn't show a finished case's iterations
        info["log_at"], newest = max(logs)
        hits = PROGRESS.findall(text(newest, 40000))
        if hits:
            info["iteration"], info["iterations"] = int(hits[-1][0]), int(hits[-1][1])
            if hits[-1][2]:
                info["hours_left"] = float(hits[-1][2])
    files = []
    for pattern in ("*_solved.sim", "*_meshed.sim", "*_beta.sim"):
        for p in glob.glob(os.path.join(d, pattern)):
            try:
                if not os.path.basename(p).startswith("saving_") and nonempty(p):
                    files.append({"name": os.path.basename(p), "size": os.path.getsize(p)})
            except OSError:
                pass
    info["results"] = files
    if strict:
        expected = ("case_beta.sim" if kind == "continuation" else
                    "case%d_%s.sim" % (number, "meshed" if kind == "mesh" else "solved"))
        saved = any(f["name"] == expected for f in files)
    else:
        saved = bool(files)
    info["finished"] = marked and saved
    info["result_missing"] = marked and not saved
    info["invalid"] = not_numbers(d) if info["finished"] else []
    return info


def status(root, only=""):
    user = os.environ.get("USER") or command(["id", "-un"])[0].strip()
    queue, problem = live_jobs(user)
    runs, known = [], set()
    scratch = os.path.realpath(os.path.dirname(os.path.normpath(root)))
    for manifest in glob.glob(os.path.join(root, only or "*", "run.json")):
        folder = os.path.realpath(os.path.dirname(manifest))
        try:
            run = json.loads(text(manifest))
        except ValueError:
            continue
        run["id"] = os.path.basename(os.path.dirname(manifest))
        run["full_path"] = folder
        run["where"] = inside(folder, scratch) or folder
        known.add(folder)
        run["_folder"] = folder
        run["_states"] = [case_state(folder, number, run.get("kind", "existing"), bool(run.get("spec")), run.get("spec"), not only)
                          for number in run.get("cases", [])]
        runs.append(run)

    # Only cases that are neither finished nor in the queue need Slurm's history, plus
    # their finished neighbours, whose run times are used to estimate the time left.
    live = jobs_by_case(queue)[0]
    wanted = []
    for run in runs:
        states = run["_states"]
        if all(c["finished"] for c in states):
            continue
        for c in states:
            if (run["_folder"], c["case"]) in live:
                continue
            if re.match(r"^\d+_\d+$", c["last_job"]):
                wanted.append(c["last_job"])
            elif not c["finished"] and wanted is not None:
                wanted = None                                    # started before the app kept receipts
                break
        if wanted is None:
            break
    history, err = past_jobs(user, wanted)
    problem = problem or err
    jobs, watchers, queued = jobs_by_case(queue, history)

    for run in runs:
        folder, states = run.pop("_folder"), run.pop("_states")
        stop = stamp(os.path.join(folder, ".pace_stop_all"))
        cases = []
        for case in states:
            number = case["case"]
            case["job"] = jobs.get((folder, number))
            receipt = case.get("last_job", "")
            if re.fullmatch(r"\d+_\d+", receipt) and (not case["job"] or order(case["job"]["id"]) < order(receipt)):
                # Accounting can lag behind a submission or a recovery. Do not
                # present an older, failed job as the current attempt.
                case["job"] = None
                case["submission_pending"] = True
            job = case["job"] or {}
            if job.get("state") == "FAILED" and re.fullmatch(r"\d+_\d+", job.get("id", "")):
                stdout = text(os.path.join(folder, "case_%d" % number, "slurm-" + job["id"] + ".out"), 60000)
                latest = re.split(r"(?m)^(?:Begin Slurm Prolog:|PACE_ATTEMPT job=)", stdout)[-1]
                case["startup_failed"] = bool(re.search(r"machinefile generation failed|srun:\s*fatal:.*mutually exclusive", latest, re.I))
            case["watched"] = (folder, number) in watchers
            started = stamp(os.path.join(folder, "case_%d" % number, ".pace_recovery_start"))
            case_stop = stamp(os.path.join(folder, ".pace_stop_case_%d" % number))
            latest_stop = max(stop or 0, case_stop or 0)
            case["stopped"] = bool(latest_stop and (not started or latest_stop > started))
            cases.append(case)
        run["cases"] = cases
    print(json.dumps({"now": time.time(), "runs": runs, "queue_problem": problem,
                      "others": [] if only else others(queued, known, scratch)}))


# ---------------------------------------------------------------- deleting
# Never follow a link. Refuse folders that active jobs use, and refuse if the queue can't be checked.
def refuse(title, help="", code="bad_path"):
    raise ValueError(json.dumps({"title": title, "help": help, "code": code}))


def within(path, parent):
    try:
        return os.path.commonpath([path, parent]) == parent
    except ValueError:
        return False


def remove(root, requested, expected):
    root = os.path.realpath(root)
    # Resolve only the parent: deleting a symlink unlinks it, not its target.
    parent = os.path.realpath(os.path.dirname(requested))
    path = os.path.join(parent, os.path.basename(requested))
    if not within(path, root) or path == root:
        refuse("That item is outside your scratch folder")
    if path in [os.path.join(root, name) for name in ("pace_runs", "pace_sims")]:
        refuse("This top-level Pace folder is protected", "Open it and delete individual items instead.")
    try:
        initial = os.lstat(path)
        mode = initial.st_mode
    except FileNotFoundError:
        refuse("That item no longer exists", "Refresh the file list.", "missing")
    kind = "link" if stat.S_ISLNK(mode) else "folder" if stat.S_ISDIR(mode) else "file"
    if expected != kind:
        refuse("The selected item has changed", "Refresh the file list and confirm again.", "changed")

    # Query the live queue directly, including pending jobs, jobs from other
    # apps, and the recovery watcher. Do not rely on cached dashboard states.
    try:
        user = os.environ.get("USER") or subprocess.check_output(["id", "-un"]).decode().strip()
        q = subprocess.run(["squeue", "-h", "-r", "-u", user, "-o", "%i|%Z"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if q.returncode != 0:
            raise OSError("squeue failed")
        for line in q.stdout.decode("utf-8", "replace").splitlines():
            if not line.strip():
                continue
            job, sep, workdir = line.partition("|")
            if not sep or not os.path.isabs(workdir):
                raise OSError("unknown work directory")
            workdir = os.path.realpath(workdir)
            target = os.path.realpath(path)
            if (within(path, workdir) or within(workdir, path) or
                    within(target, workdir) or within(workdir, target)):
                refuse("A running or queued job uses this location",
                       "Stop the job or wait for it and any recovery jobs to finish, then try again.", "busy")
    except (OSError, subprocess.SubprocessError):
        refuse("Couldn't verify that the folder is idle", "PACE's queue must be reachable before deleting. Try again.", "busy")

    # rmtree on POSIX unlinks descendant symlinks instead of following them.
    # Refuse a folder delete if its identity changed between check and delete.
    current = os.lstat(path)
    if (current.st_dev, current.st_ino, stat.S_IFMT(current.st_mode)) != (initial.st_dev, initial.st_ino, stat.S_IFMT(mode)):
        refuse("The selected item has changed", "Refresh and confirm again.", "changed")
    if kind == "folder":
        # An in-progress upload would otherwise lose its destination mid-copy.
        for here, dirs, files in os.walk(path, followlinks=False):
            if any(name.endswith(".uploading") for name in files):
                refuse("This folder contains an unfinished upload",
                       "Wait for the upload to finish, or remove the abandoned upload file before retrying.", "busy")
        # Record direct run shortcuts pointing into the deleted subtree while
        # they can still be resolved. Remove only these links after success.
        index = os.path.join(root, "pace_runs")
        aliases = []
        if os.path.isdir(index) and not os.path.islink(index):
            for name in os.listdir(index):
                alias = os.path.join(index, name)
                if os.path.islink(alias) and within(os.path.realpath(alias), path):
                    aliases.append((alias, os.readlink(alias)))
        shutil.rmtree(path)
        for alias, destination in aliases:
            if os.path.islink(alias) and os.readlink(alias) == destination:
                os.unlink(alias)
    else:
        os.unlink(path)
    return {"deleted": kind}


def delete(*args):
    try:
        result = remove(*args)
    except ValueError as exc:
        try:
            result = json.loads(str(exc))
        except ValueError:
            result = {"title": "Couldn't delete the item", "help": "Refresh the file list and try again.", "code": "delete_failed"}
    except OSError as exc:
        result = {"title": "PACE couldn't finish deleting the item",
                  "help": "Some files may have been removed. Refresh the file list before retrying.",
                  "code": "delete_failed", "detail": str(exc)[:300]}
    print(json.dumps(result))


if __name__ == "__main__":
    {"status": status, "delete": delete}[sys.argv[1]](*sys.argv[2:])
