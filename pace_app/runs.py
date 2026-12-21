"""Runs: checking the settings, submitting to PACE, and working out how each case is doing.

Every run gets its own folder, named after the run, inside a folder the person picks
(pace_runs unless they choose another). It holds the run's scripts, settings and case
folders, so two runs can never overwrite each other's files. A run kept elsewhere is
also linked from pace_runs/, which is where the app looks for runs.
"""
import datetime
import json
import math
import posixpath
import re
import shlex
import time
from pathlib import Path

from . import engine
from .cluster import PaceError, exists, read_text, write_text

HERE = Path(__file__).resolve().parent
RUNS, SIMS = "pace_runs", "pace_sims"
NODE_MEMORY_MB = 187_000        # 24 cores x 7,500 MB runs on a standard node; 24 x 12,000 does not fit
MAX_CASES = 500
FOLDER = r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*"          # a folder inside scratch, such as RBV/landing
KINDS = ("single", "sweep", "mesh", "rbv", "continuation")

DEFAULTS = {
    "kind": "single", "name": "", "sim": "", "folder": RUNS, "iterations": 1000, "mesh": True, "columns": [], "rows": [], "planned": [],
    "queue": "embers", "hours": 7, "account": "paceship-rbp", "email": "",
    "nodes": 1, "cores": 24, "memory": 7500, "at_once": 4, "module": "starccmplus/20.02",
    "cfl": "file", "cfl_value": 50.0, "cfl_ramp": 200,
    "save_plots": True, "plots": "", "reports": "", "scene_macro": False,
    "stages": [],
    "beta_name": "Beta", "beta_start": None, "beta_end": 10.0, "beta_step": 1.0,
    "beta_min": 800, "beta_max": 2000, "beta_fixed": False, "beta_keep": False,
    "outer_name": "", "outer_start": 0.0, "outer_end": 20.0, "outer_step": 5.0,
}


# ---------------------------------------------------------------- settings
def read_spec(data):
    """Turn what the screens sent into clean, typed settings, or say what's wrong."""
    spec = dict(DEFAULTS)
    spec.update({k: v for k, v in (data or {}).items() if k in DEFAULTS and v is not None})

    def number(key, label, low, high, whole=True):
        try:
            value = float(spec[key])
            if not math.isfinite(value) or (whole and value != int(value)):
                raise ValueError
        except (TypeError, ValueError):
            raise PaceError(f"{label} needs to be a {'whole ' if whole else ''}number", code="field", detail=key)
        if not low <= value <= high:
            raise PaceError(f"{label} needs to be between {low:g} and {high:,g}", code="field", detail=key)
        spec[key] = int(value) if whole else value

    if spec["kind"] not in KINDS:
        raise PaceError("Choose what to run", code="field", detail="kind")
    spec["name"] = " ".join(str(spec["name"]).split())[:60]
    if not spec["name"]:
        raise PaceError("Give the run a name", "Something you'll recognize later, like Kestrel alpha 12.",
                        code="field", detail="name")
    spec["sim"] = str(spec["sim"]).strip().strip("/")
    spec["folder"] = str(spec["folder"] or "").strip().strip("/") or RUNS
    if not re.fullmatch(FOLDER, spec["folder"]) or any(part in (".", "..") for part in spec["folder"].split("/")):
        raise PaceError("A folder name can only use letters, numbers, dots, dashes and underscores",
                        "Put / between a folder and the one inside it.", code="field", detail="folder")
    if not spec["sim"].lower().endswith(".sim"):
        raise PaceError("Choose a .sim file", code="field", detail="sim")
    number("iterations", "Iterations", 1, 100_000)
    number("hours", "Time limit", 1, 500)
    number("nodes", "Computers", 1, 10)
    number("cores", "Cores", 1, 64)
    number("memory", "Memory per core", 256, 262_144)
    number("at_once", "Cases at once", 1, 100)
    number("cfl_value", "CFL", 0.1, 10_000, whole=False)
    number("cfl_ramp", "CFL ramp", 10, 5_000)
    if spec["queue"] not in ("embers", "inferno"):
        raise PaceError("Choose a queue", code="field", detail="queue")
    if spec["cfl"] not in ("file", "ramp", "fixed"):
        spec["cfl"] = "file"
    for key, label in (("account", "Account"), ("module", "STAR-CCM+ version")):
        spec[key] = str(spec[key]).strip()
        if not re.fullmatch(r"[A-Za-z0-9_./-]+", spec[key]):
            raise PaceError(f"{label} can only use letters, numbers, dots, slashes and dashes", code="field", detail=key)
    spec["email"] = str(spec["email"]).strip()
    if not re.fullmatch(r"[^@\s,;'\"]+@[^@\s,;'\"]+\.[A-Za-z]{2,}", spec["email"]):
        raise PaceError("Enter an email address", "PACE sends one message when the run ends.", code="field", detail="email")

    if spec["kind"] in ("sweep", "rbv"):
        _read_table(spec)
    # A test of the first case keeps the whole table, so the full sweep is one click away.
    planned = spec["planned"] if spec["kind"] == "sweep" and isinstance(spec["planned"], list) else []
    spec["planned"] = [[str(c)[:40] for c in row][:60] for row in planned if isinstance(row, list)][:MAX_CASES]
    if spec["kind"] == "rbv":
        stages = []
        for s in spec["stages"] or [list(x) for x in engine.rbv_default_stages()]:
            try:
                stages.append([float(s[0]), int(s[1]), bool(s[2])])
            except (TypeError, ValueError, IndexError):
                raise PaceError("Each angle stage needs an angle and a number of iterations", code="field", detail="stages")
        if any(s[1] < 1 for s in stages):
            raise PaceError("Each angle stage needs at least 1 iteration", code="field", detail="stages")
        spec["stages"] = stages
    if spec["kind"] == "continuation":
        number("beta_end", "Last angle", -180, 180, whole=False)
        number("beta_step", "Step", 0.001, 90, whole=False)
        number("beta_min", "Fewest iterations", 0, 100_000)
        number("beta_max", "Most iterations", 10, 100_000)
        if spec["beta_start"] in ("", None):
            spec["beta_start"] = None
        else:
            number("beta_start", "First angle", -180, 180, whole=False)
        spec["outer_name"] = str(spec["outer_name"]).strip()
        if spec["outer_name"]:
            for key, label in (("outer_start", "Second parameter start"), ("outer_end", "Second parameter end")):
                number(key, label, -1e6, 1e6, whole=False)
            number("outer_step", "Second parameter step", 1e-6, 1e6, whole=False)
            if spec["beta_start"] is None:
                raise PaceError("Enter the first angle", "A two-parameter sweep needs a starting angle.", code="field", detail="beta_start")
    return spec


def _read_table(spec):
    columns = [str(c).strip() for c in spec["columns"]]
    keep = [i for i, c in enumerate(columns) if c and c.upper() != "ID"]
    columns = [columns[i] for i in keep]
    if not columns:
        raise PaceError("Add at least one parameter to the case table", code="field", detail="rows")
    if len({c for c in columns}) != len(columns):
        raise PaceError("Two columns in the case table have the same name", code="field", detail="rows")
    if any(re.search(r"[,\r\n\"]", c) for c in columns):
        raise PaceError("Parameter names can't contain commas or quotes", code="field", detail="rows")
    rows = []
    for n, row in enumerate(spec["rows"]):
        cells = [str(row[i]).strip() if i < len(row) and row[i] is not None else "" for i in keep]
        if not any(cells):
            continue
        for c, v in zip(columns, cells):
            try:
                if not math.isfinite(float(v)):
                    raise ValueError
            except ValueError:
                raise PaceError(f"Case {n}: {c} needs a number" + (f", not \u201c{v}\u201d" if v else ""), code="field", detail="rows")
        rows.append(cells)
    if not rows:
        raise PaceError("Add at least one case to the table", code="field", detail="rows")
    if len(rows) > MAX_CASES:
        raise PaceError(f"That's {len(rows)} cases; the limit is {MAX_CASES}", "Split them into smaller sweeps.", code="field", detail="rows")
    spec["columns"], spec["rows"] = columns, rows


def case_numbers(spec):
    if spec["kind"] in ("sweep", "rbv"):
        return list(range(len(spec["rows"])))
    if spec["kind"] == "continuation" and spec["outer_name"]:
        return list(range(round((spec["outer_end"] - spec["outer_start"]) / spec["outer_step"]) + 1))
    return [0]


# ---------------------------------------------------------------- scripts
def _fill(text, values):
    for key, value in values.items():
        text = text.replace(f"@@{key}@@", str(value))
    return text


def build_files(spec, scene_macro=None):
    """{file name: text} for the run folder, plus the names of the job and recovery scripts."""
    cases = case_numbers(spec)
    job = re.sub(r"[^A-Za-z0-9_.-]+", "-", spec["name"]).strip("-.")[:40] or "pace-run"
    walltime = f"{spec['hours']}:00:00"
    array = f"0-{len(cases) - 1}%{spec['at_once']}"
    table = "ID," + ",".join(spec["columns"]) + "\n" + "".join(f"{i}," + ",".join(r) + "\n" for i, r in enumerate(spec["rows"]))
    watcher = ("#!/bin/bash\n#SBATCH --job-name={name}\n#SBATCH --account=" + spec["account"] + "\n#SBATCH --qos=" + spec["queue"] +
               "\n#SBATCH --nodes=1\n#SBATCH --ntasks=1\n#SBATCH --mem=256M\n#SBATCH --time=00:05:00\n"
               "#SBATCH --output=case_%a/recovery-%A_%a.out\n")
    recovery = engine.build_rbv_recovery_script().split("\n", 1)[1]
    files = {}

    if spec["kind"] == "rbv":
        for name in engine.RBV_MACROS:
            files[name] = engine.build_rbv_run(spec["stages"]) if name == "run.java" else engine.rbv_file(name)
        files["mainScript.java"] = engine.build_rbv_main(spec["cfl"] != "file")
        if spec["cfl"] != "file":
            files["SolverControls.java"] = engine.build_solver_controls(spec["cfl_value"], spec["cfl"] == "ramp", spec["cfl_ramp"])
        files["userParamsSweep.csv"] = table
        files["rbv_run.sbatch"] = engine.build_rbv_sbatch(job, spec["account"], spec["nodes"], spec["cores"], spec["memory"],
                                                          walltime, spec["queue"], array, spec["email"], spec["module"])
        files["rbv_recovery.sbatch"] = watcher.format(name="pace-rbv-recovery") + recovery
        return files, "rbv_run.sbatch", "rbv_recovery.sbatch"

    if spec["kind"] == "continuation":
        outer = None
        if spec["outer_name"]:
            outer = (spec["outer_name"], spec["outer_start"], spec["outer_end"], spec["outer_step"], spec["beta_start"])
        try:
            files["BetaContinuation.java"] = engine.build_beta_continuation(
                spec["beta_name"], spec["beta_end"], spec["beta_step"], [], 25, 6, spec["beta_min"], spec["beta_max"], 0.01, 1e-5,
                True, True, spec["beta_keep"], engine.parse_names(spec["plots"]) or ["*"], 1600, 900, "case", outer,
                fixed=spec["beta_fixed"], start=None if outer else spec["beta_start"],
                cfl_mode="Simulation settings" if spec["cfl"] == "file" else "Fixed CFL", cfl_limit=spec["cfl_value"])
        except ValueError as exc:
            raise PaceError(str(exc), code="field", detail="beta_end") from exc
        script = engine.build_sbatch({
            "JOB": job, "ACCOUNT": spec["account"], "NODES": spec["nodes"], "NTASKS": spec["cores"], "WALLTIME": walltime,
            "QOS": spec["queue"], "EMAIL": spec["email"], "PREFIX": "case", "BASESIM": "base.sim", "MODULE": spec["module"],
            "FORCE": "0", "RESULTS": "."}, engine.BETA_SBATCH_TEMPLATE)
        script = script.replace("--mem-per-cpu=12000M", f"--mem-per-cpu={spec['memory']}M")
        script = script.replace("/case_0", "/case_${SLURM_ARRAY_TASK_ID}")
        script = script.replace("#SBATCH --requeue", f"#SBATCH --requeue\n#SBATCH --array={array}\n#SBATCH --output=case_%a/slurm-%A_%a.out")
        script = script.replace(f"module load {spec['module']}", f"module load {spec['module']}\nexport HOME=\"${{ROOT}}/.starhome\"; mkdir -p \"${{HOME}}\"")
        files["run.sbatch"] = script
        return files, "run.sbatch", None

    mesh_only = spec["kind"] == "mesh"
    files["PaceCase.java"] = (HERE / "macros" / "PaceCase.java").read_text(encoding="utf-8")
    files["mesh.java"] = engine.MESH_JAVA
    files["ExportReportsParams.java"] = engine.build_export_reports(engine.parse_names(spec["reports"]))
    if spec["save_plots"]:
        files["SavePlots.java"] = engine.build_save_plots(engine.parse_names(spec["plots"]) or ["*"], 1600, 900)
    if spec["cfl"] != "file":
        files["SolverControls.java"] = engine.build_solver_controls(spec["cfl_value"], spec["cfl"] == "ramp", spec["cfl_ramp"])
    if spec["rows"] and spec["kind"] == "sweep":
        files["UpdateParamsaoasweep.java"] = engine.rbv_file("UpdateParamsaoasweep.java")
        files["userParamsSweep.csv"] = table
    if scene_macro:
        files["hardcopyPlots.java"] = scene_macro
    yes = lambda flag: "true" if flag else "false"
    files["pace_case.properties"] = "".join(f"{k}={v}\n" for k, v in {
        "update_parameters": yes("userParamsSweep.csv" in files), "mesh": yes(spec["mesh"] or mesh_only),
        "iterations": 0 if mesh_only else spec["iterations"], "chunk": 10, "checkpoint_minutes": 15,
        "solver_controls": yes(spec["cfl"] != "file"), "save_plots": yes(spec["save_plots"]),
        "hardcopy_plots": yes(bool(scene_macro))}.items())
    files["run.sbatch"] = _fill((HERE / "scripts" / "run.sbatch").read_text(encoding="utf-8"), {
        "JOB": job, "ACCOUNT": spec["account"], "QOS": spec["queue"], "NODES": spec["nodes"], "NTASKS": spec["cores"],
        "MEM": spec["memory"], "WALLTIME": walltime, "ARRAY": array, "EMAIL": spec["email"], "MODULE": spec["module"]})
    # Paid time is the team's money, so the app resubmits far fewer times there.
    tries = 10 if spec["queue"] == "embers" else 2
    recovery = recovery.replace("rbv_run.sbatch", "run.sbatch").replace("rbv_recovery.sbatch", "recover.sbatch")
    recovery = recovery.replace("pace-rbv-recovery", "pace-recover").replace('"$n" -lt 10', f'"$n" -lt {tries}').replace("/10:", f"/{tries}:")
    # Without a checkpoint the case simply starts again from the uploaded sim.
    recovery = re.sub(r"(?m)^find \"\$case_dir\" .*No usable autosave.*\n", "", recovery)
    files["recover.sbatch"] = watcher.format(name="pace-recover") + recovery
    return files, "run.sbatch", "recover.sbatch"


# ---------------------------------------------------------------- before submitting
def check(cluster, spec):
    """Look for problems before anything is submitted. Each item: state ok, warn or stop."""
    items = []
    add = lambda state, title, text="": items.append({"state": state, "title": title, "text": text})
    cases = case_numbers(spec)
    path = cluster.path(spec["sim"])
    with cluster.sftp() as sftp:
        try:
            size = sftp.stat(path).st_size
        except IOError:
            size = -1
    if size < 0:
        add("stop", "The .sim file isn't on PACE", "Choose it again, or upload it.")
        return items
    if size < 10_000:
        add("stop", "The .sim file is empty or incomplete", "Upload it again.")
        return items
    meshing = spec["kind"] in ("mesh", "rbv") or (spec["kind"] in ("single", "sweep") and spec["mesh"])
    if not meshing and size < 60e6:
        add("warn", f"This file is small for a meshed simulation ({human(size)})", "If it isn't meshed yet, turn on \u201cBuild the mesh first\u201d.")
    elif meshing and size > 400e6:
        add("warn", f"This file may already be meshed ({human(size)})", "Building the mesh again takes extra time. Turn it off if you don't need it.")
    else:
        add("ok", "File found on PACE", human(size))
    memory = spec["cores"] * spec["memory"]
    if memory > NODE_MEMORY_MB:
        add("warn", f"{memory / 1000:,.0f} GB per computer is more than a standard PACE computer has",
            f"The run could wait a very long time. Use {NODE_MEMORY_MB // spec['cores'] // 100 * 100:,} MB per core or less.")
    else:
        add("ok", "Memory fits a standard PACE computer", f"{memory / 1000:,.0f} GB")
    if spec["kind"] in ("sweep", "rbv"):
        add("warn", "Compare these names with your .sim: " + ", ".join(spec["columns"]),
            "They must match its global parameters exactly, including capital letters. " +
            ("A case with a name that doesn't match stops before it solves." if spec["kind"] == "sweep" else "The RBV scripts ignore a name that doesn't match."))
    if len(cases) > 1 and spec["kind"] != "continuation":
        add("ok" if len(cases) <= 20 else "warn", f"{len(cases)} cases, {min(spec['at_once'], len(cases))} at a time",
            f"Each solved file is often 2 to 6 GB, so expect about {len(cases) * 2:,} to {len(cases) * 6:,} GB on PACE.")
    files, script, _ = build_files(spec)
    _, err, status = cluster.run(f"cd {shlex.quote(cluster.scratch)} && sbatch --test-only <<'PACE_EOF'\n{files[script]}\nPACE_EOF\n")
    if status != 0:
        add("stop", "PACE won't accept this job", plain_slurm(err))
    else:
        when = re.search(r"to start at (\d{4}-\d\d-\d\dT\d\d:\d\d)", err)
        add("ok", "PACE accepts this job", "PACE expects to start it around " + _clock(when.group(1)) if when else "")
    return items


def _clock(text):
    t = datetime.datetime.fromisoformat(text)
    return f"{t:%b} {t.day} at {t.hour % 12 or 12}:{t:%M %p} Atlanta time"


def plain_slurm(err):
    """Slurm's refusal in plain words, keeping its own text when there's no translation."""
    for pattern, text in (
            (r"[Ii]nvalid account", "The account name is wrong, or you don't have access to it. Ask your team lead to add you."),
            (r"[Ii]nvalid qos", "That queue isn't available for this account."),
            (r"[Tt]ime limit|QOSMaxWall", "The time limit is longer than this queue allows. Choose fewer hours."),
            (r"[Mm]emory specification|node configuration", "No PACE computer has that many cores or that much memory. Lower them on the Check and submit step."),
            (r"QOSMaxSubmit|AssocMaxSubmit|QOSMax", "You've reached PACE's limit on jobs in this queue. Wait for some to finish.")):
        if re.search(pattern, err):
            return text
    lines = [re.sub(r"^sbatch: (error: )?", "", l).strip() for l in err.splitlines() if l.strip()]
    return " ".join(lines[:2])[:300] or "PACE didn't give a reason."


# ---------------------------------------------------------------- submitting
def _free_name(sftp, parent, wanted):
    """wanted, or wanted_2, wanted_3... whichever isn't taken in parent (links included)."""
    name, n = wanted, 2
    while True:
        try:
            sftp.lstat(f"{parent}/{name}")
        except IOError:
            return name
        name, n = f"{wanted}_{n}", n + 1


def _make_folders(cluster, sftp, relative):
    path = cluster.path("")
    for part in relative.split("/"):
        path = f"{path}/{part}"
        if not exists(sftp, path):
            sftp.mkdir(path)


def submit(cluster, spec):
    cases = case_numbers(spec)
    base = spec.get("folder") or RUNS
    q = shlex.quote
    with cluster.sftp() as sftp:
        scene = None
        if spec["scene_macro"] and spec["kind"] in ("single", "sweep"):
            source = cluster.path("hardcopyPlots.java")
            if not exists(sftp, source):
                raise PaceError("hardcopyPlots.java isn't in your scratch folder", "Upload it under PACE files, or turn off scene pictures.")
            scene, _ = engine.patch_hardcopy(read_text(sftp, source))
        files, script, watcher = build_files(spec, scene)
        _make_folders(cluster, sftp, RUNS)
        _make_folders(cluster, sftp, base)
        leaf = _free_name(sftp, cluster.path(base), engine.clean_folder_name(spec["name"])[:60])
        folder = cluster.path(f"{base}/{leaf}")
        sftp.mkdir(folder)
        run_id, link = leaf, None
        if base != RUNS:                                        # the app finds every run through pace_runs/
            run_id = _free_name(sftp, cluster.path(RUNS), leaf)
            link = cluster.path(f"{RUNS}/{run_id}")
            sftp.symlink(folder, link)
        manifest = {"name": spec["name"], "kind": spec["kind"], "cases": cases, "created": time.time(), "script": script,
                    "watcher": watcher, "spec": spec, "folder": f"{base}/{leaf}"}
        files["run.json.new"] = json.dumps(manifest, indent=1)
        for name, text in files.items():
            write_text(sftp, f"{folder}/{name}", text)
    listed = " ".join(map(str, cases))
    setup = f"""set -e
cd {q(folder)}
link() {{ ln "$1" "$2" 2>/dev/null || cp "$1" "$2"; }}
link {q(cluster.path(spec['sim']))} base.sim
for i in {listed}; do
  mkdir -p case_$i
  {'' if spec['kind'] == 'continuation' else 'link base.sim case_$i/case$i.sim'}
  if [ -f pace_case.properties ]; then cp pace_case.properties case_$i/; fi
  if [ -f userParamsSweep.csv ]; then sed -n "1p;$((i+2))p" userParamsSweep.csv > case_$i/userParams.csv; fi
done
{_submit_lines(script, watcher, cases)}
mv run.json.new run.json
"""
    try:
        _, err, status = cluster.run(setup, timeout=180)
    except PaceError as exc:
        raise PaceError("PACE didn't confirm the run in time",
                        "It may still have started. Check Runs before you submit it again.", code="unsure", detail=exc.title) from exc
    if status != 0:
        cluster.run(f"rm -rf -- {q(folder)}" + (f"; rm -f -- {q(link)}" if link else ""))   # nothing started: leave no half-made run behind
        raise PaceError("PACE won't accept this job", plain_slurm(err), code="refused", detail=err[-600:])
    return run_id


def _submit_lines(script, watcher, cases, array=""):
    listed = " ".join(map(str, cases))
    lines = [f"for i in {listed}; do touch case_$i/.pace_recovery_start; done", "touch submitted.flag",
             f"job=$(sbatch --parsable {array} {script}); job=${{job%%;*}}", 'echo "job=$job"']
    if watcher:
        lines.append(f"for i in {listed}; do sbatch --dependency=afterany:${{job}}_$i --array=$i {watcher} ${{job}}_$i $i > /dev/null "
                     "|| echo \"no watcher for case $i\" >&2; done")
    return "\n".join(lines)


def _manifest(cluster, run_id):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", run_id) or run_id in (".", ".."):
        raise PaceError("That run doesn't exist", code="missing")
    folder = cluster.path(f"{RUNS}/{run_id}")
    with cluster.sftp() as sftp:
        try:
            return folder, json.loads(read_text(sftp, f"{folder}/run.json"))
        except (IOError, ValueError) as exc:
            raise PaceError("That run doesn't exist on PACE any more", code="missing") from exc


def stop(cluster, run_id, case=None):
    """Stop a whole run, or one case. The stop file tells the recovery job not to bring it back."""
    folder, _ = _manifest(cluster, run_id)
    q = shlex.quote
    real = f"$(readlink -f {q(folder)})"
    find = f"squeue -h -r -u \"$USER\" -o '%i|%Z' | awk -F'|' -v d=\"{real}\" '$2==d {{print $1}}'"
    if case is None:
        command = f"touch {q(folder)}/.pace_stop_all; ids=$({find}); [ -z \"$ids\" ] || scancel $ids"
    else:
        command = (f"ids=$({find} | grep -E '_{int(case)}$' || true); for j in $ids; do touch {q(folder)}/.pace_stop_$j; done; "
                   f"[ -z \"$ids\" ] || scancel $ids")
    _, err, status = cluster.run(command)
    if status != 0:
        raise PaceError("PACE couldn't stop the run", "Refresh the page and try again.", detail=err[-400:])


def restart(cluster, run_id, cases, changes=None):
    """Submit cases again. Each continues from its checkpoint if it has one."""
    folder, manifest = _manifest(cluster, run_id)
    script, watcher = manifest.get("script"), manifest.get("watcher")
    cases = sorted({int(c) for c in cases} & set(manifest["cases"]))
    if not cases or not script:
        raise PaceError("There's nothing to start again in this run")
    edits = []
    options = [("hours", "time", 1, 500, ":00:00"), ("memory", "mem-per-cpu", 256, 262_144, "M")]
    if manifest.get("kind") != "continuation":                  # that script has its core count written in elsewhere too
        options.append(("cores", "ntasks-per-node", 1, 64, ""))
    for key, flag, low, high, suffix in options:
        if changes and changes.get(key):
            value = int(changes[key])
            if not low <= value <= high:
                raise PaceError("That value is out of range", code="field", detail=key)
            edits.append(f"sed -i 's/^#SBATCH --{flag}=.*/#SBATCH --{flag}={value}{suffix}/' {shlex.quote(script)}")
    remove = "for i in " + " ".join(map(str, cases)) + "; do rm -f case_$i/resubmit_count case_$i/.pace_recovery.lock; done"
    array = f"--array={','.join(map(str, cases))}%{manifest.get('spec', {}).get('at_once', 4)}"
    _, err, status = cluster.run("\n".join(["set -e", f"cd {shlex.quote(folder)}", *edits, remove,
                                            _submit_lines(script, watcher, cases, array)]), timeout=180)
    if status != 0:
        raise PaceError("PACE won't accept this job", plain_slurm(err), code="refused", detail=err[-600:])


def adopt(cluster, relative):
    """List a results folder made by the original app (or by hand) next to the new runs."""
    folder = cluster.path(relative)
    with cluster.sftp() as sftp:
        try:
            names = sftp.listdir(folder)
        except IOError as exc:
            raise PaceError("That folder doesn't exist on PACE", code="missing") from exc
        cases = sorted(int(n[5:]) for n in names if re.fullmatch(r"case_\d+", n))
        if not cases:
            raise PaceError("There are no case folders in there", "Choose a results folder that contains case_0, case_1 and so on.")
        if "run.json" not in names:
            rbv = "rbv_run.sbatch" in names
            write_text(sftp, f"{folder}/run.json", json.dumps({
                "name": posixpath.basename(folder), "kind": "rbv" if rbv else "existing", "cases": cases, "created": time.time(),
                "script": "rbv_run.sbatch" if rbv else None, "watcher": "rbv_recovery.sbatch" if rbv else None, "spec": {}}, indent=1))
        link = cluster.path(f"{RUNS}/" + engine.clean_folder_name(posixpath.basename(folder)))
        if not exists(sftp, cluster.path(RUNS)):
            sftp.mkdir(cluster.path(RUNS))
        if not exists(sftp, link):
            sftp.symlink(folder, link)
    return posixpath.basename(link)


# ---------------------------------------------------------------- status
def fetch(cluster, run_id=""):
    """Every run (or one), with a plain status for each case."""
    code = (HERE / "remote_status.py").read_text(encoding="utf-8")
    out, err, status = cluster.run("python3 -c " + shlex.quote(code) + " " + shlex.quote(cluster.path(RUNS)) +
                                   (" " + shlex.quote(run_id) if run_id else ""), timeout=90)
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise PaceError("Couldn't read your runs from PACE", "Try again in a minute.", detail=err[-400:]) from exc
    for run in data["runs"]:
        for case in run["cases"]:
            case.update(describe(case, run, data["now"]))
        run.update(summarize(run))
    data["runs"].sort(key=lambda r: r.get("created", 0), reverse=True)
    return data


def describe(case, run, now):
    """One case: state, a label to show, progress from 0 to 1, and minutes left if it can be estimated."""
    job = case.get("job") or {}
    slurm, live, stage = job.get("state", ""), job.get("live", False), case.get("stage", "")
    it, total = case.get("iteration"), case.get("iterations")
    progress = min(1.0, it / total) if it is not None and total else 0.0
    started = bool(stage or it is not None)
    if case.get("finished"):
        return {"state": "finished", "label": "Finished", "progress": 1.0, "minutes_left": 0}
    if live and slurm in ("RUNNING", "COMPLETING"):
        if stage == "parameters":
            return {"state": "meshing", "label": "Getting ready", "progress": 0.0, "minutes_left": None}
        if stage == "saving":
            return {"state": "saving", "label": "Saving", "progress": 1.0, "minutes_left": None}
        if stage == "solving" or it is not None:
            return {"state": "solving", "label": "Solving", "progress": progress, "minutes_left": minutes_left(case)}
        if stage == "meshing" or run.get("kind") in ("rbv", "mesh"):
            return {"state": "meshing", "label": "Meshing", "progress": 0.0, "minutes_left": None}
        return {"state": "starting", "label": "Starting", "progress": 0.0, "minutes_left": None}
    if live:                                                    # pending, configuring, requeued...
        if started or case.get("restarts"):
            label = "Interrupted, waiting to continue" if case.get("restarts") else "Waiting to continue"
            return {"state": "restarting", "label": label, "progress": progress, "minutes_left": None}
        return {"state": "queued", "label": "Waiting for a computer", "progress": 0.0, "minutes_left": None}
    if case.get("stopped") or slurm.startswith("CANCELLED"):
        return {"state": "stopped", "label": "Stopped", "progress": progress, "minutes_left": None}
    if slurm in ("PREEMPTED", "TIMEOUT", "NODE_FAIL", "REQUEUED") and case.get("watched"):
        why = "Time limit reached" if slurm == "TIMEOUT" else "Interrupted"
        return {"state": "restarting", "label": f"{why}, restarting", "progress": progress, "minutes_left": None}
    if not slurm and now - run.get("created", 0) < 120 and run.get("kind") != "existing":
        return {"state": "queued", "label": "Submitted", "progress": 0.0, "minutes_left": None}
    if not slurm and run.get("kind") == "existing":
        return {"state": "stopped", "label": "Not running", "progress": progress, "minutes_left": None}
    during = {"parameters": " before meshing", "meshing": " while meshing", "solving": " while solving", "saving": " while saving"}.get(stage, "")
    return {"state": "failed", "label": "Failed" + during, "progress": progress, "minutes_left": None}


def minutes_left(case):
    if case.get("hours_left") is not None:
        return round(case["hours_left"] * 60)
    it, total, first = case.get("iteration"), case.get("iterations"), case.get("from", 0)
    began, latest = case.get("stage_at"), case.get("log_at")
    if None in (it, total, began, latest) or it - first < 10 or latest <= began:
        return None
    return round((total - it) * (latest - began) / (it - first) / 60)


def _minutes(elapsed):
    m = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", elapsed or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 1440 + h * 60 + mi + s / 60


def summarize(run):
    cases = run["cases"]
    count = lambda *states: sum(c["state"] in states for c in cases)
    total, done = len(cases), count("finished")
    active = count("starting", "meshing", "solving", "saving")
    waiting, failed, stopped, again = count("queued"), count("failed"), count("stopped"), count("restarting")
    if total == 1:
        c = cases[0]
        return {"state": c["state"], "label": c["label"], "progress": c["progress"], "minutes_left": c["minutes_left"],
                "counts": {"total": 1, "finished": done, "failed": failed}}
    state = ("solving" if active else "restarting" if again else "queued" if waiting else
             "failed" if failed else "stopped" if stopped else "finished")
    parts = [f"{done} of {total} done"]
    parts += [f"{n} {word}" for n, word in ((active, "running"), (again, "restarting"), (waiting, "waiting"),
                                            (failed, "failed"), (stopped, "stopped")) if n]
    left = None
    times = [t for t in (_minutes((c.get("job") or {}).get("elapsed")) for c in cases if c["state"] == "finished") if t]
    if active and times:
        at_once = max(1, int((run.get("spec") or {}).get("at_once", 4)))
        each = sum(times) / len(times)
        left = round((waiting + again) * each / at_once + max([c["minutes_left"] or 0 for c in cases] + [0]))
    return {"state": state, "label": ", ".join(parts), "progress": sum(c["progress"] for c in cases) / max(1, total),
            "minutes_left": left, "counts": {"total": total, "finished": done, "failed": failed}}


def human(size):
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if size >= scale:
            return f"{size / scale:,.1f} {unit}" if size / scale < 100 else f"{size / scale:,.0f} {unit}"
    return f"{size} bytes"
