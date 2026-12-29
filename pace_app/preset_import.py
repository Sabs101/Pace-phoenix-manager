"""Translate supported team script bundles into Pace settings; never execute imported code."""
import csv
import hashlib
import io
import json
import re
import stat
import zipfile
from collections import defaultdict
from pathlib import PurePosixPath

from . import runs, scripts
from .cluster import PaceError

MAX_ARCHIVE = 256 * 1024 * 1024
MAX_TEXT = 1024 * 1024
MAX_TOTAL = 2 * MAX_TEXT
MAX_ENTRIES = 10000
CORE = {"run.java", "mainScript.java", "mesh.java", "UpdateParamsaoasweep.java",
        "ExportReportsParams.java", "hardcopyPlots.java"}
REQUIRED = CORE | {"userParamsSweep.csv", "slurmSubmitJob_aoasweep.sh"}
# The hashes describe the known macro bodies and launch procedure, not their
# editable settings. A new physics/macro workflow must not be guessed from
# a filename or silently replaced with something that changes its meaning.
STAGE_FIELDS = ("ALPHA_PARAM", "STAGE_ALPHA", "STAGE_ITERS", "STAGE_QCR")


def invalid(title, help=""):
    return PaceError(title, help, code="import")


def normalized(text, name):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if name.endswith(".java"):
        # Ignore only entire comment lines; preserve code and inline strings.
        text = re.sub(r"(?m)^\s*//[^\n]*", "", text)
        if name == "run.java":
            for key in STAGE_FIELDS:
                text = re.sub(r'(?m)(\b' + key + r'\s*=\s*)(?:"[^"\n]*"|\{[^}]*\})', r'\1<VALUE>', text)
    else:
        text = re.sub(r"(?m)^\s*#[^\n]*", "", text)
        text = re.sub(r"(?m)^\s*module load starccmplus/[^\s]+\s*$", "module load <VERSION>", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def digest(text, name):
    return hashlib.sha256(normalized(text, name).encode()).hexdigest()


# Known team macro formats (native sweep and staged SST Linear/QCR sweep).
PROFILES = {'native': {'ExportReportsParams.java': 'd5ea51cba8b5ecafa5c8ad70c65977d177b4c8b9955b878ac21e1825fe639621',
            'UpdateParamsaoasweep.java': '797fbb56faede9eba423f56b597c64fcac8d494ed6d2813e93268bf1e00081d8',
            'hardcopyPlots.java': '35554193a9887cc021f9b9f944e1af95cb18724f4bd7b5e796693e9f19321d1f',
            'mainScript.java': 'd50ca3d9c5a5aee922960c5c7cfca4bc98e6f582403ccb807c2d4950b1f5f502',
            'mesh.java': '46cd77e0eef1390617d917d1d36212e0189e7d1bc3251f36bacbf6276c784143',
            'run.java': '3365e971cf7bb6a1731bd28c3d79be2e7d4ca24c88d26be1932787c3b174554c',
            'slurmSubmitJob_aoasweep.sh': '18005ebd707ab443f61ee07ca637957ac141bc8ed8e188c543780c159de40218'},
 'staged': {'ExportReportsParams.java': '75cf73910b86c1a8244e851f1ed8675e0457e6d84ec8b9941d112685acd397db',
            'UpdateParamsaoasweep.java': 'e60ea30a6d94f1560416551fee13d4ec445ea02ab60e51950ed13ee5dbbdd7b9',
            'hardcopyPlots.java': '35554193a9887cc021f9b9f944e1af95cb18724f4bd7b5e796693e9f19321d1f',
            'mainScript.java': 'b640f546ccd36e89b77809c6e7bf30c6b2f9152b4d3371dce84f67bcf7322ca0',
            'mesh.java': '46cd77e0eef1390617d917d1d36212e0189e7d1bc3251f36bacbf6276c784143',
            'run.java': 'ebffcdf486be184d58e3cf81725ec968e65dcbed19d1a74ca9c504b1eebf2b86',
            'slurmSubmitJob_aoasweep.sh': '8d902313fd6bc1a62a11d096ffe16c1c5ddd347f2e5e96a47cba37df47abfd33'}}


def validate_spec(spec):
    # A preset contains neither a personal simulation location nor email.
    clean = runs.read_spec({**spec, "name": "Preset", "sim": "preset.sim", "email": "preset@example.edu"})
    return {k: clean[k] for k in spec if k in clean and k not in ("name", "sim", "email", "planned")}


def _path(value):
    if not isinstance(value, str) or not value or len(value) > 1024 or "\\" in value or "\x00" in value:
        raise invalid("The package contains an invalid file path")
    parts = value.split("/")
    if value.startswith("/") or any(p in ("", ".", "..") or ":" in p for p in parts):
        raise invalid("The package contains an unsafe file path")
    return PurePosixPath(value)


def _wanted(path):
    """Everything a script might read. Simulations are chosen per run, and hidden system files are noise."""
    return path.suffix.lower() != ".sim" and not any(p.startswith((".", "__MACOSX")) for p in path.parts) and path.name.lower() not in ("thumbs.db", "desktop.ini")


def _insert(files, path, value):
    if path in files:
        raise invalid("The package contains duplicate script paths", str(path))
    if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_TEXT:
        raise invalid("A script or CSV is too large to inspect", str(path))
    files[path] = value


def as_text(data):
    """The text in a file, or None if it holds something else."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")                  # Windows editors still write this


def inspect_zip(stream):
    files, skipped, total = {}, {}, 0
    try:
        with zipfile.ZipFile(stream) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ENTRIES:
                raise invalid("There are too many files in this ZIP", "Choose the script folder instead.")
            for item in infos:
                if item.is_dir():
                    continue
                path = _path(item.filename)
                if not _wanted(path):
                    continue
                if stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                    raise invalid("Linked or encrypted scripts cannot be imported")
                if item.file_size > MAX_TEXT or total + item.file_size > MAX_TOTAL:
                    skipped[path] = "too large"
                    continue
                with archive.open(item) as source:
                    data = source.read(MAX_TEXT + 1)
                total += len(data)
                text = as_text(data)
                if text is None:
                    skipped[path] = "not a text file"
                else:
                    _insert(files, path, text)
    except (zipfile.BadZipFile, UnicodeError, RuntimeError, NotImplementedError, OSError) as exc:
        raise invalid("Couldn't read this script ZIP", "Select an ordinary ZIP containing UTF-8 text scripts and support files.") from exc
    return inspect_files(files, skipped)


def inspect_folder(body):
    entries = body.get("files")
    if not isinstance(entries, list) or not entries or len(entries) > MAX_ENTRIES:
        raise invalid("Choose the scripts to import")
    files, skipped, total = {}, {}, 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise invalid("Invalid script file")
        path, value = _path(entry.get("path")), entry.get("text")
        if not _wanted(path):
            continue
        size = len(value.encode("utf-8")) if isinstance(value, str) else 0
        if entry.get("skipped") or "\x00" in (value or "") or size > MAX_TEXT or total + size > MAX_TOTAL:
            skipped[path] = str(entry.get("skipped") or ("not a text file" if "\x00" in (value or "") else "too large"))
            continue
        _insert(files, path, value)
        total += size
    return inspect_files(files, skipped)


def _read_csv(text):
    try:
        rows = [r for r in csv.reader(io.StringIO(text), strict=True) if any(c.strip() for c in r)]
    except csv.Error as exc:
        raise invalid("Couldn't read userParamsSweep.csv") from exc
    if len(rows) < 2:
        raise invalid("The CSV needs a header and at least one case")
    # The team's initializer indexes by CSV ID; don't accidentally change the case mapping.
    ids = [i for i, col in enumerate(rows[0]) if col.strip().upper() == "ID"]
    if ids:
        if len(ids) != 1 or any(len(r) != len(rows[0]) or r[ids[0]].strip() != str(i) for i, r in enumerate(rows[1:])):
            raise invalid("The CSV case IDs must be consecutive, starting at zero")
    spec = {"columns": rows[0], "rows": rows[1:]}
    runs._read_table(spec)
    return spec


def _sbatch(text, cases):
    fields = {}
    for line in text.splitlines():
        m = re.fullmatch(r"\s*#SBATCH\s+--([\w-]+)(?:=|\s+)([^\s#]+)\s*(?:#.*)?", line)
        if m:
            key, val = m.groups()
            if key in fields:
                raise invalid("A Slurm setting appears twice", key)
            fields[key] = val
        elif re.match(r"\s*#SBATCH\b", line) and not re.fullmatch(r"\s*#SBATCH\s+--requeue\s*", line):
            raise invalid("Unrecognized Slurm directive", line[:160])
    known = {"job-name","account","nodes","ntasks-per-node","mem-per-cpu","time","qos","array","output","mail-type","mail-user"}
    if set(fields) - known:
        raise invalid("Unsupported Slurm settings", ", ".join(sorted(set(fields)-known)))
    try:
        nodes, cores = int(fields["nodes"]), int(fields["ntasks-per-node"])
        mem = re.fullmatch(r"(\d+)[Mm]", fields["mem-per-cpu"])
        wall = re.fullmatch(r"(?:(\d+)-)?(\d+):00:00", fields["time"])
        array = re.fullmatch(r"0-(\d+)(?:%(\d+))?", fields["array"])
        if fields["array"] == "0":
            last, concurrent = 0, 1
        else:
            last, concurrent = int(array[1]), int(array[2] or min(cases, 100))
        if last + 1 != cases:
            raise invalid("The Slurm array and CSV case count disagree", "Check that these files belong to the same run.")
        modules = re.findall(r"(?m)^\s*module load (starccmplus/[\w.-]+)\s*$", text)
        if len(modules) != 1:
            raise invalid("Couldn't identify one STAR-CCM+ module")
        spec = {"nodes": nodes, "cores": cores, "memory": int(mem[1]),
                "hours": int(wall[1] or 0)*24+int(wall[2]), "queue": fields["qos"],
                "account": fields["account"], "at_once": concurrent, "module": modules[0]}
    except (KeyError, TypeError, ValueError) as exc:
        raise invalid("Couldn't read the compute settings", "Use explicit node, core, memory (MB), whole-hour walltime, queue and array settings.") from exc
    return spec, fields.get("job-name", "")


def _stage(text, key):
    matches = re.findall(r"(?m)^\s*private static final [^\n=]+\b" + key + r'\s*=\s*([^;]+);', text)
    if len(matches) != 1:
        raise invalid("Couldn't read the stage schedule", key)
    return matches[0].strip()


def _translate(group, folder):
    missing = REQUIRED - set(group)
    if missing:
        raise invalid("The script set is incomplete", ", ".join(sorted(missing)))
    jobfile = "slurmSubmitJob_aoasweep.sh"
    hashes = {name: digest(group[name], name) for name in CORE | {jobfile}}
    profile = next((p for p, signature in PROFILES.items() if hashes == signature), None)
    fixed_iterations = None
    # A simple literal step count is also supported when the rest of the
    # native solver macro and pipeline are identical to the native template.
    if profile is None:
        text = group["run.java"]
        matches = re.findall(r"getSimulationIterator\(\)\.step\(\s*(\d+)\s*\)", text)
        if len(matches) == 1:
            native_text = re.sub(r"getSimulationIterator\(\)\.step\(\s*\d+\s*\)", "getSimulationIterator().run()", text)
            if {**hashes, "run.java": digest(native_text, "run.java")} == PROFILES["native"]:
                profile, fixed_iterations = "native", int(matches[0])
    if profile is None:
        raise invalid("This script workflow isn't recognized", "Pace can't guarantee an equivalent run. New macro logic requires review; no code was run.")
    spec = _read_csv(group["userParamsSweep.csv"])
    settings, job = _sbatch(group[jobfile], len(spec["rows"]))
    spec.update(settings, mesh=True, cfl="file")
    if profile == "native":
        spec.update(kind="sweep", use_file_stopping=fixed_iterations is None)
        if fixed_iterations is not None:
            spec["iterations"] = fixed_iterations
    else:
        text = group["run.java"]
        def values(name):
            s = _stage(text, name)
            if not s.startswith("{") or not s.endswith("}"):
                raise invalid("The stage schedule must use literal arrays", name)
            return [v.strip() for v in s[1:-1].strip().rstrip(",").split(",")]
        try:
            parameter = re.fullmatch(r'"([^"\\]+)"', _stage(text, "ALPHA_PARAM"))[1]
            angles = [float(x) for x in values("STAGE_ALPHA")]
            iters = [int(x) for x in values("STAGE_ITERS")]
            qcr = [{"true": True, "false": False}[x] for x in values("STAGE_QCR")]
        except (TypeError, ValueError, KeyError) as exc:
            raise invalid("Invalid stage values") from exc
        if not len(angles) == len(iters) == len(qcr):
            raise invalid("The stage arrays must have the same length")
        spec.update(kind="rbv", stage_parameter=parameter, stage_switch_model=True,
                    stages=[list(row) for row in zip(angles, iters, qcr)])
    # Known pipeline files are translated into Pace's managed workflow. Any
    # additional files are retained as a team script bundle, not discarded.
    custom_scripts = {name: text for name, text in group.items() if name not in REQUIRED}
    if scripts.macros(custom_scripts):
        raise invalid("The package has extra macros")            # so run the package itself, extras included
    spec.update(custom_scripts=custom_scripts, custom_macros=[])
    spec = validate_spec(spec)
    name = (folder.name if str(folder) != "." else job or "Team run").replace("_", " ").replace("-", " ")
    desc = ("Staged parameter sweep" if profile == "staged" else f"Parameter sweep, {fixed_iterations:,} fixed iterations" if fixed_iterations is not None else "Parameter sweep using simulation stopping criteria")
    return {"folder": str(folder), "name": name[:60], "description": desc, "job_name": job, "spec": spec,
            "macro_candidates": [], "entry": "", "notes": [f"Kept with the preset but not run: {n}" for n in custom_scripts],
            "options": [], "unclear": False, "found": [], "changed": []}


def _run_as_written(files, folder, chosen=None):
    """Turn any other package into a preset that runs its own files, unchanged.

    With something that starts the rest, the whole package runs as written. Loose macros, such as new
    solver settings, run before the solver in a normal simulation. If it isn't clear what starts the
    package, the person is asked: chosen is their answer, or "" for a normal simulation.
    """
    found = scripts.macros(files)
    options = scripts.choices(files)
    if not options:
        raise invalid("There's nothing to run in here", "A preset needs a STAR-CCM+ macro (.java), a shell or Slurm script, or a Python script.")
    if chosen is not None and chosen not in options and chosen != "":
        raise invalid("That file can't start the package", str(chosen))
    entry = chosen if chosen is not None else scripts.job_script(files) if scripts.job_does_more(files) else scripts.entry_macro(files) if found else scripts.program_to_start(files)
    unclear = chosen is None and not entry and (not found or any(scripts.solves(c) for c in found.values()))
    program = bool(entry) and scripts.is_program(entry)
    spec = {k: v for k, v in runs.DEFAULTS.items() if k not in ("name", "sim", "email")}
    notes, job = [], scripts.job_script(files)
    if job:
        settings, notes = scripts.job_settings(files[job], program)
        spec.update(settings)
    table = next((n for n in files if PurePosixPath(n).name == "userParamsSweep.csv"), None)
    if table:
        try:
            spec.update(_read_csv(files[table]))
        except PaceError as exc:
            notes.append(f"userParamsSweep.csv couldn't be used as the case table: {exc.title}. {exc.help}".strip())
    reached, todo = set(), [entry] if entry in found else []     # everything the starting macro leads to
    while todo:
        at = todo.pop()
        reached.add(at)
        todo += [n for n in found if n not in reached and at in scripts.started_by(n, found)]
    # A macro that nothing else starts is probably something new. Settings can run first; a second
    # solver or mesh macro needs a person to decide.
    loose, first = [], []
    if not program:
        loose = [n for n in found if n not in reached and not (entry and scripts.started_by(n, found))]
        if not entry:
            loose = [n for n in loose if PurePosixPath(n).stem not in runs.RESERVED_MACROS]
        first = [n for n in loose if not scripts.solves(found[n]) and not scripts.meshes(found[n])]
        mesh = [n for n in loose if scripts.meshes(found[n]) and not scripts.solves(found[n])]
        if entry and len(mesh) == 1 and not any(scripts.meshes(found[n]) for n in reached):
            first += mesh                                        # nothing else builds the mesh, so it has to come first
        for n in loose:
            if n not in first and not unclear:
                notes.append(f"{n} won't run unless you tick it below." if entry else f"{n} meshes or solves by itself, and a normal simulation already does that. Tick it only if you mean to.")
        for n in options:
            if scripts.is_program(n) and n != job and not unclear:
                notes.append(f"{n} is kept with the preset but doesn't run. If it should, choose it above, or start it from the job script.")
    spec.update(kind="scripts" if entry else "sweep" if spec["rows"] else "single", mesh=True, iterations=1000,
                custom_scripts=files, custom_macros=first, entry=entry)
    spec = validate_spec(spec)
    name = str(folder).replace("_", " ").replace("-", " ").strip(" .") or PurePosixPath(entry or options[0]).stem
    return {"folder": str(folder), "name": name[:60], "job_name": "", "spec": spec, "macro_candidates": sorted(loose, key=str.casefold), "entry": entry,
            "description": ("" if unclear else f"Runs {PurePosixPath(entry).name} and its files as written" if entry else
                            f"Normal simulation with {len(first)} custom macro(s) before the solver")[:200],
            "options": options, "unclear": unclear,
            "notes": notes + scripts.warnings(files, entry), "found": scripts.settings_found(files), "changed": scripts.changed(files)}


def reread(body):
    """The same package again, with the person's choice of what starts it."""
    files, folder, entry = body.get("files"), str(body.get("folder", ""))[:240], body.get("entry")
    if not isinstance(files, dict) or not isinstance(entry, str) or any(not isinstance(v, str) for v in files.values()):
        raise invalid("Import the package again")
    return _run_as_written(files, PurePosixPath(folder or "."), entry)


def shared_preset(files):
    """A preset file a teammate saved from the app, or None."""
    if len(files) != 1 or next(iter(files)).suffix.lower() != ".json":
        return None
    try:
        saved = json.loads(next(iter(files.values())))
        name, spec = saved["name"], saved["spec"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(name, str) or not isinstance(spec, dict):
        return None
    spec = validate_spec({k: v for k, v in spec.items() if k in runs.DEFAULTS})
    own = spec.get("custom_scripts") or {}
    return {"folder": "Shared preset", "name": name[:60], "job_name": "", "spec": spec, "macro_candidates": spec.get("custom_macros", []),
            "entry": spec.get("entry", ""), "description": str(saved.get("description", ""))[:200], "options": [], "unclear": False, "notes": [],
            "found": scripts.settings_found(own), "changed": scripts.changed(own)}


def inspect_files(files, skipped=None):
    skipped = skipped or {}
    shared = shared_preset(files)
    if shared:
        return {"candidates": [shared], "rejected": []}
    # A package is the highest folder that holds something runnable, with everything below it. If the
    # macros sit in one place and the job script in another, they still belong together.
    def tops(paths):
        out = []
        for path in sorted(paths, key=lambda p: len(p.parts)):
            if not any(r in path.parents for r in out):
                out.append(path.parent)
        return out
    java, programs = tops(p for p in files if p.suffix.lower() == ".java"), tops(p for p in files if scripts.is_program(p.name))
    roots = java or programs
    if len(roots) == 1 and files:
        everything = [p.parent.parts for p in files]
        shared_parts = []
        for level in zip(*everything):
            if len(set(level)) > 1:
                break
            shared_parts.append(level[0])
        roots = [PurePosixPath(*shared_parts)]
    elif roots:
        roots = tops([r / "x" for r in roots])
    if not roots:
        raise invalid("There's nothing to run in here", "A preset needs a STAR-CCM+ macro (.java), a shell or Slurm script, or a Python script. "
                      "Choose the ZIP, folder or files that contain it.")
    inside = lambda path: next((r for r in roots if r in path.parents), None)
    groups, left_out = defaultdict(dict), defaultdict(list)
    for path, text in files.items():
        root = inside(path)
        if root is None:
            continue
        name = path.relative_to(root).as_posix()
        if re.fullmatch(scripts.FILE_NAME, name) and not name.startswith("-"):
            groups[root][name] = text
        else:
            left_out[root].append(f"{name} (rename it with plain letters and numbers)")
    for path, why in skipped.items():
        root = inside(path)
        if root is not None:
            left_out[root].append(f"{path.relative_to(root).as_posix()} ({why})")
    candidates, rejected = [], []
    for folder, group in sorted(groups.items(), key=lambda x: str(x[0])):
        try:
            candidate = _translate(group, folder)
        except PaceError:
            try:
                candidate = _run_as_written(group, folder)
            except PaceError as exc:
                rejected.append({"folder": str(folder), **exc.as_dict()})
                continue
        if left_out[folder]:
            candidate["notes"].append("Left out: " + ", ".join(left_out[folder][:12]) + ". If the scripts read these, put them in your scratch folder and use the full path.")
        candidates.append(candidate)
    return {"candidates": candidates, "rejected": rejected}
