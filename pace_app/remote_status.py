"""Collects the state of every run in one trip. This file runs ON PACE, not on the laptop.

The app sends it as `python3 -c`, so it uses only the standard library and stays
compatible with old Python 3 versions. It only reads; it never changes anything.

Usage: remote_status.py <folder holding the runs> [run id]
"""
import glob
import json
import os
import re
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


def jobs_by_case(user):
    """{(run folder, case number): newest job}, from the live queue and Slurm's history,
    plus every job in the queue right now."""
    found, watchers, problem, queued = {}, set(), "", []
    history, err = command(["sacct", "-X", "-n", "-P", "-S", "now-30days", "-u", user,
                            "-o", "JobID,JobName,State,Elapsed,WorkDir"])
    problem = problem or err
    queue, err = command(["squeue", "-h", "-r", "-u", user, "-o", "%i|%j|%T|%M|%Z|%R"])
    problem = problem or err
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
    return found, watchers, problem, queued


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


def case_state(folder, number):
    d = os.path.join(folder, "case_%d" % number)
    info = {"case": number}
    stage = text(os.path.join(d, "pace_stage.txt")).split("\n")
    info["stage"] = stage[0].strip()
    info["stage_at"] = stamp(os.path.join(d, "pace_stage.txt"))
    for line in stage[1:]:
        if line.startswith("from="):
            info["from"] = int(line[5:])
    flags = ["case_finished.flag", "sweep_finished.flag"] + ([] if info["stage"] else ["reports.out"])
    info["finished"] = any(os.path.exists(os.path.join(d, f)) for f in flags)
    count = text(os.path.join(d, "resubmit_count")).strip()
    info["restarts"] = int(count) if count.isdigit() else 0
    info["checkpoint"] = bool(glob.glob(os.path.join(d, "*_checkpoint.sim")) or glob.glob(os.path.join(d, "*@*.sim")))
    logs = [(stamp(p) or 0, p) for p in glob.glob(os.path.join(d, "starccm_*.log"))]
    if logs:
        info["log_at"], newest = max(logs)
        hits = PROGRESS.findall(text(newest, 40000))
        if hits:
            info["iteration"], info["iterations"] = int(hits[-1][0]), int(hits[-1][1])
            if hits[-1][2]:
                info["hours_left"] = float(hits[-1][2])
    files = []
    for pattern in ("*_solved.sim", "*_meshed.sim", "*_beta.sim"):
        for p in glob.glob(os.path.join(d, pattern)):
            if not os.path.basename(p).startswith("saving_"):
                files.append({"name": os.path.basename(p), "size": os.path.getsize(p)})
    info["results"] = files
    return info


def main(root, only=""):
    user = os.environ.get("USER") or command(["id", "-un"])[0].strip()
    jobs, watchers, problem, queued = jobs_by_case(user)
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
        stop = stamp(os.path.join(folder, ".pace_stop_all"))
        cases = []
        for number in run.get("cases", []):
            case = case_state(folder, number)
            case["job"] = jobs.get((folder, number))
            case["watched"] = (folder, number) in watchers
            started = stamp(os.path.join(folder, "case_%d" % number, ".pace_recovery_start"))
            case["stopped"] = bool(stop and (not started or stop > started))
            cases.append(case)
        run["cases"] = cases
        runs.append(run)
    print(json.dumps({"now": time.time(), "runs": runs, "queue_problem": problem,
                      "others": [] if only else others(queued, known, scratch)}))


main(*sys.argv[1:])
