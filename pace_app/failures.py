"""Turns a failed case's log into what went wrong and what to do about it.

To teach the app a new failure, add an entry to KNOWN: text that appears in the
log, a short title, why it happened, and the next step. The first match wins, so
put specific problems above general ones.
"""
import re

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
    (r"[Ff]loating point exception|\bNaN\b.*[Rr]esidual|[Dd]iverged|AMG solve rejected",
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
     "Use the updated Pace app and Start again from the last checkpoint. The new launcher creates the host list on shared scratch. If it still fails, send the log to PACE support."),
    # "Cannot evaluate expression" is left out on purpose: healthy runs print it too.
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
    "PREEMPTED": ("The free queue interrupted this run too many times", "PACE gave its computers to paid work.",
                  "Start it again later. Recovery requires an available checkpoint."),
    "OUT_OF_MEMORY": KNOWN[3][1:],
    "NODE_FAIL": ("A PACE computer dropped out", "The machine running the case failed. It wasn't caused by your setup.",
                  "Start it again if the case is idle. The app will try an available checkpoint; otherwise it may start from the beginning."),
}


def explain(log, job_state=""):
    """{title, why, next, line} for a failed case. `line` is the evidence from the log, or ""."""
    if job_state == "OUT_OF_MEMORY":
        title, why, todo = _STATES[job_state]
        return {"title": title, "why": why, "next": todo, "line": "", "known": True, "fix": "memory"}
    for pattern, title, why, todo in KNOWN:
        m = re.search(pattern, log)
        if m:
            start = log.rfind("\n", 0, m.start()) + 1
            end = log.find("\n", m.end())
            return {"title": title, "why": why, "next": todo, "known": True, "fix": _fix(title),
                    "line": log[start:end if end != -1 else None].strip().split("[pace] ")[-1][:400]}
    if job_state in _STATES:
        title, why, todo = _STATES[job_state]
        return {"title": title, "why": why, "next": todo, "line": "", "known": True, "fix": "again"}
    errors = [l.strip() for l in log.splitlines() if re.search(r"\berror\b|exception", l, re.I) and not re.search(r"Design Simcenter STAR-CCM\+ simulation completed", l, re.I)]
    return {"title": "The case stopped with an error the app doesn't recognize",
            "why": "The last error in the log is shown below." if errors else "The log doesn't name an error.",
            "next": "Read the latest lines, or send the log to a teammate who knows STAR-CCM+.",
            "line": errors[-1][:400] if errors else "", "known": False, "fix": "again"}
