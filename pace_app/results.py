"""Reading what a case left behind: why it failed, whether to trust it, and which pictures it made."""
import re
import stat
from decimal import Decimal

import numpy as np

from . import engine

# ---------------------------------------------------------------- why a case failed
# To teach the app a new failure, add an entry to KNOWN: text that appears in the log, a short title,
# why it happened, and the next step. The first match wins, so put specific problems above general ones.
KNOWN = [
    (r"lastModified|Cannot create .*\.star-|non-existent directory",
     "STAR-CCM+ had nowhere to write its settings",
     "Your PACE home folder is missing, so STAR-CCM+ closed within seconds.",
     "Runs started from this app work around that. Start the run again from here. If it keeps happening, ask "
     "pace-support@oit.gatech.edu to restore your home folder."),
    (r"[Ll]icense.*(?:not available|denied|failed|expired|unable|could not)|[Nn]o (?:more )?licen[sc]es?",
     "No STAR-CCM+ license was free",
     "Georgia Tech's license server had none left, or couldn't be reached.",
     "Nothing is wrong with your file. Wait a while, then start the run again."),
    (r"[Dd]isk quota exceeded|No space left on device|disk quota full",
     "Your PACE storage is full",
     "The case couldn't save its result.",
     "Save finished runs to your laptop, delete old files under PACE files, then start the run again."),
    (r"oom-kill|[Oo]ut [Oo]f [Mm]emory|OUT_OF_MEMORY|std::bad_alloc|Cannot allocate memory",
     "The case ran out of memory",
     "The mesh needs more memory than the run asked for.",
     "Start it again with fewer cores and more memory for each. If it still runs out, use a coarser mesh."),
    (r"no regions to solve on|sim has no regions",
     "There's nothing to solve in this file",
     "The .sim has no mesh regions, so it may be the wrong file or only partly uploaded.",
     "Open the file in STAR-CCM+ to check it, then upload it again."),
    (r"does not exist in manager",
     "Something the run needs isn't in the .sim",
     "STAR-CCM+ looked up a named item, such as a mesh operation or parameter, and didn't find it.",
     "Compare the name in the log line below with the names in your simulation tree. Capital letters matter."),
    (r"(?:\[pace\] )?CSV column '[^']+' matches no global parameter",
     "A column in your case table isn't in the .sim",
     "The case stopped before solving, because it would have used the value saved in the file instead of yours.",
     "Rename the column to match the global parameter exactly. Capital letters matter."),
    (r"Anisotropic triangles are not supported",
     "The surface mesh settings don't work together",
     "Anisotropic sizing can't be used with a triangular surface mesh.",
     "Change the surface remesher settings in STAR-CCM+, then upload the file again."),
    (r"failed to create a successful PIM",
     "The mesh couldn't be split across the cores",
     "STAR-CCM+ couldn't divide the mesh at this core count, often because of the prism layers.",
     "Run it again with fewer cores, or simplify the prism layers in STAR-CCM+."),
    (r"[Ff]loating point exception|\bNaN\b.*[Rr]esidual|[Dd]iverged",
     "The solution became unstable",
     "The solver's numbers grew out of control, which usually means it started too aggressively.",
     "Run it again with CFL number set to Ramp up slowly. If it still fails, check the mesh near small gaps "
     "and sharp edges."),
    (r"the solver did not advance",
     "The solver stopped before doing any work",
     "A stopping rule saved inside the .sim was already met.",
     "Open the file in STAR-CCM+, clear its solution or turn off extra stopping criteria, then upload it again."),
    (r"starccm\+ not found after",
     "That STAR-CCM+ version isn't on PACE",
     "The version chosen for this run couldn't be loaded.",
     "Run it again with starccmplus/20.02, or ask PACE which versions are installed."),
    (r"ClassNotFoundException",
     "One of the run's scripts was damaged",
     "A macro was empty or only partly uploaded.",
     "Use these settings for a new run, or restore the missing macro before restarting."),
    (r"Cannot open file|sim file is missing or empty",
     "The .sim file couldn't be opened",
     "It may have been moved, deleted or only partly uploaded.",
     "Upload the file again, then start the run again."),
    (r"lost communication|Connection reset|NODE_FAIL",
     "A PACE computer dropped out",
     "The machine running the case failed. It wasn't caused by your setup.",
     "Start it again if the case is idle. The app will try an available checkpoint; otherwise it may start from the beginning."),
    (r"(?i:host file[^\n]*(?:cannot be found|not found)|machinefile generation failed|cannot create shared machinefile|invalid SLURM_NTASKS|machinefile is empty)",
     "STAR-CCM+ could not use the Slurm machine file",
     "The parallel solver could not read its host list or the allocation did not return the expected ranks. Older Pace scripts placed the file in node-local /tmp.",
     "Start again from the last checkpoint. The launcher creates the host list on shared scratch. If it still fails, send the log to PACE support."),
    (r"(?i:Connection to [^\n]+ closed by remote host|Server process exited with code\s*:\s*255)",
     "The parallel solver connection was interrupted",
     "STAR-CCM+ lost a remote connection or its server exited. The log alone does not establish why.",
     "Check the Slurm job state first. If the case is idle, start again from its available checkpoint."),
    # "Cannot evaluate expression" and adaptive "AMG solve rejected" warnings
    # can occur during healthy runs; neither proves a fatal solver failure.
]

# Running the same thing again can't help with any of these.
IN_THE_FILE = {"One of the run's scripts was damaged", "There's nothing to solve in this file", "Something the run needs isn't in the .sim",
               "The surface mesh settings don't work together", "The solver stopped before doing any work", "The .sim file couldn't be opened"}
IN_THE_SETTINGS = {"A column in your case table isn't in the .sim", "The solution became unstable", "The mesh couldn't be split across the cores",
                   "That STAR-CCM+ version isn't on PACE"}


def _fix(title):
    """What the main button should offer: a new file, different settings, other memory, or the same again."""
    return ("file" if title in IN_THE_FILE else "settings" if title in IN_THE_SETTINGS
            else "memory" if title == "The case ran out of memory" else "again")

_STATES = {
    "TIMEOUT": ("The run hit its time limit", "It needed longer than the time you gave it.",
                "Start it again with a longer time limit. Recovery requires an available checkpoint."),
    "PREEMPTED": ("PACE preempted this run", "The scheduler interrupted the allocation before the simulation finished.",
                  "Start it again later. Recovery requires an available checkpoint."),
    "OUT_OF_MEMORY": KNOWN[3][1:],
    "NODE_FAIL": ("A PACE computer dropped out", "The machine running the case failed. It wasn't caused by your setup.",
                  "Start it again if the case is idle. The app will try an available checkpoint; otherwise it may start from the beginning."),
}


MEMORY_CONFLICT = (
    r"(?i:SLURM_MEM_PER_CPU[^\n]*SLURM_MEM_PER_(?:GPU|NODE)[^\n]*mutually exclusive|"
    r"(?:--mem-per-cpu|SLURM_MEM_PER_NODE)[^\n]*mutually exclusive)",
    "Conflicting Slurm memory settings",
    "The solver could not start because Slurm received incompatible memory settings, "
    "usually inherited from an automatic recovery job. This is not numerical instability.",
    "Start again. Pace clears the inherited settings and preserves the simulation's "
    "original resource request and available checkpoint."
)


def explain(log, job_state="", *, slurm_log=""):
    """Diagnose only the current attempt. Confirmed scheduler states take precedence."""
    job_state = job_state.split()[0].rstrip("+") if job_state else ""
    if job_state in _STATES:
        title, why, todo = _STATES[job_state]
        return {"title": title, "why": why, "next": todo, "line": "", "known": True, "fix": _fix(title)}
    # A startup failure is stronger evidence than even a real error in solver
    # output. Treat the memory conflict as more specific than its machinefile
    # error consequence.
    machinefile = next(entry for entry in KNOWN if "machinefile generation failed" in entry[0])
    candidates = ((MEMORY_CONFLICT, slurm_log + "\n" + log), (machinefile, slurm_log))
    candidates += tuple((entry, log + "\n" + slurm_log) for entry in KNOWN)
    for (pattern, title, why, todo), source in candidates:
        m = re.search(pattern, source)
        if m:
            start = source.rfind("\n", 0, m.start()) + 1
            end = source.find("\n", m.end())
            return {"title": title, "why": why, "next": todo, "known": True, "fix": _fix(title),
                    "line": source[start:end if end != -1 else None].strip().split("[pace] ")[-1][:400]}
    errors = [l.strip() for l in (log + "\n" + slurm_log).splitlines() if re.search(r"\berror\b|exception", l, re.I)
              and not re.search(r"Design Simcenter STAR-CCM\+ simulation completed", l, re.I)]
    return {"title": "The case stopped with an error the app doesn't recognize",
            "why": "The last error in the current attempt is shown below." if errors else "No specific fatal error was found in the current attempt.",
            "next": "Read the latest Slurm and solver logs, or send them to a teammate who knows STAR-CCM+.",
            "line": errors[-1][:400] if errors else "", "known": False, "fix": "again"}


SOLVER_NAME = re.compile(r"starccm_(\d+)(?:_r(\d+)(?:_try(\d+))?)?\.log")
SLURM_NAME = re.compile(r"slurm-(\d+)(?:_(\d+))?\.out")
ATTEMPT = re.compile(r"(?m)^PACE_ATTEMPT job=(\d+) restart=(\d+)\s*$")
PROLOG = re.compile(r"(?m)^Begin Slurm Prolog:.*$")


def current_attempt(entries, job_id, read):
    """Return (Slurm filename, current Slurm text, solver filename).

    Array task IDs in sacct and the real SLURM_JOB_ID in a solver filename
    need not agree. Use the launch receipt/prolog to bridge them. Never
    attach a previous job's solver log just because it is the latest .log.
    """
    solver = {a.filename: SOLVER_NAME.fullmatch(a.filename) for a in entries if SOLVER_NAME.fullmatch(a.filename)}
    stdout = {a.filename: SLURM_NAME.fullmatch(a.filename) for a in entries if SLURM_NAME.fullmatch(a.filename)}
    slurm_name = ""
    if job_id:
        expected = f"slurm-{job_id}.out"
        if expected in stdout:
            slurm_name = expected
    elif stdout:
        slurm_name = max(stdout, key=lambda n: (int(stdout[n][1]), int(stdout[n][2] or 0)))
    raw = read(slurm_name) if slurm_name else ""
    markers = list(ATTEMPT.finditer(raw))
    prologs = list(PROLOG.finditer(raw))
    actual, restart = "", None
    if markers and (not prologs or markers[-1].start() > prologs[-1].start()):
        marker = markers[-1]
        # Keep the last prolog when present, but not an older allocation.
        prior = [m.start() for m in prologs if m.start() < marker.start()]
        current = raw[prior[-1] if prior else marker.start():]
        # A later attempt marker without a new prolog still marks a new launch.
        if len(markers) > 1 and markers[-2].start() >= (prior[-1] if prior else marker.start()):
            current = raw[marker.start():]
        actual, restart = marker[1], int(marker[2])
    else:
        current = raw[prologs[-1].start():] if prologs else raw
        real = re.search(r"(?m)^Job ID:\s*(\d+)\s*$", current)
        actual = real[1] if real else ""
    # An unambiguous reference printed by the wrapper after STAR exits is
    # the best legacy link (the machine's real job ID may differ).
    if not actual:
        actual = (job_id.split("_")[0] if job_id else stdout[slurm_name][1] if slurm_name else "")
    candidates = [n for n, m in solver.items()
                  if (not actual or m[1] == actual) and (restart is None or int(m[2] or 0) == restart)]
    referenced = [m.group(0) for m in re.finditer(r"starccm_\d+(?:_r\d+(?:_try\d+)?)?\.log", current)
                  if m.group(0) in solver and (restart is None or m.group(0) in candidates)]
    if referenced:
        # Names explicitly referenced by a current attempt, not by history.
        candidates = referenced
    elif re.search(MEMORY_CONFLICT[0], current) or re.search(r"machinefile generation failed", current, re.I):
        # STAR did not launch. In legacy requeue scripts an earlier solver
        # can have exactly the same job ID as this failed startup.
        candidates = []
    elif restart is None and len(prologs) > 1:
        # Legacy appended stdout: if no explicit reference, don't guess
        # whether the final requeue ever made it as far as the solver.
        candidates = []
    elif job_id and not slurm_name:
        # Job ID can be the array master rather than the real task ID.
        # Exact matches only; no fallback to another job's log.
        candidates = [n for n in candidates if solver[n][1] == actual]
    name = max(candidates, key=lambda n: (int(solver[n][1]), int(solver[n][2] or 0), int(solver[n][3] or 0))) if candidates else ""
    return slurm_name, current, name


# ---------------------------------------------------------------- is the solution trustworthy?
# A run with a fixed number of iterations ends whether or not the forces have settled, and STAR doesn't
# say so. This compares the two halves of the last part of the run, never the residuals alone.
DRIFT = 0.01          # the average moved by more than 1% between the two halves
SWING = 0.05          # or the value is still swinging by more than 5%
FEWEST = 50           # iterations needed before saying anything
NOT_A_RESULT = re.compile(r"time|elapsed|cfl|courant|iteration|memory|cpu|time.?step|under.?relax|\by\+", re.I)


def judge(df, stages=None, finished=True):
    """{"state": "settled" | "moving" | "invalid", "window": iterations, "monitors": [...]} or None if it can't tell."""
    if df is None or df.empty:
        return None
    last = df.iloc[-3:]                                          # the log parser stores a printed NaN as infinity
    broken = [str(c) for c in df.columns if np.isinf(last[c].to_numpy(float)).any()]
    if broken:
        return {"state": "invalid", "window": 0, "monitors": [{"name": c} for c in broken]}
    if not finished:
        return None
    end = int(df.index[-1])
    length = end - int(df.index[0]) + 1
    window = max(FEWEST, min(500, length // 5))
    if stages:                                                   # never compare across a change of angle
        window = min(window, int(stages[-1][1]) // 2)
    part = df.loc[df.index > end - window]
    if len(part) < FEWEST:
        return None
    moving = []
    for name in df.columns:
        if engine.is_solver_residual(name) or NOT_A_RESULT.search(str(name)):
            continue
        v = part[name].to_numpy(float)
        v = v[np.isfinite(v)]
        if len(v) < FEWEST:
            continue
        # A moment that should be zero has no meaningful percentage, so measure it against its own history.
        past = df[name].to_numpy(float)
        low, high = np.percentile(past[np.isfinite(past)], [5, 95])
        scale = max(abs(v.mean()), 0.05 * (high - low), 1e-6)
        half = len(v) // 2
        drift, swing = abs(v[half:].mean() - v[:half].mean()) / scale, (v.max() - v.min()) / scale
        if drift > DRIFT or swing > SWING:
            moving.append({"name": str(name), "drift": float(drift), "swing": float(swing)})
    return {"state": "moving" if moving else "settled", "window": len(part), "monitors": moving}


def words(health):
    """One cell for the results table."""
    if not health:
        return "not checked"
    names = "; ".join(m["name"] for m in health["monitors"])
    return {"settled": "settled", "moving": f"still changing: {names}", "invalid": f"not a number: {names}"}[health["state"]]


# ---------------------------------------------------------------- pictures STAR-CCM+ exported
_NUMBER = r"[+-]?\d+(?:\.\d+)?"
_NESTED = re.compile(rf"(outer|alpha)_({_NUMBER})_beta_({_NUMBER})_(.+)", re.I)
_SWEEP = re.compile(rf"(beta|alpha|outer)_({_NUMBER})_(.+)", re.I)
PNG_LIMIT = 64 * 1024 * 1024


def number_text(value):
    # Strip insignificant zeros, not significant digits. No float conversion.
    n = Decimal(value)
    return "0" if not n else format(n, "f").rstrip("0").rstrip(".") if "." in value else format(n, "f")


def describe(name):
    stem = name[:-4]
    nested = _NESTED.fullmatch(stem)
    single = _SWEEP.fullmatch(stem)
    if nested:
        key, a, b, stem = nested.groups()
        condition = [(key.lower(), number_text(a)), ("beta", number_text(b))]
    elif single:
        key, a, stem = single.groups()
        condition = [(key.lower(), number_text(a))]
    else:
        condition = []
    short = re.sub(r"(?:[_ ]+Monitor[_ ]+Plot|[_ ]+Monitor)$", "", stem, flags=re.I) or stem
    if "residual" in short.lower():
        group = "residuals"
    elif re.search(r"coefficient|force|moment|lift|drag|(?:^|[_ ])c[dlmxyznb](?:$|[_ ])", short, re.I):
        group = "forces"
    else:
        group = "other"
    return {"name": name, "short": short + ".png", "label": short.replace("_", " "),
            "condition": [{"parameter": key, "value": value} for key, value in condition], "group": group}


def valid_name(name):
    return bool(name and name.lower().endswith(".png") and name != ".png"
                and not re.search(r"[/\\\x00-\x1f]", name))


def native_plots(entries):
    records = []
    for a in entries:
        if valid_name(a.filename) and stat.S_ISREG(a.st_mode) and 0 < a.st_size <= PNG_LIMIT:
            records.append({**describe(a.filename), "size": a.st_size, "modified": a.st_mtime})
    return sorted(records, key=lambda p: (-p["modified"], p["name"].casefold(), p["name"]))
