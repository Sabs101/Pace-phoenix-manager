"""Runs ON PACE, not on the laptop: the app sends this file as `python3 -c`.

It uses only the standard library and stays compatible with old Python 3 versions.
    status <folder holding the runs> [run id]     the state of every run in one trip
    sims <scratch>, folders <scratch>             find simulations, or results folders
    delete <scratch> <path> <file|folder|link>    remove one confirmed item
    rename <scratch> <path> <kind> <new name>     rename one item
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
from concurrent.futures import ThreadPoolExecutor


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
    """{(run folder, case number): newest job, job id: that job}, from the live queue and Slurm's history,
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
                found[key] = found[job] = {"id": job, "state": state.split()[0].rstrip("+"), "elapsed": elapsed, "live": live,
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


def listing(path):
    """{name: entry} for a folder, read once. Asking PACE's disks for the same folder again and again is what's slow."""
    try:
        with os.scandir(path) as entries:
            return {e.name: e for e in entries}
    except OSError:
        return {}


def case_state(folder, number, kind="existing", strict=False, spec=None, brief=False):
    d = os.path.join(folder, "case_%d" % number)
    here = listing(d)

    def size(name):
        try:
            return here[name].stat().st_size if here[name].is_file() else 0
        except (OSError, KeyError):
            return 0

    def changed(name):
        try:
            return here[name].stat().st_mtime
        except (OSError, KeyError):
            return None

    def read(name, last=None):
        return text(os.path.join(d, name), last) if name in here else ""
    info = {"case": number}
    stage = read("pace_stage.txt").split("\n")
    info["stage"] = stage[0].strip()
    info["stage_at"] = changed("pace_stage.txt")
    for line in stage[1:]:
        if line.startswith("from="):
            info["from"] = int(line[5:])
    flags = ["case_finished.flag", "sweep_finished.flag"] + ([] if strict or info["stage"] else ["reports.out"])
    marked = any(f in here for f in flags)
    info["submission_pending"] = ".pace_submit_pending" in here
    info["last_job"] = read(".pace_last_job").strip()
    info["watcher_missing"] = ".pace_watcher_missing" in here
    count = read("resubmit_count").strip()
    info["restarts"] = int(count) if count.isdigit() else 0
    save = {"rbv": r"@\d+\.sim$", "scripts": r"@\d+\.sim$", "continuation": r"_beta\.sim$"}.get(kind, r"_checkpoint\.sim$")
    info["checkpoint"] = any(re.search(save, n) and not n.startswith("saving_") and size(n) for n in here)
    logs = [(changed(n) or 0, n) for n in here if n.startswith("starccm_") and n.endswith(".log")]
    if logs and kind == "continuation":
        info["log_at"] = max(logs)[0]
        info["stage"] = info["stage"] or "solving"               # its macro doesn't write a stage file
        done, total = sweep_points(d, spec or {})
        info["points"], info["points_total"] = done, total
    elif logs and not (brief and marked):                        # the list doesn't show a finished case's iterations
        info["log_at"], newest = max(logs)
        hits = PROGRESS.findall(read(newest, 40000))
        if hits:
            info["iteration"], info["iterations"] = int(hits[-1][0]), int(hits[-1][1])
            if hits[-1][2]:
                info["hours_left"] = float(hits[-1][2])
    files = [{"name": n, "size": size(n)} for end in ("_solved.sim", "_meshed.sim", "_beta.sim") for n in sorted(here)
             if n.endswith(end) and not n.startswith(("saving_", ".")) and size(n)]
    info["results"] = files
    if strict:
        expected = ("case_beta.sim" if kind == "continuation" else
                    "case%d_%s.sim" % (number, "meshed" if kind == "mesh" else "solved"))
        saved = any(f["name"] == expected for f in files)
    else:
        saved = bool(files)
    info["finished"] = marked and saved
    info["result_missing"] = marked and not saved
    info["invalid"] = not_numbers(d) if info["finished"] and "reports.out" in here else []
    return info


def case_numbers(folder):
    return sorted(int(n[5:]) for n in listing(folder) if re.match(r"^case_\d+$", n))


def manifest_of(folder):
    try:
        run = json.loads(text(os.path.join(folder, "run.json")))
        return run if isinstance(run, dict) else None
    except ValueError:
        return None


def as_id(name):
    """A folder name as the app writes it in pace_runs."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "").strip()).strip(".") or "Results"


def shown_name(folder, scratch):
    """What to call a run from its folder. The original app kept cases in <name>/Results."""
    leaf, above = os.path.basename(folder), os.path.dirname(folder)
    return os.path.basename(above) if leaf.lower() == "results" and within(above, scratch) and above != scratch else leaf


def point(link, target):
    """Make a shortcut point somewhere, replacing an old one in a single step."""
    new = "%s.%d.new" % (os.path.join(os.path.dirname(link), "." + os.path.basename(link)), os.getpid())
    os.symlink(target, new)
    try:
        os.replace(new, link)
    except OSError:
        os.unlink(new)
        raise


def mend(root):
    """Runs kept elsewhere are shortcuts in pace_runs. If someone renames the folder (Globus, a terminal),
    the shortcut points at nothing and the run would disappear. Find the folder again: it sits next to where
    it was, and its run.json still has the old name. Returns the shortcuts nothing could be found for."""
    root = os.path.realpath(root)
    broken, linked = {}, set()
    for name, entry in listing(root).items():
        if entry.is_symlink() and not name.startswith("."):
            if os.path.isdir(entry.path):
                linked.add(os.path.realpath(entry.path))
            else:
                broken[name] = os.path.join(root, os.readlink(entry.path))
    lost, near = [], {}
    for name, old in sorted(broken.items()):
        gone, rest = os.path.normpath(old), ""                   # the renamed part may be a folder above the run's own
        while not os.path.isdir(os.path.dirname(gone)):
            gone, rest = os.path.dirname(gone), os.path.join(os.path.basename(gone), rest)
        place = (os.path.dirname(gone), rest)
        if place not in near:
            near[place] = []
            for entry in listing(place[0]).values():
                folder = os.path.join(entry.path, rest).rstrip("/")
                if entry.is_dir(follow_symlinks=False) and os.path.isfile(os.path.join(folder, "run.json")):
                    near[place].append((os.path.realpath(folder), as_id((manifest_of(folder) or {}).get("name"))))
        matches = [f for f, was in near[place] if was in (name, re.sub(r"_\d+$", "", name), as_id(shown_name(old, os.path.dirname(root))))]
        free = [f for f in matches if f not in linked]
        try:
            if len(free) == 1:
                point(os.path.join(root, name), free[0])
                linked.add(free[0])
            elif matches and not free:
                os.unlink(os.path.join(root, name))              # already listed under its new name
            else:
                lost.append({"id": name, "was": shown_name(old, os.path.dirname(root))})
        except OSError:
            lost.append({"id": name, "was": shown_name(old, os.path.dirname(root))})
    return lost


def status(root, only=""):
    user = os.environ.get("USER") or command(["id", "-un"])[0].strip()
    queue, problem = live_jobs(user)
    runs, known = [], set()
    scratch = os.path.realpath(os.path.dirname(os.path.normpath(root)))
    lost = [] if only and os.path.isdir(os.path.join(root, only)) else mend(root)
    for name in [only] if only else sorted(n for n in listing(root) if not n.startswith(".")):
        folder = os.path.realpath(os.path.join(root, name))
        run = manifest_of(folder)
        if run is None or folder in known:                       # two shortcuts to one folder are one run
            continue
        run["id"] = name
        run["full_path"] = folder
        run["where"] = inside(folder, scratch) or folder
        if not run.get("spec"):                                  # made outside the app: the folder is the truth
            run["cases"] = case_numbers(folder) or run.get("cases", [])
        leaf = os.path.basename(folder)
        if not run.get("spec") or (run.get("folder") and os.path.basename(run["folder"]) != leaf):
            run["name"] = shown_name(folder, scratch)                                   # follow a rename
        known.add(folder)
        run["_folder"] = folder
        runs.append(run)

    # Most of the time goes on waiting for the disks, so look at several cases at once.
    with ThreadPoolExecutor(max_workers=8) as pool:
        for run in runs:
            run["_states"] = [pool.submit(case_state, run["_folder"], n, run.get("kind", "existing"), bool(run.get("spec")), run.get("spec"), not only)
                              for n in run.get("cases", [])]
        for run in runs:
            run["_states"] = [f.result() for f in run["_states"]]

    # Only cases that are neither finished nor in the queue need Slurm's history, plus
    # their finished neighbours, whose run times are used to estimate the time left.
    live = jobs_by_case(queue)[0]
    wanted = []
    for run in runs:
        states = run["_states"]
        if all(c["finished"] for c in states):
            continue
        for c in states:
            if (run["_folder"], c["case"]) in live or c["last_job"] in live:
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
            if not case["job"] and receipt in jobs:              # Slurm still knows the folder by its old name
                case["job"] = jobs[receipt]
                known.update(j["folder"] for j in queued if j["id"] == receipt)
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
                      "lost": lost, "others": [] if only else others(queued, known, scratch)}))


# ---------------------------------------------------------------- deleting and renaming
# Never follow a link. Refuse folders that active jobs use, and refuse if the queue can't be checked.
def refuse(title, help="", code="bad_path"):
    raise ValueError(json.dumps({"title": title, "help": help, "code": code}))


def within(path, parent):
    try:
        return os.path.commonpath([path, parent]) == parent
    except ValueError:
        return False


def locate(root, requested, expected):
    """(scratch, path, its lstat, kind) for one item the person picked, or a refusal."""
    root = os.path.realpath(root)
    # Resolve only the parent: acting on a symlink means the link, not its target.
    parent = os.path.realpath(os.path.dirname(requested))
    path = os.path.join(parent, os.path.basename(requested))
    if not within(path, root) or path == root:
        refuse("That item is outside your scratch folder")
    if path in [os.path.join(root, name) for name in ("pace_runs", "pace_sims")]:
        refuse("This top-level Pace folder is protected", "Open it and choose an item inside instead.")
    try:
        initial = os.lstat(path)
    except FileNotFoundError:
        refuse("That item no longer exists", "Refresh the file list.", "missing")
    kind = "link" if stat.S_ISLNK(initial.st_mode) else "folder" if stat.S_ISDIR(initial.st_mode) else "file"
    if expected != kind:
        refuse("The selected item has changed", "Refresh the file list and confirm again.", "changed")
    return root, path, initial, kind


def check_idle(path):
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
        refuse("Couldn't verify that the folder is idle", "PACE's queue must be reachable first. Try again.", "busy")


def unchanged(path, initial):
    current = os.lstat(path)
    if (current.st_dev, current.st_ino, stat.S_IFMT(current.st_mode)) != (initial.st_dev, initial.st_ino, stat.S_IFMT(initial.st_mode)):
        refuse("The selected item has changed", "Refresh and confirm again.", "changed")


def shortcuts_into(root, path):
    """[(shortcut in pace_runs, what it says, where it leads)] for every run kept at or below path."""
    index, found = os.path.join(root, "pace_runs"), []
    if os.path.isdir(index) and not os.path.islink(index):
        for name in os.listdir(index):
            alias = os.path.join(index, name)
            if os.path.islink(alias) and within(os.path.realpath(alias), path):
                found.append((alias, os.readlink(alias), os.path.realpath(alias)))
    return found


def remove(root, requested, expected):
    root, path, initial, kind = locate(root, requested, expected)
    check_idle(path)
    # rmtree on POSIX unlinks descendant symlinks instead of following them.
    # Refuse a folder delete if its identity changed between check and delete.
    unchanged(path, initial)
    if kind == "folder":
        # An in-progress upload would otherwise lose its destination mid-copy.
        for here, dirs, files in os.walk(path, followlinks=False):
            if any(name.endswith(".uploading") for name in files):
                refuse("This folder contains an unfinished upload",
                       "Wait for the upload to finish, or remove the abandoned upload file before retrying.", "busy")
        # Record direct run shortcuts pointing into the deleted subtree while
        # they can still be resolved. Remove only these links after success.
        aliases = shortcuts_into(root, path)
        shutil.rmtree(path)
        for alias, destination, _ in aliases:
            if os.path.islink(alias) and os.readlink(alias) == destination:
                os.unlink(alias)
    else:
        os.unlink(path)
    return {"deleted": kind}


def rename(root, requested, expected, name):
    """Give one item a new name in the same folder. Never replaces anything."""
    root, path, initial, kind = locate(root, requested, expected)
    parent = os.path.dirname(path)
    new = os.path.join(parent, name)
    if name in ("", ".", "..") or "/" in name or os.path.basename(new) != name:
        refuse("That name can't be used", "Use letters, numbers, spaces, dots, dashes and underscores.", "field")
    here = parent
    while within(here, root) and here != root:                   # the app finds a run's files by their names
        if os.path.isfile(os.path.join(here, "run.json")):
            refuse("This is part of a run, so its name has to stay", "You can rename the run's own folder instead.", "field")
        here = os.path.dirname(here)
    if os.path.lexists(new):
        refuse("There's already something called %s here" % name, "Choose another name.", "field")
    if kind != "link":
        check_idle(path)
    if os.path.exists(path) and path.endswith(".uploading"):
        refuse("This upload hasn't finished", "Wait for it, then try again.", "busy")
    unchanged(path, initial)
    aliases = shortcuts_into(root, path) if kind == "folder" else []
    os.rename(path, new)
    for alias, _, target in aliases:                             # keep runs listed that live in this folder
        point(alias, new + target[len(path):])
    return {"renamed": kind, "name": name}


def answer(action, args, failed, detail):
    try:
        result = action(*args)
    except ValueError as exc:
        try:
            result = json.loads(str(exc))
        except ValueError:
            result = {"title": failed, "help": "Refresh the file list and try again.", "code": "failed"}
    except OSError as exc:
        result = {"title": failed, "help": detail, "code": "failed", "detail": str(exc)[:300]}
    print(json.dumps(result))


# ---------------------------------------------------------------- finding things, in one trip
def simulations(root):
    """.sim files worth starting a run from: uploads, and anything near the top of scratch."""
    found, skip = [], re.compile(r"@|_checkpoint|_solved|^saving_")
    folders = [root] + [e.path for n, e in listing(root).items() if not n.startswith(".") and n != "pace_runs" and e.is_dir(follow_symlinks=False)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for folder, entries in zip(folders, pool.map(listing, folders)):
            for name, e in entries.items():
                try:
                    if name.lower().endswith(".sim") and not skip.search(name) and e.is_file():
                        s = e.stat()
                        found.append({"path": inside(e.path, root), "name": name, "size": s.st_size, "changed": s.st_mtime})
                except OSError:
                    pass
    found.sort(key=lambda f: -f["changed"])
    print(json.dumps({"sims": found[:200]}))


def result_folders(root):
    """Folders with case_0, case_1... inside, two levels deep, and whether the app lists them already."""
    root = os.path.realpath(root)
    known = {os.path.realpath(e.path) for e in listing(os.path.join(root, "pace_runs")).values() if manifest_of(e.path)}

    def look(path):
        entries, count = listing(path), 0
        for n in entries:
            count += bool(re.match(r"^case_\d+$", n))
        return count, [e.path for n, e in entries.items() if not count and not n.startswith(".") and e.is_dir(follow_symlinks=False)]
    level = [e.path for n, e in listing(root).items() if not n.startswith(".") and n not in ("pace_runs", "pace_sims") and e.is_dir(follow_symlinks=False)]
    found = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for _ in range(2):
            deeper = []
            for path, (count, below) in zip(level, pool.map(look, level)):
                if count:
                    found.append({"path": inside(path, root), "cases": count, "changed": stamp(path), "added": os.path.realpath(path) in known})
                deeper += below
            level = deeper[:300]
    found.sort(key=lambda f: (f["added"], -(f["changed"] or 0)))
    print(json.dumps({"folders": found}))


if __name__ == "__main__":
    action, rest = sys.argv[1], sys.argv[2:]
    if action == "delete":
        answer(remove, rest, "PACE couldn't finish deleting the item", "Some files may have been removed. Refresh the file list before retrying.")
    elif action == "rename":
        answer(rename, rest, "PACE couldn't rename the item", "Refresh the file list and try again.")
    else:
        {"status": status, "sims": simulations, "folders": result_folders}[action](*rest)
