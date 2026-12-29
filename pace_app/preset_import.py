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

from . import runs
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
    return path.name in REQUIRED or path.suffix.lower() in {".java", ".sh", ".bash", ".py", ".m", ".r", ".ps1", ".bat", ".cmd", ".csv", ".properties", ".json", ".txt"}


def _insert(files, path, value):
    if path in files:
        raise invalid("The package contains duplicate script paths", str(path))
    if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_TEXT:
        raise invalid("A script or CSV is too large to inspect", str(path))
    files[path] = value


def inspect_zip(stream):
    files, total = {}, 0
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
                total += item.file_size
                if item.file_size > MAX_TEXT or total > MAX_TOTAL:
                    raise invalid("The scripts are too large to inspect", "Choose just the script folder.")
                with archive.open(item) as source:
                    data = source.read(MAX_TEXT + 1)
                if len(data) > MAX_TEXT:
                    raise invalid("A script is too large to inspect")
                _insert(files, path, data.decode("utf-8-sig"))
    except (zipfile.BadZipFile, UnicodeError, RuntimeError, NotImplementedError, OSError) as exc:
        raise invalid("Couldn't read this script ZIP", "Select an ordinary ZIP containing UTF-8 text scripts and support files.") from exc
    return inspect_files(files)


def inspect_folder(body):
    entries = body.get("files")
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise invalid("Choose a folder containing the team scripts")
    files, total = {}, 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise invalid("Invalid script file")
        path = _path(entry.get("path"))
        if not _wanted(path):
            continue
        value = entry.get("text")
        _insert(files, path, value)
        total += len(value.encode("utf-8"))
        if total > MAX_TOTAL:
            raise invalid("The scripts are too large to inspect")
    return inspect_files(files)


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
    spec.update(custom_scripts=custom_scripts, custom_macros=[])
    spec = validate_spec(spec)
    name = (folder.name if str(folder) != "." else job or "Team run").replace("_", " ").replace("-", " ")
    desc = ("Staged parameter sweep" if profile == "staged" else f"Parameter sweep, {fixed_iterations:,} fixed iterations" if fixed_iterations is not None else "Parameter sweep using simulation stopping criteria")
    return {"folder": str(folder), "name": name[:60], "description": desc, "job_name": job, "spec": spec,
            "macro_candidates": _macro_candidates(custom_scripts)}


def _macro_candidates(files):
    """Only offer files that declare a matching STAR-CCM+ macro class."""
    reserved = {"PaceCase", "SavePlots", "BetaContinuation", "mainScript", "run", "mesh",
                "UpdateParamsaoasweep", "ExportReportsParams", "hardcopyPlots"}
    found = []
    for name, source in files.items():
        stem = PurePosixPath(name).stem
        if (PurePosixPath(name).suffix.lower() == ".java" and stem not in reserved
                and re.search(r"\bclass\s+" + re.escape(stem) + r"\s+extends\s+StarMacro\b", source)):
            found.append(name)
    return sorted(found, key=str.casefold)


def _translate_custom(group, folder):
    """Keep an unrecognized script bundle intact and start from safe run defaults.

    Pace does not guess what unfamiliar macros do. A user can explicitly select
    compatible Java macros to run at the managed pre-solve hook after reviewing
    the source; shell and support files are carried with the preset only.
    """
    files = dict(group)
    if not any(PurePosixPath(name).suffix.lower() in (".java", ".sh", ".bash", ".py", ".m", ".r", ".ps1", ".bat", ".cmd") for name in files):
        raise invalid("No supported script files found in this folder")
    spec = {k: v for k, v in runs.DEFAULTS.items() if k not in ("name", "sim", "email")}
    spec.update(kind="single", mesh=True, iterations=1000, custom_scripts=files, custom_macros=[])
    if "userParamsSweep.csv" in files:
        try:
            table = _read_csv(files["userParamsSweep.csv"])
            spec.update(kind="sweep", columns=table["columns"], rows=table["rows"])
        except PaceError:
            pass
    if "slurmSubmitJob_aoasweep.sh" in files and spec.get("kind") == "sweep":
        try:
            settings, _ = _sbatch(files["slurmSubmitJob_aoasweep.sh"], len(spec["rows"]))
            spec.update(settings)
        except PaceError:
            pass
    spec = validate_spec(spec)
    name = str(folder).replace("_", " ").replace("-", " ").strip() or "Custom scripts"
    description = f"Custom script package · {len(files)} file(s)"
    return {"folder": str(folder), "name": name[:60], "description": description,
            "job_name": "", "spec": spec, "macro_candidates": _macro_candidates(files)}


def inspect_files(files):
    groups = defaultdict(dict)
    for path, text in files.items():
        groups[path.parent][path.name] = text
    candidates, rejected = [], []
    fingerprints = set()
    for folder, group in sorted(groups.items(), key=lambda x: str(x[0])):
        if not any(PurePosixPath(name).suffix.lower() in (".java", ".sh", ".bash", ".py", ".m", ".r", ".ps1", ".bat", ".cmd") for name in group):
            continue
        try:
            candidate = _translate(group, folder)
        except PaceError as exc:
            try:
                candidate = _translate_custom(group, folder)
            except PaceError as custom_exc:
                rejected.append({"folder": str(folder), **custom_exc.as_dict()})
                continue
        fingerprint = hashlib.sha256(json.dumps(
            {"spec": candidate["spec"], "macro_candidates": candidate["macro_candidates"]},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
        if fingerprint not in fingerprints:
            fingerprints.add(fingerprint)
            candidates.append(candidate)
    if not candidates and not rejected:
        raise invalid("No team script set found", "Choose a ZIP or folder with the Java macros, Slurm script and userParamsSweep.csv together.")
    return {"candidates": candidates, "rejected": rejected}
