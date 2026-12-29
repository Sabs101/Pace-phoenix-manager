"""Understanding a team's script package well enough to run it as written, without rewriting it.

Nothing here changes what a script does. It finds the macro that starts everything, reads the
compute settings, and reports anything a person should know before trusting the preset.
"""
import re
from pathlib import PurePosixPath

from . import engine

FILE_NAME = r"[A-Za-z0-9_.()+@=, -]+(?:/[A-Za-z0-9_.()+@=, -]+)*"     # any file a script may need, in or out of a subfolder
JOB_FILES = (".sh", ".bash", ".sbatch", ".slurm")
STANDARD = ("run.java", "mainScript.java", "mesh.java", "UpdateParamsaoasweep.java", "ExportReportsParams.java", "hardcopyPlots.java")


def no_comments(java):
    """Java source without comments, leaving anything inside quotes alone."""
    return re.sub(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', lambda m: m[0] if m[0].startswith('"') else " ", java, flags=re.S)


def macros(files):
    """{path: source without comments} for the files STAR-CCM+ can run."""
    found = {}
    for name, source in files.items():
        stem = PurePosixPath(name).stem
        code = no_comments(source) if name.lower().endswith(".java") else ""
        if re.search(r"\bclass\s+" + re.escape(stem) + r"\s+extends\s+[\w.]*\w", code) and re.search(r"\bvoid\s+execute\s*\(", code):
            found[name] = code
    return found


def solves(code):
    return bool(re.search(r"getSimulationIterator\s*\(\s*\)\s*\.\s*(?:run|step)\s*\(|\bstep\s*\(\s*\w+\s*\)", code))


def meshes(code):
    return bool(re.search(r"generate(?:Volume|Surface)?Mesh\s*\(|\bexecuteAll|MeshOperation", code))


def started_by(name, others):
    """Which other macros run this one, by file name or by creating it."""
    leaf, stem = PurePosixPath(name).name, PurePosixPath(name).stem
    return [o for o, code in others.items() if o != name and
            (re.search(r'["/\\]' + re.escape(leaf) + r'"', code) or re.search(r"\bnew\s+" + re.escape(stem) + r"\s*\(", code))]


def job_script(files):
    """The package's own Slurm script: the one with #SBATCH lines, preferring one that starts STAR-CCM+."""
    found = [n for n, t in files.items() if n.lower().endswith(JOB_FILES) and "#SBATCH" in t]
    return max(found, key=lambda n: ("starccm+" in files[n], n), default="")


def entry_macro(files):
    """The macro that starts everything, or "" if these are only loose macros."""
    found = macros(files)
    if not found:
        return ""
    by_leaf = {PurePosixPath(n).name: n for n in found}
    job = files.get(job_script(files), "")
    code = "\n".join(l for l in job.splitlines() if not l.lstrip().startswith("#"))
    for leaf in re.findall(r"(?:-batch\s+\S*?|MACRO\w*=\S*?)([A-Za-z_]\w*\.java)", code):
        if leaf in by_leaf:
            return by_leaf[leaf]
    starters = [n for n in found if not started_by(n, found) and any(n in started_by(o, found) for o in found)]
    if len(starters) == 1:
        return starters[0]
    named = [n for n in starters or found if re.fullmatch(r"main\w*\.java", PurePosixPath(n).name, re.I)]
    if len(named) == 1:
        return named[0]
    solving = [n for n, c in found.items() if solves(c) and not started_by(n, found)]
    return solving[0] if len(solving) == 1 else ""


def is_program(name):
    """Something PACE runs directly, rather than a macro STAR-CCM+ plays."""
    return name.lower().endswith(JOB_FILES + (".py",))


def choices(files):
    """Every file that could start the package, macros first."""
    return sorted(macros(files), key=str.casefold) + sorted((n for n in files if is_program(n)), key=lambda n: (n != job_script(files), n.casefold()))


def job_does_more(files):
    """Does the package's job script do real work besides starting STAR-CCM+ once?"""
    code = [l.strip() for l in files.get(job_script(files), "").replace("\\\n", " ").splitlines() if l.strip() and not l.lstrip().startswith("#")]
    stars = sum(bool(re.match(r"(?:(?:srun|mpirun|time|exec)\s+)?(?:\S*/)?starccm\+\s", l)) for l in code)
    return stars > 1 or (stars == 1 and any(re.match(r"(?:srun\s+)?(?:python3?|matlab|Rscript|octave|bash|\./)\S*\s*\S", l) for l in code))


def program_to_start(files):
    """For a package with no macros: its job script, or its only shell or Python script."""
    programs = [n for n in files if is_program(n)]
    return job_script(files) or (programs[0] if len(programs) == 1 else "")


def input_names(files, entry):
    """The .sim names a program opens, so the chosen .sim can be there under those names."""
    text = "\n".join(l for l in files[entry].splitlines() if not l.lstrip().startswith("#"))
    lines = re.findall(r"(?m)^.*(?:starccm\+|\w*SIM\w*\s*=).*$", text, re.I)
    names = re.findall(r"(?<![\w$}*@])([A-Za-z0-9_-][\w.-]*\.sim)\b", "\n".join(lines))
    return [n for n in dict.fromkeys(names) if not re.search(r"solved|final|result|output|_out\b|@", n, re.I)]


def can_resume(files, entry=""):
    """Do the scripts know how to carry on from an autosave? The app tells macros with resume.flag."""
    if entry and is_program(entry):
        return bool(re.search(r"resume|restart|checkpoint|\*@", "\n".join(l for l in files[entry].splitlines() if not l.lstrip().startswith("#")), re.I))
    return any("resume.flag" in code for code in macros(files).values())


def job_settings(text, runs_itself=False):
    """(settings, notes) from a Slurm script. Reads what it can; every line it can't use becomes a note."""
    fields, notes, spec = {}, [], {}
    for line in text.splitlines():
        m = re.match(r"\s*#SBATCH\s+(-{1,2}[\w-]+)(?:[=\s]\s*([^\s#]+))?", line)
        if m:
            fields[{"-A": "account", "-N": "nodes", "-t": "time", "-q": "qos", "-J": "job-name", "-o": "output", "-n": "ntasks", "-a": "array"}
                   .get(m[1], m[1].lstrip("-"))] = m[2] or ""

    def take(key, name, convert, words):
        if key in fields:
            try:
                spec[name] = convert(fields[key])
            except (TypeError, ValueError, IndexError):
                notes.append(f"Couldn't read --{key}={fields[key]} ({words}). The app's usual value is used, so check it.")

    def hours(v):
        d, _, rest = v.rpartition("-")                           # D-HH:MM:SS, HH:MM:SS, MM:SS or just minutes
        parts = [int(x) for x in rest.split(":")]
        h, m, s = (parts + [0, 0])[:3] if d or len(parts) == 3 else (0, *(parts + [0])[:2])
        return max(1, -(-(int(d or 0) * 86400 + h * 3600 + m * 60 + s) // 3600))

    def megabytes(v):
        number, unit = re.fullmatch(r"(\d+)([MmGg]?)", v).groups()
        return int(number) * (1024 if unit.lower() == "g" else 1)
    take("nodes", "nodes", int, "computers")
    take("ntasks-per-node", "cores", int, "cores")
    take("mem-per-cpu", "memory", megabytes, "memory per core")
    take("time", "hours", hours, "time limit")
    take("account", "account", str, "account")
    take("array", "at_once", lambda v: int(v.split("%")[1]) if "%" in v else 4, "cases at once")
    if "qos" in fields:
        if fields["qos"] in ("embers", "inferno"):
            spec["queue"] = fields["qos"]
        else:
            notes.append(f"The queue {fields['qos']} isn't one the app knows, so embers is used.")
    if "ntasks-per-node" not in fields and fields.get("ntasks", "").isdigit():
        spec["cores"] = max(1, int(fields["ntasks"]) // spec.get("nodes", 1))
    known = {"job-name", "account", "nodes", "ntasks", "ntasks-per-node", "mem-per-cpu", "time", "qos", "array", "output", "error",
             "mail-type", "mail-user", "requeue", "signal", "open-mode"}
    notes += [f"Slurm setting not carried over: --{k}{'=' + v if v else ''}" for k, v in fields.items() if k not in known]
    code = [l.strip() for l in text.replace("\\\n", " ").splitlines() if l.strip() and not l.lstrip().startswith("#")]
    versions = [m[1] for l in code for m in [re.search(r"module\s+load\s+.*?(starccmplus/[\w.-]+)", l)] if m]
    if versions:
        spec["module"] = versions[-1]
    for line in [] if runs_itself else code:
        extra = re.search(r"module\s+load\s+(?!starccmplus)(\S+)", line)
        if extra:
            notes.append(f"Not carried over from the job script: module load {extra[1]}")
        if re.match(r"(?:\S*/)?starccm\+\s", line):
            flags = [f for f in re.findall(r"\s(-[A-Za-z]\w*)", line) if f not in ("-licpath", "-machinefile", "-np", "-batch", "-batchsystem")]
            if flags:
                notes.append("STAR-CCM+ options not carried over from the job script: " + " ".join(dict.fromkeys(flags)))
        if re.match(r"(?:python3?|matlab|Rscript|sbatch)\b", line):
            notes.append(f"Not run, because the app replaces the job script: {line[:100]}")
    return spec, list(dict.fromkeys(notes))


def settings_found(files):
    """The constants people edit at the top of a macro, so a reader can see what will really run."""
    out = []
    for name, code in macros(files).items():
        for key, value in re.findall(r"static\s+final\s+[\w\[\]<>]+\s+(\w+)\s*(?:\[\s*\])?\s*=\s*([^;]{1,200});", code):
            if not re.search(r"FLAG|flag\"", key + value):
                out.append({"file": PurePosixPath(name).name, "name": key, "value": " ".join(value.split())})
        for n in re.findall(r"getSimulationIterator\s*\(\s*\)\s*\.\s*step\s*\(\s*(\d+)\s*\)", code):
            out.append({"file": PurePosixPath(name).name, "name": "Iterations", "value": n})
    return out[:40]


def changed(files):
    """Standard team scripts that differ from the app's own copies, ignoring comments and spacing."""
    plain = lambda t: re.sub(r"\s+", "", no_comments(t))
    leaves = {PurePosixPath(n).name: t for n, t in files.items()}
    return [n for n in STANDARD if n in leaves and plain(leaves[n]) != plain(engine.job_file(n))]


def warnings(files, entry):
    """Things in the scripts that may not behave on PACE."""
    out = []
    for name, code in macros(files).items():
        leaf = PurePosixPath(name).name
        for path in list(dict.fromkeys(re.findall(r'"((?:[A-Za-z]:\\\\|/(?:home|storage|Users|scratch)/)[^"]*)"', code)))[:3]:
            out.append(f"{leaf} uses a fixed path that may not exist on PACE: {path}")
        for other in dict.fromkeys(re.findall(r'"(?:[^"]*/)?([A-Za-z_]\w*\.java)"', code)):
            if other not in {PurePosixPath(n).name for n in files}:
                out.append(f"{leaf} mentions {other}, which isn't in the package.")
    if entry and is_program(entry) and "starccm+" not in "\n".join(files.values()):
        out.append("None of these files start STAR-CCM+, so there may be nothing for the app to show.")
    if entry and not can_resume(files, entry):
        out.append("These scripts can't carry on after an interruption, so an interrupted case starts from the beginning. "
                   "On embers, keep each case under an hour if you can.")
    return out
