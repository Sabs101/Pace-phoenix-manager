"""Runs: checking the settings, submitting to PACE, and working out how each case is doing.

Every run gets its own folder, named after the run, inside a folder the person picks
(pace_runs unless they choose another). It holds the run's scripts, settings and case
folders, so two runs can never overwrite each other's files. A run kept elsewhere is
also linked from pace_runs/, which is where the app looks for runs.
"""
import datetime
import hashlib
import json
import math
import posixpath
import re
import secrets
import shlex
import stat
import time
from pathlib import Path

from . import engine, remote, scripts
from .cluster import PaceError, exists, read_text, write_text

HERE = Path(__file__).resolve().parent
RUNS, SIMS = "pace_runs", "pace_sims"
RUN_ID = r"[A-Za-z0-9_](?:[A-Za-z0-9_ .()+@=,-]*[A-Za-z0-9_.()+@=,-])?"      # a folder in pace_runs, however it got its name
NODE_MEMORY_MB = 187_000        # 24 cores x 7,500 MB runs on a standard node; 24 x 12,000 does not fit
MAX_CASES = 500
DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
FOLDER = r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*"          # a folder inside scratch, such as RBV/landing
# Macros the app plays itself. A team macro with one of these names can only run inside its own package.
RESERVED_MACROS = {"PaceCase", "SavePlots", "BetaContinuation", "mainScript", "run", "mesh",
                   "UpdateParamsaoasweep", "ExportReportsParams", "hardcopyPlots"}
KINDS = ("single", "sweep", "mesh", "rbv", "continuation", "scripts")

DEFAULTS = {
    "kind": "single", "name": "", "sim": "", "folder": RUNS, "iterations": 1000, "use_file_stopping": False, "mesh": True, "columns": [], "rows": [], "planned": [],
    "queue": "embers", "hours": 7, "account": "paceship-rbp", "email": "",
    "nodes": 1, "cores": 24, "memory": 7500, "at_once": 4, "module": "starccmplus/20.02",
    "cfl": "file", "cfl_value": 50.0, "cfl_ramp": 200,
    "save_plots": True, "plots": "", "reports": "", "scene_macro": False,
    "custom_scripts": {}, "custom_macros": [], "entry": "",
    "stages": [], "stage_parameter": "", "stage_switch_model": False,
    "beta_name": "Beta", "beta_start": None, "beta_end": 10.0, "beta_step": 1.0,
    "beta_min": 800, "beta_max": 2000, "beta_fixed": False, "beta_keep": False,
    "outer_name": "", "outer_start": 0.0, "outer_end": 20.0, "outer_step": 5.0,
}


# ---------------------------------------------------------------- settings
def read_spec(data):
    """Turn what the screens sent into clean, typed settings, or say what's wrong."""
    spec = dict(DEFAULTS)
    data = data or {}
    spec.update({k: v for k, v in data.items() if k in DEFAULTS and v is not None})
    # Imported team files are data, never extracted or executed during import.
    # Selected Java macros are run by the managed macro at the pre-solve hook.
    raw_scripts = spec.get("custom_scripts", {})
    if not isinstance(raw_scripts, dict) or len(raw_scripts) > 100:
        raise PaceError("The custom script bundle is invalid", "Import fewer than 100 text files.", code="field", detail="custom_scripts")
    custom_scripts = {}
    total_script_bytes = 0
    for raw_name, content in raw_scripts.items():
        if not isinstance(raw_name, str) or not isinstance(content, str):
            raise PaceError("A custom script file is invalid", code="field", detail="custom_scripts")
        name = raw_name.replace("\\", "/")
        parts = name.split("/")
        if (not name or len(name) > 240 or name.startswith("/") or any(p in ("", ".", "..") for p in parts)
                or not re.fullmatch(scripts.FILE_NAME, name) or name.startswith("-")):
            raise PaceError("A custom script file name is invalid", "Use letters, numbers, spaces, dots, dashes and underscores.", code="field", detail="custom_scripts")
        if "\x00" in content:
            raise PaceError("A custom script contains binary data", code="field", detail="custom_scripts")
        size = len(content.encode("utf-8"))
        if size > 1024 * 1024:
            raise PaceError("A custom script is too large", "Each imported text file must be 1 MB or smaller.", code="field", detail="custom_scripts")
        total_script_bytes += size
        if total_script_bytes > 2 * 1024 * 1024:
            raise PaceError("The custom script bundle is too large", "Keep the total imported text below 2 MB.", code="field", detail="custom_scripts")
        if name in custom_scripts:
            raise PaceError("The custom script bundle contains duplicate paths", name, code="field", detail="custom_scripts")
        custom_scripts[name] = content.replace("\r\n", "\n").replace("\r", "\n")
    raw_macros = spec.get("custom_macros", [])
    if not isinstance(raw_macros, list) or len(raw_macros) > 30 or any(not isinstance(x, str) for x in raw_macros):
        raise PaceError("The selected custom macros are invalid", code="field", detail="custom_macros")
    custom_macros = []
    for macro in raw_macros:
        macro = macro.replace("\\", "/")
        source = custom_scripts.get(macro)
        stem = Path(macro).stem if isinstance(macro, str) else ""
        if (not source or len(macro) > 240 or not macro.lower().endswith(".java") or (stem in RESERVED_MACROS and spec["kind"] != "scripts") or stem == "PaceScripts"
                or "," in macro or macro not in scripts.macros({macro: source})):
            raise PaceError("A selected custom macro is not a runnable STAR-CCM+ macro", str(macro), code="field", detail="custom_macros")
        if stem == "SolverControls" and spec.get("cfl", "file") != "file":
            raise PaceError("This preset already generates SolverControls.java", "Keep CFL set to the simulation file to use your custom SolverControls macro, or rename the custom macro.", code="field", detail="custom_macros")
        if macro not in custom_macros:
            custom_macros.append(macro)
    spec["custom_scripts"], spec["custom_macros"] = custom_scripts, custom_macros
    # The browser sends null when a person clears a numeric input. Missing
    # keys still get defaults (e.g. older presets), but a blank active field
    # is not a request to silently choose a different simulation resource.
    if not isinstance(spec["use_file_stopping"], bool):
        raise PaceError("Choose whether to use stopping criteria from the simulation", code="field", detail="use_file_stopping")
    if spec["kind"] not in ("single", "sweep"):
        spec["use_file_stopping"] = False
    if spec["use_file_stopping"]:
        # Fixed iteration count is not applicable to STAR's native run() mode.
        spec["iterations"] = DEFAULTS["iterations"]
    required_numbers = {"hours", "nodes", "cores", "memory"}
    if spec["kind"] in ("single", "sweep") and not spec["use_file_stopping"]:
        required_numbers.add("iterations")
    if spec["kind"] in ("sweep", "rbv", "scripts"):
        required_numbers.add("at_once")
    if spec["kind"] in ("single", "sweep", "rbv", "continuation"):
        if spec["cfl"] in ("ramp", "fixed"):
            required_numbers.add("cfl_value")
        if spec["cfl"] == "ramp" and spec["kind"] != "continuation":
            required_numbers.add("cfl_ramp")
    if spec["kind"] == "continuation":
        required_numbers.update(("beta_end", "beta_step", "beta_min", "beta_max"))
        if spec["outer_name"]:
            required_numbers.update(("outer_start", "outer_end", "outer_step"))
    for key in required_numbers:
        if key in data and data[key] is None:
            spec[key] = None

    def number(key, label, low, high, whole=True):
        try:
            if isinstance(spec[key], bool):
                raise ValueError
            value = float(spec[key])
            if not math.isfinite(value) or (whole and value != int(value)):
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise PaceError(f"{label} needs to be a {'whole ' if whole else ''}number", code="field", detail=key)
        if not low <= value <= high:
            raise PaceError(f"{label} needs to be between {low:g} and {high:,g}", code="field", detail=key)
        spec[key] = int(value) if whole else value

    if spec["kind"] not in KINDS:
        raise PaceError("Choose what to run", code="field", detail="kind")
    if spec["kind"] == "continuation" and custom_macros:
        raise PaceError("Custom macros aren't supported in sideslip continuation", "Use a single run, parameter sweep or staged sweep for custom pre-solve macros.", code="field", detail="custom_macros")
    if spec["kind"] == "mesh" and custom_macros:
        raise PaceError("Custom macros don't run in mesh-only jobs", "Choose a solve run type to execute custom pre-solve macros.", code="field", detail="custom_macros")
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
    if spec["kind"] == "continuation" and spec["cfl"] == "ramp":
        raise PaceError("Sideslip continuation can't ramp the CFL number",
                        "Choose the file's own CFL or a fixed value.", code="field", detail="cfl")
    for key, label in (("account", "Account"), ("module", "STAR-CCM+ version")):
        spec[key] = str(spec[key]).strip()
        if not re.fullmatch(r"[A-Za-z0-9_./-]+", spec[key]):
            raise PaceError(f"{label} can only use letters, numbers, dots, slashes and dashes", code="field", detail=key)
    spec["email"] = str(spec["email"]).strip()
    if not re.fullmatch(r"[^@\s,;'\"]+@[^@\s,;'\"]+\.[A-Za-z]{2,}", spec["email"]):
        raise PaceError("Enter an email address", "PACE sends one message when the run ends.", code="field", detail="email")

    if spec["kind"] == "scripts":
        spec["cfl"] = "file"                                     # the scripts decide everything about the solver
        spec["entry"] = str(spec["entry"]).replace("\\", "/")
        if spec["entry"] not in scripts.choices(custom_scripts):
            raise PaceError("Choose the file that starts the scripts", "Import the script package again.", code="field", detail="entry")
        spec["custom_macros"] = [m for m in custom_macros if m != spec["entry"]]
    else:
        spec["entry"] = ""
    if spec["kind"] in ("sweep", "rbv") or (spec["kind"] == "scripts" and spec["rows"]):
        raw_columns = spec["columns"]
        _read_table(spec)
        # Validate the complete original table even when submitting only its first case.
        # Normalize it using the same original headers, including removal of a CSV ID.
        if spec["planned"]:
            full = {"columns": raw_columns, "rows": spec["planned"]}
            _read_table(full)
            if len(spec["rows"]) != 1 or full["rows"][0] != spec["rows"][0]:
                raise PaceError("The test case must match the first row of the full sweep", code="field", detail="rows")
            spec["planned"] = full["rows"]
        else:
            spec["planned"] = []
    else:
        spec["planned"] = []
    if spec["kind"] == "rbv":
        name = spec["stage_parameter"] or (spec["columns"][0] if spec["columns"] else "")
        if not isinstance(name, str) or not name.strip() or name.strip().upper() == "ID" or re.search(r'[\x00-\x1f,"]', name) or len(name) > 120:
            raise PaceError("Enter the exact name of a scalar global parameter", code="field", detail="stage_parameter")
        spec["stage_parameter"] = name.strip()
        if not isinstance(spec["stage_switch_model"], bool):
            raise PaceError("Choose whether to switch the SST constitutive model", code="field", detail="stages")
        stages = []
        requested = spec["stages"]
        if not requested:
            raise PaceError("Add at least one stage", code="field", detail="stages")
        if not isinstance(requested, list) or len(requested) > 500:
            raise PaceError("Enter at most 500 stages", code="field", detail="stages")
        for s in requested:
            try:
                if not isinstance(s, (list, tuple)) or len(s) != 3 or isinstance(s[0], bool) or isinstance(s[1], bool):
                    raise ValueError
                angle, iterations, qcr = float(s[0]), float(s[1]), s[2]
                if not math.isfinite(angle) or not math.isfinite(iterations) or iterations != int(iterations) or not isinstance(qcr, bool):
                    raise ValueError
                stages.append([angle, int(iterations), qcr])
            except (TypeError, ValueError, IndexError, OverflowError, KeyError):
                raise PaceError("Each stage needs a finite value, whole number of iterations and a QCR on/off setting", code="field", detail="stages")
        if any(s[1] < 1 for s in stages) or sum(s[1] for s in stages) > 100_000:
            raise PaceError("Each stage needs at least 1 iteration; total must not exceed 100,000", code="field", detail="stages")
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
        spec["beta_name"] = str(spec["beta_name"]).strip()
        if not spec["beta_name"]:
            raise PaceError("Name the angle parameter", code="field", detail="beta_name")
        spec["outer_name"] = str(spec["outer_name"]).strip()
        if spec["outer_name"]:
            if spec["outer_name"] == spec["beta_name"]:
                raise PaceError("Choose two distinct global parameters", code="field", detail="outer_name")
            for key, label in (("outer_start", "Second parameter start"), ("outer_end", "Second parameter end")):
                number(key, label, -1e6, 1e6, whole=False)
            number("outer_step", "Second parameter step", 1e-6, 1e6, whole=False)
            if spec["beta_start"] is None:
                raise PaceError("Enter the first angle", "A two-parameter sweep needs a starting angle.", code="field", detail="beta_start")
            # Match the continuation macro's own range constraints before a job array is allocated.
            def axis_count(lo, hi, step, field):
                n = round((hi-lo)/step)
                if hi < lo or n > 1000 or not math.isclose(lo+n*step, hi, abs_tol=1e-7):
                    raise PaceError("Sweep range must contain at most 1,001 increasing, evenly spaced points", code="field", detail=field)
                return n+1
            outer_count = axis_count(spec["outer_start"], spec["outer_end"], spec["outer_step"], "outer_end")
            inner_count = axis_count(spec["beta_start"], spec["beta_end"], spec["beta_step"], "beta_end")
            if outer_count * inner_count > 10_000:
                raise PaceError("A continuation sweep can contain at most 10,000 operating points", code="field", detail="outer_end")
        if spec["beta_min"] > spec["beta_max"]:
            raise PaceError("Fewest iterations cannot exceed most iterations", code="field", detail="beta_min")
    return spec


def _read_table(spec):
    def fail(message, help=""):
        raise PaceError(message, help, code="field", detail="rows")

    if not isinstance(spec["columns"], list) or not all(isinstance(c, str) for c in spec["columns"]):
        fail("Parameter names must be text")
    raw = [c.strip() for c in spec["columns"]]
    if not raw or any(not c for c in raw):
        fail("Name every parameter column or remove unused columns")
    if any(re.search(r'[,\t\r\n"]', c) for c in raw):
        fail("Parameter names cannot contain commas, quotes, tabs or line breaks")
    keys = ["ID" if c.upper() == "ID" else c for c in raw]
    if len(set(keys)) != len(keys):
        fail("Two columns in the case table have the same name")
    # ID is metadata, never passed to the solver as a user parameter.
    keep = [i for i, c in enumerate(keys) if c != "ID"]
    columns = [raw[i] for i in keep]
    if not columns:
        fail("Add at least one parameter to the case table")
    if not isinstance(spec["rows"], list) or not spec["rows"]:
        fail("Add at least one case to the table")
    if len(spec["rows"]) > MAX_CASES:
        fail(f"That's {len(spec['rows'])} cases; the limit is {MAX_CASES}", "Split them into smaller sweeps.")
    rows = []
    for n, row in enumerate(spec["rows"]):
        if not isinstance(row, (list, tuple)) or len(row) != len(raw):
            fail(f"Case {n} must have exactly {len(raw)} values")
        cells = [str(row[i]).strip() if isinstance(row[i], (str, int, float)) and not isinstance(row[i], bool) else "" for i in keep]
        for c, v in zip(columns, cells):
            if not DECIMAL.fullmatch(v) or not math.isfinite(float(v)):
                fail(f"Case {n}: {c} needs a finite number" + (f", not “{v}”" if v else ""))
        rows.append(cells)
    spec["columns"], spec["rows"] = columns, rows


def case_numbers(spec):
    if spec["kind"] in ("sweep", "rbv", "scripts"):
        return list(range(max(1, len(spec["rows"]))))
    if spec["kind"] == "continuation" and spec["outer_name"]:
        return list(range(round((spec["outer_end"] - spec["outer_start"]) / spec["outer_step"]) + 1))
    return [0]


# ---------------------------------------------------------------- scripts
def _fill(text, values):
    for key, value in values.items():
        text = text.replace(f"@@{key}@@", str(value))
    return text


def build_watcher(spec, cases, script, watcher, header=None, tries=None):
    """The helper job that sends an interrupted case back in. header keeps an older run's own #SBATCH lines."""
    free = spec["queue"] == "embers"
    header = header or "\n".join(["#!/bin/bash", f"#SBATCH --job-name={'pace-rbv-recovery' if watcher.startswith('rbv') else 'pace-recover'}",
                                  f"#SBATCH --account={spec['account']}", f"#SBATCH --qos={spec['queue']}", "#SBATCH --nodes=1", "#SBATCH --ntasks=1",
                                  "#SBATCH --mem=256M", "#SBATCH --time=00:10:00", "#SBATCH --requeue", "#SBATCH --output=case_%a/recovery-%A_%a.out"])
    # Paid time is the team's money, so the app resubmits far fewer times there.
    return _fill(header + "\n" + engine.job_file("recover.sbatch"), {
        "SCRIPT": script, "WATCHER": watcher, "AT_ONCE": max(1, min(spec["at_once"], cases)), "NEEDS_SAVE": int(script == "rbv_run.sbatch"),
        "STUCK": 10 if free else 2, "TRIES": min(tries or 100, 100 if free else 2), "CLEAN_SUBMIT_ENV": engine.CLEAN_SUBMIT_ENV})


def build_files(spec, scene_macro=None):
    """{file name: text} for the run folder, plus the names of the job and recovery scripts."""
    cases = case_numbers(spec)
    job = re.sub(r"[^A-Za-z0-9_.-]+", "-", spec["name"]).strip("-.")[:40] or "pace-run"
    walltime = f"{spec['hours']}:00:00"
    array = f"0-{len(cases) - 1}%{spec['at_once']}"
    table = ("ID," + ",".join(spec["columns"]) + "\n" + "".join(f"{i}," + ",".join(r) + "\n" for i, r in enumerate(spec["rows"]))) if spec["kind"] in ("sweep", "rbv", "scripts") and spec["rows"] else ""
    files = {}
    custom_files = {f"team_scripts/{name}": content for name, content in spec.get("custom_scripts", {}).items()}
    custom_macros = [f"team_scripts/{name}" for name in spec.get("custom_macros", [])]

    if spec["kind"] == "scripts":
        entry, program = spec["entry"], scripts.is_program(spec["entry"])
        resume = scripts.can_resume(spec["custom_scripts"], entry)
        files["PaceScripts.java"] = engine.job_file("PaceScripts.java")
        files["PaceReports.java"] = engine.build_export_reports([]).replace("class ExportReportsParams ", "class PaceReports ")
        files["PacePlots.java"] = engine.build_save_plots(["*"], 1600, 900).replace("class SavePlots ", "class PacePlots ")
        files["pace_case.properties"] = "".join(f"{k}={v}\n" for k, v in {
            "entry": spec["entry"], "custom_macros": ",".join(spec["custom_macros"]),
            "solves": "true" if any(map(scripts.solves, scripts.macros(spec["custom_scripts"]).values())) else "false"}.items())
        if table:
            files["userParamsSweep.csv"] = table
        files["pace_job.sbatch"] = engine.build_rbv_sbatch(job, spec["account"], spec["nodes"], spec["cores"], spec["memory"], walltime, spec["queue"],
                                                           array, spec["email"], spec["module"], resume=resume and not program,
                                                           **({"macro": "team_scripts/" + entry, "check": "", "program": entry, "inputs": scripts.input_names(spec["custom_scripts"], entry)}
                                                              if program else {"macro": "PaceScripts.java", "check": "PaceScripts"}))
        files["recover.sbatch"] = build_watcher(spec, len(cases), "pace_job.sbatch", "recover.sbatch", tries=None if resume else 10)
        files.update(custom_files)
        return files, "pace_job.sbatch", "recover.sbatch"

    if spec["kind"] == "rbv":
        for name in engine.RBV_MACROS:
            files[name] = engine.build_rbv_run(spec["stages"], spec["stage_parameter"], spec["stage_switch_model"]) if name == "run.java" else engine.job_file(name)
        files["mainScript.java"] = engine.build_rbv_main(spec["cfl"] != "file", custom_macros)
        files.update(custom_files)
        if spec["cfl"] != "file":
            files["SolverControls.java"] = engine.build_solver_controls(spec["cfl_value"], spec["cfl"] == "ramp", spec["cfl_ramp"])
        files["userParamsSweep.csv"] = table
        files["rbv_run.sbatch"] = engine.build_rbv_sbatch(job, spec["account"], spec["nodes"], spec["cores"], spec["memory"],
                                                          walltime, spec["queue"], array, spec["email"], spec["module"])
        files["rbv_recovery.sbatch"] = build_watcher(spec, len(cases), "rbv_run.sbatch", "rbv_recovery.sbatch")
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
                fixed_cfl=spec["cfl_value"] if spec["cfl"] == "fixed" else None)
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
        files.update(custom_files)
        return files, "run.sbatch", None

    mesh_only = spec["kind"] == "mesh"
    files["PaceCase.java"] = engine.job_file("PaceCase.java")
    files["mesh.java"] = engine.MESH_JAVA
    report_names = engine.parse_names(spec["reports"])
    files["ExportReportsParams.java"] = (engine.job_file("ExportReportsParams.java")
                                         if spec.get("use_file_stopping") and not report_names
                                         else engine.build_export_reports(report_names))
    if spec["save_plots"]:
        plot_names = engine.parse_names(spec["plots"])
        if spec.get("use_file_stopping") and not plot_names:
            # Match the team's native all-plot export, retaining its robust per-plot handling.
            files["SavePlots.java"] = engine.job_file("hardcopyPlots.java").replace("class hardcopyPlots ", "class SavePlots ", 1)
        else:
            files["SavePlots.java"] = engine.build_save_plots(plot_names or ["*"], 1600, 900)
    if spec["cfl"] != "file":
        files["SolverControls.java"] = engine.build_solver_controls(spec["cfl_value"], spec["cfl"] == "ramp", spec["cfl_ramp"])
    if spec["rows"] and spec["kind"] == "sweep":
        files["UpdateParamsaoasweep.java"] = engine.job_file("UpdateParamsaoasweep.java")
        files["userParamsSweep.csv"] = table
    if scene_macro:
        files["hardcopyPlots.java"] = scene_macro
    yes = lambda flag: "true" if flag else "false"
    properties = {
        "update_parameters": yes("userParamsSweep.csv" in files), "mesh": yes(spec["mesh"] or mesh_only),
        "iterations": 0 if mesh_only else spec["iterations"], "use_file_stopping": yes(spec.get("use_file_stopping", False)), "chunk": 10, "interruption_minutes": 120 if spec["queue"] == "embers" else 720,
        "solver_controls": yes(spec["cfl"] != "file"), "save_plots": yes(spec["save_plots"]),
        "hardcopy_plots": yes(bool(scene_macro)), "custom_macros": ",".join(custom_macros)}
    if spec.get("use_file_stopping"):
        properties.pop("iterations")  # no artificial solver target
    files["pace_case.properties"] = "".join(f"{k}={v}\n" for k, v in properties.items())
    files["run.sbatch"] = _fill(engine.job_file("run.sbatch"), {
        "JOB": job, "ACCOUNT": spec["account"], "QOS": spec["queue"], "NODES": spec["nodes"], "NTASKS": spec["cores"],
        "MEM": spec["memory"], "WALLTIME": walltime, "ARRAY": array, "EMAIL": spec["email"], "MODULE": spec["module"]})
    files["recover.sbatch"] = build_watcher(spec, len(cases), "run.sbatch", "recover.sbatch")
    files.update(custom_files)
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
    if spec["kind"] == "scripts":
        add("ok", "File found on PACE", human(size))
    elif not meshing and size < 60e6:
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
    if spec["kind"] == "scripts":
        for text in scripts.warnings(spec["custom_scripts"], spec["entry"]):
            add("warn", "Check the team scripts", text)
    if spec["kind"] in ("sweep", "rbv") or (spec["kind"] == "scripts" and spec["rows"]):
        add("warn", "Compare these names with your .sim: " + ", ".join(spec["columns"]),
            "They must match its global parameters exactly, including capital letters. " +
            "A case with a name that doesn't match stops before meshing.")
    if spec.get("use_file_stopping"):
        add("warn", "Stopping criteria are taken from the .sim",
            "Verify the Maximum Steps and convergence criteria in STAR-CCM+ before submitting. Enable STAR Auto Save for solver-progress recovery; without it, a restart uses the pre-solve checkpoint. No fixed iteration goal or ETA is available.")
    if spec["kind"] == "rbv":
        add("warn", f"Staged parameter: {spec['stage_parameter']}",
            "The same mesh is reused for every stage. Only vary parameters that do not need remeshing. Enable STAR Auto Save in your .sim before submitting." +
            (" The selected model must support the SST Linear/QCR option." if spec["stage_switch_model"] else ""))
    if len(cases) > 1 and spec["kind"] != "continuation":
        add("ok" if len(cases) <= 20 else "warn", f"{len(cases)} cases, {min(spec['at_once'], len(cases))} at a time",
            f"Each solved file is often 2 to 6 GB, so expect about {len(cases) * 2:,} to {len(cases) * 6:,} GB on PACE.")
    files, script, _ = build_files(spec)
    _, err, status = cluster.run(f"set -e\ncd {shlex.quote(cluster.scratch)}\n{engine.CLEAN_SUBMIT_ENV}\nsbatch --test-only <<'PACE_EOF'\n{files[script]}\nPACE_EOF\n")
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
            try:
                sftp.mkdir(path)
            except IOError:
                if not exists(sftp, path):
                    raise


def _reserve_submission(sftp, cluster, request_id):
    """A browser draft has one durable submission reservation, even across reconnects.

    mkdir is exclusive on PACE. Never retry an uncertain submission automatically.
    A deliberately new draft gets a new identifier; ordinary direct callers may omit it.
    """
    if request_id is None:
        return None, None
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-fA-F0-9-]{16,64}", request_id):
        raise PaceError("Invalid submission identifier", code="field", detail="request_id")
    reservation = cluster.path(f"{RUNS}/.pace_submit_{request_id.lower()}")
    try:
        sftp.mkdir(reservation)
    except IOError:
        if not exists(sftp, reservation):
            raise
        try:
            run_id = read_text(sftp, f"{reservation}/run_id").strip()
            if re.fullmatch(RUN_ID, run_id) and run_id not in (".", ".."):
                where = cluster.path(f"{RUNS}/{run_id}")
                old = json.loads(read_text(sftp, f"{where}/run.json"))
                if old.get("cases") and all(exists(sftp, f"{where}/case_{i}/.pace_last_job") and
                                            not exists(sftp, f"{where}/case_{i}/.pace_submit_pending")
                                            for i in old["cases"]):
                    return reservation, run_id
                raise PaceError("This submission's outcome is not confirmed",
                                f"Check the existing run {run_id}. No duplicate was submitted.", code="unsure")
        except (IOError, ValueError):
            pass
        raise PaceError("This submission is already being prepared or its outcome is unknown",
                        "Check Runs and PACE files before starting a new run. Do not submit the same job again.", code="unsure")
    return reservation, None


def submit(cluster, spec, request_id=None):
    cases = case_numbers(spec)
    base = spec.get("folder") or RUNS
    q = shlex.quote
    with cluster.sftp() as sftp:
        if not exists(sftp, cluster.path(spec["sim"])):          # before anything is made or submitted
            raise PaceError(f"{posixpath.basename(spec['sim'])} isn't on PACE under that name any more",
                            "It may have been renamed, moved or deleted. Go back to Simulation and choose it again.", code="missing")
        scene = None
        if spec["scene_macro"] and spec["kind"] in ("single", "sweep"):
            source = cluster.path("hardcopyPlots.java")
            if not exists(sftp, source):
                raise PaceError("hardcopyPlots.java isn't in your scratch folder", "Upload it under PACE files, or turn off scene pictures.")
            scene, _ = engine.patch_hardcopy(read_text(sftp, source))
        files, script, watcher = build_files(spec, scene)
        _make_folders(cluster, sftp, RUNS)
        _make_folders(cluster, sftp, base)
        reservation, previous = _reserve_submission(sftp, cluster, request_id)
        if previous:
            return previous
        leaf = _free_name(sftp, cluster.path(base), engine.clean_folder_name(spec["name"])[:60])
        folder = cluster.path(f"{base}/{leaf}")
        sftp.mkdir(folder)
        run_id, link = leaf, None
        if base != RUNS:
            run_id = _free_name(sftp, cluster.path(RUNS), leaf)
            link = cluster.path(f"{RUNS}/{run_id}")
            sftp.symlink(folder, link)
        manifest = {"name": spec["name"], "kind": spec["kind"], "cases": cases, "created": time.time(), "script": script,
                    "watcher": watcher, "spec": spec, "folder": f"{base}/{leaf}"}
        if reservation:
            write_text(sftp, f"{reservation}/run_id", run_id)
        files["run.json.new"] = json.dumps(manifest, indent=1)
        for name, text in files.items():
            parent = posixpath.dirname(name)
            if parent:
                _make_folders(cluster, sftp, f"{base}/{leaf}/{parent}")
            write_text(sftp, f"{folder}/{name}", text)
    listed = " ".join(map(str, cases))
    setup = f"""set -e
cd {q(folder)}
# Only a refusal *before* any real sbatch call permits cleanup.
{engine.CLEAN_SUBMIT_ENV}
if ! sbatch --test-only {q(script)}; then echo PACE_REJECTED_BEFORE_SUBMIT; exit 41; fi
link() {{ ln "$1" "$2" 2>/dev/null || cp "$1" "$2"; }}
link {q(cluster.path(spec['sim']))} base.sim
for i in {listed}; do
  mkdir -p case_$i
  {'' if spec['kind'] == 'continuation' else 'cp --reflink=auto base.sim case_$i/case$i.sim' if spec['kind'] == 'scripts' else 'link base.sim case_$i/case$i.sim'}
  {'cp -r team_scripts/. case_$i/' if spec['kind'] == 'scripts' else ''}
  if [ -f pace_case.properties ]; then cp pace_case.properties case_$i/; fi
  if [ -f userParamsSweep.csv ]; then cp userParamsSweep.csv case_$i/; sed -n "1p;$((i+2))p" userParamsSweep.csv > case_$i/userParams.csv; fi
done
# Publish the complete manifest before any job is allowed to start.
{_control_lock()}
mv run.json.new run.json
{_submit_lines(script, watcher, cases)}
"""
    try:
        out, err, status = cluster.run(setup, timeout=180 + 2 * len(cases))
    except Exception as exc:
        raise PaceError("PACE didn't confirm the run",
                        "It may still have started. Check Runs before submitting again. Its files have been kept.", code="unsure", detail=str(exc)[:400]) from exc
    if status == 41 and "PACE_REJECTED_BEFORE_SUBMIT" in out.splitlines():
        # The shell explicitly confirms it never reached a real submission.
        cluster.run(f"rm -rf -- {q(folder)}" + (f"; rm -f -- {q(link)}" if link else "")
                    + (f"; rm -rf -- {q(reservation)}" if reservation else ""))
        raise PaceError("PACE won't accept this job", plain_slurm(err), code="refused", detail=err[-600:])
    if status != 0:
        raise PaceError("PACE didn't confirm the run",
                        "The job may have been accepted. Its files were kept. Check Runs and the PACE queue before trying again.",
                        code="unsure", detail=err[-600:])
    return run_id


def _control_lock():
    return 'exec 7>.pace_control.lock\nflock -n 7 || { echo "PACE_CONTROL_BUSY" >&2; exit 42; }'


def _queue_lines():
    """Fail closed; never let a failing squeue pipeline look like an empty queue.

    Only numeric Slurm IDs from the canonical work directory may be acted on.
    The run lock also serializes current app recovery watchers and manual actions.
    """
    return r"""real=$(pwd -P)
queue=$(squeue -h -r -u "$USER" -o '%i|%Z|%j') || { echo PACE_QUEUE_UNAVAILABLE >&2; exit 43; }
ids=""
while IFS='|' read -r jid workdir jobname; do
  [ -n "$jid" ] || continue
  [[ "$workdir" = /* ]] || { echo PACE_QUEUE_UNAVAILABLE >&2; exit 43; }
  w=$(readlink -f -- "$workdir") || { echo PACE_QUEUE_UNAVAILABLE >&2; exit 43; }
  [ "$w" = "$real" ] || continue
  [[ "$jid" =~ ^[0-9]+(_[0-9]+)?$ ]] || { echo PACE_QUEUE_UNAVAILABLE >&2; exit 43; }
  ids="$ids $jid"
done <<< "$queue"
"""


def _submit_lines(script, watcher, cases, array=""):
    listed = " ".join(map(str, cases))
    lines = [engine.CLEAN_SUBMIT_ENV, f"for i in {listed}; do touch case_$i/.pace_recovery_start case_$i/.pace_submit_pending; done",
             "touch submitted.flag",
             f"job=$(sbatch --parsable {array} {shlex.quote(script)}); job=${{job%%;*}}",
             '[[ "$job" =~ ^[0-9]+$ ]] || { echo "Invalid submission receipt" >&2; exit 44; }',
             'echo "job=$job"',
             f'for i in {listed}; do printf "%s\\n" "${{job}}_$i" > case_$i/.pace_last_job.new; mv -f case_$i/.pace_last_job.new case_$i/.pace_last_job; rm -f case_$i/.pace_submit_pending; done']
    if watcher:
        # One job per case. Eight at a time, so a sweep of hundreds is registered in seconds, not minutes.
        lines.append(f'export PACE_JOB=$job PACE_WATCHER={shlex.quote(watcher)}\n'
                     f"printf '%s\\n' {listed} | xargs -P 8 -n 1 bash -c '"
                     'touch "case_$1/.pace_watcher_missing"; if sbatch --dependency="afterany:${PACE_JOB}_$1" --array="$1" "$PACE_WATCHER" "${PACE_JOB}_$1" "$1" > /dev/null; then '
                     'rm -f "case_$1/.pace_watcher_missing"; else echo "no watcher for case $1" >&2; fi\' _')
    return "\n".join(lines)


def _manifest(cluster, run_id):
    if not re.fullmatch(RUN_ID, run_id) or run_id in (".", ".."):
        raise PaceError("That run doesn't exist", code="missing")
    folder = cluster.path(f"{RUNS}/{run_id}")
    with cluster.sftp() as sftp:
        try:
            return folder, json.loads(read_text(sftp, f"{folder}/run.json"))
        except (IOError, ValueError) as exc:
            raise PaceError("That run doesn't exist on PACE any more", code="missing") from exc


def _control_error(err, *, stopping=False):
    if "PACE_CONTROL_BUSY" in err:
        return PaceError("Another job action is in progress", "Wait a moment, refresh the run and try again.", code="busy")
    if "PACE_QUEUE_UNAVAILABLE" in err:
        return PaceError("PACE's queue couldn't be checked", "No job action was confirmed. Refresh and try again when Slurm is responding.", code="busy")
    if "PACE_CASE_BUSY" in err:
        return PaceError("A selected case or its recovery job is still active", "Wait until it is stopped or finished before starting again.", code="busy")
    if "PACE_UNCERTAIN" in err:
        return PaceError("The previous submission hasn't been confirmed", "Check the job in PACE before trying again. No new job action was submitted.", code="unsure")
    if "PACE_ALREADY_FINISHED" in err:
        return PaceError("A case has a completion marker", "Check the saved result. A finished simulation will not be overwritten.", code="busy")
    if "PACE_REPAIR_CHANGED" in err:
        return PaceError("The missing-result recovery is no longer safe",
                         "The result, completion marker or checkpoint changed. Refresh before trying again.", code="busy")
    if "PACE_RESTART_REJECTED" in err:
        return PaceError("PACE won't accept these restart settings", plain_slurm(err.replace("PACE_RESTART_REJECTED", "")), code="refused")
    if "PACE_FILES_CHANGED" in err:
        return PaceError("Run settings changed while preparing this action", "Refresh and try again.", code="busy")
    return PaceError("PACE couldn't confirm the stop" if stopping else "PACE didn't confirm the restart",
                     "Check Runs before trying again. Your files have been kept.", code="unsure", detail=err[-600:])


def stop(cluster, run_id, case=None):
    """Cancel exactly the chosen case (including its watcher), or the entire run."""
    folder, manifest = _manifest(cluster, run_id)
    if case is not None and (type(case) is not int or case not in manifest["cases"]):
        raise PaceError("That case doesn't exist", code="missing")
    command = ["set -e", f"cd {shlex.quote(folder)}", _control_lock(), _queue_lines(),
               _stop_guard(manifest["cases"] if case is None else [case])]
    if case is None:
        command.append('touch .pace_stop_all')
    else:
        command.extend([f'selected=""; for j in $ids; do [[ "$j" == *_* ]] || {{ echo PACE_QUEUE_UNAVAILABLE >&2; exit 43; }}; case "$j" in *_{case}) selected="$selected $j";; esac; done; ids="$selected"',
                        f'touch .pace_stop_case_{case}'])
    command.append('for j in $ids; do touch ".pace_stop_$j"; done')
    command.append('[ -z "$ids" ] || scancel $ids')
    _, err, status = cluster.run("\n".join(command))
    if status != 0:
        raise _control_error(err, stopping=True)


def upgrade_machinefile_script(text):
    """Patch older app-generated jobs in place, preserving macros and checkpoint logic."""
    template = engine.job_file("run.sbatch")
    block = template.split("# PACE_SHARED_MACHINEFILE_V1", 1)[1].split("\n\nLOG=", 1)[0]
    block = "# PACE_SHARED_MACHINEFILE_V1" + block
    pattern = r'^MACHINEFILE="\$\{TMPDIR:-/tmp\}/machinefile\.\$\{SLURM_JOB_ID\}"\n(?:[^\n]+\n)*?(?:NP=\$\(wc -l < "\$\{MACHINEFILE\}"\)|SLURM_NTASKS=\$\(wc -l < "\$MACHINEFILE"\))'
    updated, count = (text, 0) if "# PACE_SHARED_MACHINEFILE_V1" in text else re.subn(pattern, lambda _: block, text, count=1, flags=re.M)
    if count:
        updated = updated.replace('-np "$SLURM_NTASKS"', '-np "$NP"')
        updated = updated.replace('rm -f "${MACHINEFILE}"', 'pace_cleanup_machinefile')
    if "# PACE_SHARED_MACHINEFILE_V1" in updated:
        if "# PACE_SLURM_MEMORY_V1" not in updated:
            memory = template.split("pace_make_machinefile() {\n", 1)[1].split('  local expected=', 1)[0]
            updated = updated.replace("pace_make_machinefile() {\n", "pace_make_machinefile() {\n" + memory, 1)
        if "# PACE_ATTEMPT_V1" not in updated:
            attempt = "# PACE_ATTEMPT_V1" + template.split("# PACE_ATTEMPT_V1", 1)[1].split("\n\n", 1)[0] + "\n"
            directives = list(re.finditer(r"^#SBATCH[^\n]*\n", updated, re.M))
            if directives:
                pos = directives[-1].end()
                updated = updated[:pos] + "\n" + attempt + updated[pos:]
    return updated


def _stop_guard(cases):
    """An empty queue is not proof of cancellation while acceptance is unconfirmed."""
    listed = " ".join(map(str, cases))
    return f"for i in {listed}; do\n" + r"""
  d="case_$i"
  [ ! -e "$d/.pace_submit_pending" ] || { echo PACE_UNCERTAIN >&2; exit 47; }
  if [ -f "$d/.pace_last_job" ]; then
    previous=$(cat "$d/.pace_last_job")
    [[ "$previous" =~ ^[0-9]+_[0-9]+$ ]] || { echo PACE_UNCERTAIN >&2; exit 47; }
    case " $ids " in *" $previous "*) continue;; esac
    accounting=$(sacct -X -n -P -j "$previous" -o JobID,State) || { echo PACE_QUEUE_UNAVAILABLE >&2; exit 43; }
    state=$(printf '%s\n' "$accounting" | awk -F'|' -v id="$previous" '$1==id {print $2; exit}')
    state=${state%% *}; state=${state%+}
    case "$state" in COMPLETED|FAILED|CANCELLED|TIMEOUT|NODE_FAIL|PREEMPTED|OUT_OF_MEMORY|BOOT_FAIL|DEADLINE|REVOKED) ;;
      *) echo PACE_UNCERTAIN >&2; exit 47;;
    esac
  fi
done
"""


def _restart_guard(cases, all_idle, recover_missing=(), kind="single"):
    listed = " ".join(map(str, cases))
    repair = " ".join(map(str, recover_missing))
    # A previously finished case may only be reopened when explicitly selected
    # for missing-result recovery and a compatible checkpoint still exists.
    suffix = "meshed" if kind == "mesh" else "solved"
    checkpoint = r"""
    found=0
    for f in "$d/"*@*.sim; do
      [[ "${f##*/}" =~ @[0-9]+\.sim$ && "${f##*/}" != saving_* && -f "$f" && -s "$f" ]] && found=1
    done
    [ "$found" = 1 ] || { echo PACE_REPAIR_CHANGED >&2; exit 50; }
""" if kind == "rbv" else r"""
    [ -f "$d/case${i}_checkpoint.sim" ] && [ -s "$d/case${i}_checkpoint.sim" ] || { echo PACE_REPAIR_CHANGED >&2; exit 50; }
"""
    marker_guard = f"""
  case " {repair} " in
    *" $i "*)
      {{ [ -e "$d/case_finished.flag" ] || [ -e "$d/sweep_finished.flag" ]; }} || {{ echo PACE_REPAIR_CHANGED >&2; exit 50; }}
      [ ! -s "$d/case${{i}}_{suffix}.sim" ] || {{ echo PACE_ALREADY_FINISHED >&2; exit 46; }}
      {checkpoint}
      ;;
    *) [ ! -e "$d/case_finished.flag" ] && [ ! -e "$d/sweep_finished.flag" ] || {{ echo PACE_ALREADY_FINISHED >&2; exit 46; }} ;;
  esac
"""
    return r"""# Refuse active solvers *and* their queued dependency watchers.
for j in $ids; do
  [[ "$j" == *_* ]] || { echo PACE_CASE_BUSY >&2; exit 45; }
  caseid=${j##*_}
  """ + ('echo PACE_CASE_BUSY >&2; exit 45' if all_idle else f'case " {listed} " in *" $caseid "*) echo PACE_CASE_BUSY >&2; exit 45;; esac') + r"""
done
""" + f"for i in {listed}; do\n" + r"""
  d="case_$i"
  [ -d "$d" ] || { echo "Missing case folder" >&2; exit 1; }
""" + marker_guard + r"""
  # A lost response between sbatch and recording the job id is not permission
  # to submit a new job. A recorded job also needs a terminal accounting state
  # in case its recent submission has not appeared in squeue yet.
  [ ! -e "$d/.pace_submit_pending" ] || { echo PACE_UNCERTAIN >&2; exit 47; }
  if [ -f "$d/.pace_last_job" ]; then
    previous=$(cat "$d/.pace_last_job")
    [[ "$previous" =~ ^[0-9]+_[0-9]+$ ]] || { echo PACE_UNCERTAIN >&2; exit 47; }
    accounting=$(sacct -X -n -P -j "$previous" -o JobID,State) || { echo PACE_QUEUE_UNAVAILABLE >&2; exit 43; }
    state=$(printf '%s\n' "$accounting" | awk -F'|' -v id="$previous" '$1==id {print $2; exit}')
    state=${state%% *}; state=${state%+}
    case "$state" in COMPLETED|FAILED|CANCELLED|TIMEOUT|NODE_FAIL|PREEMPTED|OUT_OF_MEMORY|BOOT_FAIL|DEADLINE|REVOKED) ;;
      *) echo PACE_UNCERTAIN >&2; exit 47;;
    esac
  fi
done
"""


def _upgrade_watcher(text, spec, cases, script, watcher):
    """Give a run submitted by an earlier version today's recovery logic, under its own #SBATCH lines."""
    header = "\n".join(l for l in text.splitlines() if l.startswith(("#!", "#SBATCH")))
    qos = re.search(r"--qos=(\S+)", header)
    return build_watcher({"at_once": 4, **spec, "queue": qos[1] if qos else "inferno"}, cases, script, watcher, header)


def restart(cluster, run_id, cases, changes=None, *, recover_missing=()):
    """Submit cases safely again, keeping their existing files and checkpoint rules."""
    folder, manifest = _manifest(cluster, run_id)
    script, watcher = manifest.get("script"), manifest.get("watcher")
    if not isinstance(cases, (list, tuple)) or any(type(c) is not int or c not in manifest["cases"] for c in cases):
        raise PaceError("Choose valid cases", code="field")
    cases = sorted(set(cases))
    if not cases or not script:
        raise PaceError("There's nothing to start again in this run")
    kind = manifest.get("kind")
    if any(type(n) is not int or n not in cases for n in recover_missing) or (recover_missing and kind not in ("single", "mesh", "sweep", "rbv")):
        raise PaceError("Choose a valid missing-result case to recover", code="field")
    recover_missing = sorted(set(recover_missing))
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", n) and n not in (".", "..") for n in [script] + ([watcher] if watcher else [])):
        raise PaceError("The run's script names are invalid")
    options = [("hours", "time", 1, 500, ":00:00"), ("memory", "mem-per-cpu", 256, 262_144, "M")]
    if manifest.get("kind") != "continuation":
        options.extend([("nodes", "nodes", 1, 10, ""), ("cores", "ntasks-per-node", 1, 64, "")])
    spec = dict(manifest.get("spec") or {})
    nonce = secrets.token_hex(8)
    edits, guards, temp = [], [], []
    candidate = script
    with cluster.sftp() as sftp:
        def stage(name, revised, raw):
            guards.append(f'[ "$(sha256sum -- {shlex.quote(name)} | cut -d " " -f1)" = {hashlib.sha256(raw).hexdigest()} ] || {{ echo PACE_FILES_CHANGED >&2; exit 48; }}')
            if revised.encode("utf-8") == raw:
                return name
            pending = f".pace-{nonce}-{name}"
            write_text(sftp, f"{folder}/{pending}", revised)
            temp.append(pending)
            edits.append(f"mv -f -- {shlex.quote(pending)} {shlex.quote(name)}")
            return pending

        def raw_file(name):
            with sftp.open(f"{folder}/{name}", "rb") as f:
                return f.read()

        raw = raw_file(script)
        original = raw.decode("utf-8").replace("\r\n", "\n")
        updated = upgrade_machinefile_script(original)
        resource_change = False
        for key, flag, low, high, suffix in options:
            if not changes or key not in changes:
                continue
            try:
                if isinstance(changes[key], bool):
                    raise ValueError
                num = float(changes[key])
                value = int(num)
                if not math.isfinite(num) or value != num or not low <= value <= high:
                    raise ValueError
            except (ValueError, TypeError, OverflowError):
                raise PaceError(f"Enter a whole number between {low} and {high}", code="field", detail=key)
            updated, count = re.subn(rf"^#SBATCH --{flag}=.*$", f"#SBATCH --{flag}={value}{suffix}", updated, flags=re.M)
            if count != 1:
                raise PaceError(f"Can't change {key} in this job script", code="field", detail=key)
            resource_change |= value != spec.get(key, DEFAULTS[key])
            spec[key] = value
        # Do not modify any shared launcher while another task may use it.
        manifest_raw = raw_file("run.json")
        if json.loads(manifest_raw) != manifest:
            raise PaceError("Run settings changed", "Refresh and try again.", code="busy")
        if original != updated:
            if "# PACE_SLURM_MEMORY_V1" not in original and "# PACE_SLURM_MEMORY_V1" in updated:
                backup = f"{script}.before-" + ("machinefile-fix" if "# PACE_SHARED_MACHINEFILE_V1" not in original else "memory-fix")
                if not exists(sftp, f"{folder}/{backup}"):
                    # Unique staging file, published only under the remote lock.
                    pending = f".pace-{nonce}-backup"
                    write_text(sftp, f"{folder}/{pending}", original)
                    temp.append(pending)
                    edits.append(f"[ -e {shlex.quote(backup)} ] || mv -- {shlex.quote(pending)} {shlex.quote(backup)}")
        candidate = stage(script, updated, raw)
        if watcher:
            watcher_raw = raw_file(watcher)
            before = watcher_raw.decode("utf-8").replace("\r\n", "\n")
            after = _upgrade_watcher(before, spec, len(manifest["cases"]), script, watcher)
            stage(watcher, after, watcher_raw)
        manifest["spec"] = spec
        stage("run.json", json.dumps(manifest, indent=1), manifest_raw)
    # All temporary files are unique; cleanup cannot erase another attempt.
    remove = "for i in " + " ".join(map(str, cases)) + "; do rm -f case_$i/resubmit_count case_$i/.pace_progress; done"
    array = f"--array={','.join(map(str, cases))}%{spec.get('at_once', 4)}"
    cleanup = "rm -f -- " + " ".join(shlex.quote(n) for n in temp) if temp else ":"
    cleanup = "trap " + shlex.quote(cleanup) + " EXIT"
    # If a resource edit or migration changes a shared script, every case must be idle.
    all_idle = resource_change or original != updated or (watcher and before != after)
    preflight = f"{engine.CLEAN_SUBMIT_ENV}\nsbatch --test-only {array} {shlex.quote(candidate)} || {{ echo PACE_RESTART_REJECTED >&2; exit 49; }}"
    # Leave all completion flags intact on a failed preflight. Only the
    # selected incomplete cases are reopened; preserve their checkpoints,
    # logs, stage reports and any surviving output files.
    reopen = ("for i in " + " ".join(map(str, recover_missing)) +
              "; do rm -f -- case_$i/case_finished.flag case_$i/sweep_finished.flag; done") if recover_missing else ":"
    command = "\n".join(["set -e", f"cd {shlex.quote(folder)}", cleanup, _control_lock(), _queue_lines(),
                         _restart_guard(cases, all_idle, recover_missing, kind), *guards, preflight, *edits, remove, reopen,
                         _submit_lines(script, watcher, cases, array)])
    try:
        _, err, status = cluster.run(command, timeout=180 + 2 * len(cases))
    except Exception as exc:
        raise PaceError("PACE didn't confirm the restart", "Check the queue before trying again; your files are kept.", code="unsure", detail=str(exc)[:400]) from exc
    if status != 0:
        raise _control_error(err)


def _case_folders(names):
    return sorted(int(n[5:]) for n in names if re.fullmatch(r"case_\d+", n))


def adopt(cluster, relative):
    """List a results folder made by the original app (or by hand) next to the new runs."""
    folder = cluster.path(relative)
    with cluster.sftp() as sftp:
        try:
            folder = sftp.normalize(folder)                      # the folder itself, not a shortcut to it
            names = sftp.listdir(folder)
        except IOError as exc:
            raise PaceError("That folder doesn't exist on PACE", "It may have been renamed or moved. Choose it again from the list.", code="missing") from exc
        cases = _case_folders(names)
        if not cases and "Results" in names:                     # the original app kept its cases one level down
            try:
                inner = sftp.listdir(f"{folder}/Results")
            except IOError:
                inner = []
            if _case_folders(inner):
                folder, names, cases = f"{folder}/Results", inner, _case_folders(inner)
        if not cases:
            raise PaceError("There are no case folders in there", "Choose a results folder that contains case_0, case_1 and so on.")
        home = cluster.path(RUNS)
        if not exists(sftp, home):
            sftp.mkdir(home)
        home = sftp.normalize(home)
        if posixpath.dirname(folder) == home and "run.json" in names:
            return posixpath.basename(folder)                    # it already lives there
        usable = False
        if "run.json" in names:
            try:
                usable = isinstance(json.loads(read_text(sftp, f"{folder}/run.json")), dict)
            except ValueError:
                sftp.rename(f"{folder}/run.json", f"{folder}/run.json.unreadable-{secrets.token_hex(3)}")
        if not usable:
            rbv = "rbv_run.sbatch" in names
            write_text(sftp, f"{folder}/run.json", json.dumps({
                "name": remote.shown_name(folder, sftp.normalize(cluster.path(""))), "kind": "rbv" if rbv else "existing", "cases": cases, "created": time.time(),
                "script": "rbv_run.sbatch" if rbv else None, "watcher": "rbv_recovery.sbatch" if rbv else None, "spec": {}}, indent=1))
        if posixpath.dirname(folder) == home:
            return posixpath.basename(folder)
        wanted = engine.clean_folder_name(remote.shown_name(folder, sftp.normalize(cluster.path(""))))
        for a in sftp.listdir_attr(home):                        # already added, perhaps under an older name?
            if stat.S_ISLNK(a.st_mode or 0):
                try:
                    if sftp.normalize(f"{home}/{a.filename}") == folder and exists(sftp, f"{home}/{a.filename}"):
                        return a.filename
                except IOError:
                    pass
                if a.filename == wanted and not exists(sftp, f"{home}/{wanted}"):
                    sftp.remove(f"{home}/{wanted}")              # a shortcut to a folder that's gone
        run_id = _free_name(sftp, home, wanted)
        sftp.symlink(folder, f"{home}/{run_id}")
    return run_id


# ---------------------------------------------------------------- status
def on_pace(cluster, args, failed, timeout=60, again=lambda data: False):
    """Run remote.py on PACE and return its answer. Tries the quick shell first; if anything looks
    wrong there, asks again in a full login shell and stops using the quick one."""
    command = "python3 -c " + " ".join(shlex.quote(a) for a in [(HERE / "remote.py").read_text(encoding="utf-8")] + args)
    data, err, quick = None, "", bool(cluster._search_path)
    for attempt in ([True] if quick else []) + [False]:
        out, err, status = cluster.run(command, timeout=timeout, quick=attempt)
        try:
            data = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            data = None
        if data is not None and not status and not (attempt and again(data)):
            return data
        if attempt:
            cluster._search_path = ""
    if data is None:
        raise PaceError(failed, "Try again in a minute.", detail=err[-400:])
    return data


def fetch(cluster, run_id=""):
    """Every run (or one), with a plain status for each case."""
    args = ["status", cluster.path(RUNS)] + ([run_id] if run_id else [])
    data = on_pace(cluster, args, "Couldn't read your runs from PACE", timeout=90, again=lambda d: d.get("queue_problem"))
    for run in data["runs"]:
        for case in run["cases"]:
            case.update(describe(case, run, data["now"], bool(data.get("queue_problem"))))
        run.update(summarize(run))
    data["runs"].sort(key=lambda r: r.get("created", 0), reverse=True)
    return data


def describe(case, run, now, queue_problem=False):
    """One case: state, a label to show, progress from 0 to 1, and minutes left if it can be estimated."""
    job = case.get("job") or {}
    slurm, live, stage = job.get("state", ""), job.get("live", False), case.get("stage", "")
    it, total = case.get("iteration"), case.get("iterations")
    progress = min(1.0, it / total) if it is not None and total else 0.0
    if case.get("points_total"):
        progress = min(1.0, case["points"] / case["points_total"])
    started = bool(stage or it is not None)
    if case.get("finished"):
        return {"state": "finished", "label": "Finished with invalid results" if case.get("invalid") else "Finished",
                "progress": 1.0, "minutes_left": 0}
    if queue_problem and not live:
        return {"state": "unknown", "label": "Queue status unavailable", "progress": progress, "minutes_left": None}
    # sacct and squeue are separate snapshots. A job can leave squeue after
    # sacct reported RUNNING, or appear in accounting before it appears in squeue.
    # Accounting's nonterminal states are not evidence that the solver failed.
    live = live or slurm in ("RUNNING", "COMPLETING", "PENDING", "CONFIGURING",
                            "REQUEUED", "RESIZING", "SUSPENDED", "SIGNALING", "STAGE_OUT")
    if live and slurm in ("RUNNING", "COMPLETING"):
        if stage == "parameters":
            return {"state": "meshing", "label": "Getting ready", "progress": 0.0, "minutes_left": None}
        if stage == "saving":
            return {"state": "saving", "label": "Saving", "progress": 1.0, "minutes_left": None}
        if stage == "scripts" and it is None:
            return {"state": "solving", "label": "Running team scripts", "progress": 0.0, "minutes_left": None}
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
    if case.get("submission_pending"):
        return {"state": "unknown", "label": "Submission not confirmed", "progress": progress, "minutes_left": None}
    if case.get("result_missing"):
        return {"state": "incomplete", "label": "Saved simulation missing", "progress": progress, "minutes_left": None}
    if case.get("stopped") or slurm.startswith("CANCELLED"):
        return {"state": "stopped", "label": "Stopped", "progress": progress, "minutes_left": None}
    if slurm in ("PREEMPTED", "TIMEOUT", "NODE_FAIL", "REQUEUED") and case.get("watched"):
        why = "Time limit reached" if slurm == "TIMEOUT" else "Interrupted"
        return {"state": "restarting", "label": f"{why}, restarting", "progress": progress, "minutes_left": None}
    if not slurm and now - run.get("created", 0) < 120 and run.get("kind") != "existing":
        return {"state": "queued", "label": "Submitted", "progress": 0.0, "minutes_left": None}
    if not slurm and run.get("kind") == "existing":
        return {"state": "stopped", "label": "Not running", "progress": progress, "minutes_left": None}
    if case.get("startup_failed"):
        return {"state": "failed", "label": "Recovery failed before solving" if case.get("checkpoint") else "Failed to start the solver",
                "progress": progress, "minutes_left": None}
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
                "invalid": int(bool(c.get("invalid"))), "counts": {"total": 1, "finished": done, "failed": failed}}
    invalid = sum(bool(c.get("invalid")) for c in cases)
    unknown, incomplete = count("unknown"), count("incomplete")
    state = ("solving" if active else "restarting" if again else "queued" if waiting else
             "unknown" if unknown else "incomplete" if incomplete else
             "failed" if failed else "stopped" if stopped else "finished")
    parts = [f"{done} of {total} done"]
    parts += [f"{n} {word}" for n, word in ((active, "running"), (again, "restarting"), (waiting, "waiting"),
                                            (failed, "failed"), (stopped, "stopped"), (unknown, "unconfirmed"), (incomplete, "missing results"), (invalid, "with invalid results")) if n]
    left = None
    times = [t for t in (_minutes((c.get("job") or {}).get("elapsed")) for c in cases if c["state"] == "finished") if t]
    if active and times:
        at_once = max(1, int((run.get("spec") or {}).get("at_once", 4)))
        each = sum(times) / len(times)
        left = round((waiting + again) * each / at_once + max([c["minutes_left"] or 0 for c in cases] + [0]))
    return {"state": state, "label": ", ".join(parts), "progress": sum(c["progress"] for c in cases) / max(1, total),
            "minutes_left": left, "invalid": invalid, "counts": {"total": total, "finished": done, "failed": failed}}


def human(size):
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if size >= scale:
            return f"{size / scale:,.1f} {unit}" if size / scale < 100 else f"{size / scale:,.0f} {unit}"
    return f"{size} bytes"
