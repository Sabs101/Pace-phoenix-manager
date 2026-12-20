"""Stand-ins for the Slurm commands and STAR-CCM+, used only by practice_pace.py.

The pretend solver follows the same file rules as PaceCase.java (stages, checkpoint,
solved file, flags) and prints a log in the same layout as a real one.

A .sim whose name contains "fail-mesh", "fail-license", "fail-diverge" or "capital-alpha" fails that way.
"""
import json
import math
import os
import random
import re
import shutil
import struct
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(os.environ["PACE_PRACTICE"])
JOBS = ROOT / "slurm"
SPEED = float(os.environ.get("PRACTICE_SPEED", "1"))
USER = os.environ.get("USER", "student")


def native(p):
    return f"{p[1].upper()}:{p[2:]}" if os.name == "nt" and re.match(r"^/[a-zA-Z]/", p) else p


def posix(p):
    p = Path(p).resolve().as_posix()
    return f"/{p[0].lower()}{p[2:]}" if os.name == "nt" else p


def jobs():
    found = []
    for p in JOBS.glob("*.json"):
        for _ in range(5):
            try:
                found.append(json.loads(p.read_text(encoding="utf-8")))
                break
            except (ValueError, OSError):
                time.sleep(0.02)
    return sorted(found, key=lambda j: (j["array"], j["task"]))


def clock(seconds):
    s = int(seconds)
    return f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02}"


def elapsed(j):
    return clock((j.get("ended") or time.time()) - j["started"]) if j.get("started") else "00:00:00"


def sbatch(argv):
    options, rest, test = {}, [], False
    i = 0
    while i < len(argv):
        a = argv[i]
        if rest:
            rest.append(a)
        elif a == "--test-only":
            test = True
        elif a == "--parsable":
            pass
        elif a.startswith("--"):
            k, _, v = a[2:].partition("=")
            options[k] = v
        elif a:
            rest.append(a)
        i += 1
    text = Path(rest[0]).read_text(encoding="utf-8") if rest else sys.stdin.read()
    header = dict(re.findall(r"(?m)^#SBATCH --([a-z-]+)=(\S+)", text))
    header.update(options)
    refuse = lambda why: (print(f"sbatch: error: {why}\nsbatch: error: Batch job submission failed: {why}", file=sys.stderr), sys.exit(1))
    if header.get("account") != "paceship-rbp":
        refuse("Invalid account or account/partition combination specified")
    if int(header.get("time", "1:0:0").split(":")[0]) > (8 if header.get("qos") == "embers" else 500):
        refuse("Requested time limit is invalid (missing or exceeds some limit)")
    if int(header.get("ntasks-per-node", "1")) * int(re.sub(r"\D", "", header.get("mem-per-cpu", "0")) or 0) > 770_000:
        refuse("Memory specification can not be satisfied")
    if test:
        print(f"sbatch: Job 1 to start at {time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(time.time() + 600))} using 24 processors "
              "on nodes practice-1 in partition cpu-small", file=sys.stderr)
        return
    counter = JOBS / "next_id"
    array = int(counter.read_text()) if counter.exists() else 5_000_000
    core, _, at_once = header.get("array", "0").partition("%")
    tasks = []
    for part in core.split(","):
        a, _, b = part.partition("-")
        tasks += range(int(a), int(b or a) + 1)
    counter.write_text(str(array + len(tasks) + 1))
    (JOBS / f"{array}.sbatch").write_text(text, encoding="utf-8", newline="\n")
    h, m, s = (header.get("time", "1:00:00").split(":") + ["0", "0"])[:3]
    for n, task in enumerate(tasks):
        job = {"id": array + n, "array": array, "task": task, "name": header.get("job-name", "job"), "state": "PENDING", "user": USER,
               "folder": posix(os.getcwd()), "script": f"{array}.sbatch", "args": rest[1:], "output": header.get("output", "slurm-%A_%a.out"),
               "after": (header.get("dependency", "").partition(":")[2] or None), "at_once": int(at_once or 1000), "submitted": time.time(),
               "started": None, "ended": None, "tiny": int(header.get("ntasks", "0") or 0) == 1,
               "limit": (int(h) * 3600 + int(m) * 60 + int(s)) / (1 if header.get("ntasks") else 60 * SPEED)}
        tmp = JOBS / f"{array}_{task}.tmp"
        tmp.write_text(json.dumps(job), encoding="utf-8")
        os.replace(tmp, JOBS / f"{array}_{task}.json")
    print(array)


def squeue(argv):
    form = argv[argv.index("-o") + 1] if "-o" in argv else "%i"
    for j in jobs():
        if j["state"] not in ("PENDING", "RUNNING"):
            continue
        why = "practice-1" if j["state"] == "RUNNING" else "(Dependency)" if j["after"] else "(Priority)"
        values = {"%i": f"{j['array']}_{j['task']}", "%j": j["name"], "%T": j["state"], "%M": elapsed(j), "%Z": folder_of(j), "%R": why}
        print(re.sub(r"%[a-zA-Z]", lambda m: values.get(m.group(), ""), form))


def sacct(argv):
    fields = argv[argv.index("-o") + 1].split(",")
    only = argv[argv.index("-j") + 1] if "-j" in argv else None
    for j in jobs():
        key = f"{j['array']}_{j['task']}"
        if only and key != only:
            continue
        values = {"JobID": key, "JobName": j["name"], "State": j["state"], "Elapsed": elapsed(j), "WorkDir": folder_of(j)}
        print("|".join(values.get(f, "") for f in fields))


def scancel(argv):
    for j in jobs():
        key = f"{j['array']}_{j['task']}"
        if (key in argv or str(j["array"]) in argv) and j["state"] in ("PENDING", "RUNNING"):
            (JOBS / f"{key}.order").write_text(f"CANCELLED by {USER}")


def python3(argv):
    """Run the app's status collector with this computer's Python and paths."""
    import subprocess
    real = subprocess.Popen

    def popen(args, **options):
        if args and args[0] in ("sacct", "squeue"):
            args = [sys.executable, os.path.abspath(__file__)] + list(args)
            options["env"] = dict(os.environ, PRACTICE_NATIVE="1")
        return real(args, **options)
    subprocess.Popen = popen
    sys.argv = ["-c"] + [native(a) for a in argv[2:]]
    exec(compile(argv[1], "remote", "exec"), {"__name__": "__main__"})


def folder_of(j):
    return native(j["folder"]) if os.environ.get("PRACTICE_NATIVE") else j["folder"]


def srun(argv):
    for n in range(24):
        print(f"{n}: practice-1")


def scontrol(argv):
    sys.exit(1)


# ---------------------------------------------------------------- the pretend STAR-CCM+
def png(path, width=320, height=180, shade=210):
    row = b"\x00" + bytes([shade]) * width
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) +
                           chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b""))


RESIDUALS = {"Continuity": (-6.0, .30), "X-momentum": (-6.5, .28), "Y-momentum": (-5.8, .28), "Z-momentum": (-5.9, .27),
             "Energy": (-6.1, .30), "Tke": (-4.3, .9), "Sdr": (-7.2, .12)}
FORCES = {"Cl_roll": -0.0058, "Cm_pitch": 0.0141, "Cn_yaw": 0.0414, "Cx": 0.0248, "Cy": 0.0820, "Cz": -0.3439}


def say(*lines):
    print(*lines, sep="\n", flush=True)


def starccm(argv):
    macro, sim = Path(native(argv[argv.index("-batch") + 1])), Path(native(argv[argv.index("-batch") + 2]))
    case = sim.parent
    say("Starting local server: starccm+ (practice)", "Simcenter STAR-CCM+ 2502.0001 Build 20.02.008 (practice)",
        "1 copy of ccmpsuite checked out from 27100@ugslic2.ecs.gatech.edu", f"Loading: {posix(sim)}", f"Playing macro: {posix(macro)}")
    manifest = next((p for p in (case.parent / "run.json", case.parent / "run.json.new") if p.exists()), None)
    original = json.loads(manifest.read_text(encoding="utf-8"))["spec"].get("sim", "") if manifest else ""
    if "fail-license" in original:
        say("License is not available: ccmpsuite. Unable to check out a license from 27100@ugslic2.ecs.gatech.edu")
        sys.exit(1)
    if macro.name == "mainScript.java":
        return rbv(case, macro.parent)
    if macro.name == "BetaContinuation.java":
        return continuation(case, macro)
    cfg = dict(l.split("=", 1) for l in (case / "pace_case.properties").read_text().split() if "=" in l)
    name = case.name.replace("_", "")
    stage = lambda s: ((case / "pace_stage.txt").write_text(s + "\n"), say("[pace] stage " + s.split("\n")[0]))
    checkpoint, done = case / f"{name}_checkpoint.sim", 0
    if (case / "pace_resume.flag").exists():
        done = json.loads(checkpoint.read_bytes()[:64].split(b"\n")[0] or b"{}").get("iteration", 0)
        say("[pace] resuming from the last checkpoint")
    else:
        if cfg["update_parameters"] == "true":
            stage("parameters")
            say("SETTING USER PARAMETERS:")
            head, row = (case / "userParams.csv").read_text().strip().split("\n")[:2]
            say(*[f"    {a} = {b}" for a, b in zip(head.split(",")[1:], row.split(",")[1:])])
            if "capital-alpha" in original and "alpha" in head.split(","):      # a sim whose parameter is called Alpha
                say("    WARNING: CSV column 'alpha' matches no global parameter in the sim; it was ignored",
                    "java.lang.RuntimeException: [pace] CSV column 'alpha' matches no global parameter in the sim. It has: [Alpha, beta]")
                sys.exit(0)
        if cfg["mesh"] == "true":
            stage("meshing")
            say("Executing Mesh Operation Automated Mesh", "Mesh Generation is parallel")
            for step in ("Surface Remesher", "Advancing Layer Mesher", "Generating core mesh", "Volume mesh"):
                time.sleep(1.5 / SPEED)
                say(f"Executing {step}")
                if "fail-mesh" in original and step.startswith("Adv"):
                    say('error: Server Error', 'Object named "Automated Mesh" does not exist in manager MeshOperationManager')
                    sys.exit(0)                                  # the real one also exits 0 after a macro error
            checkpoint.write_bytes(b'{"iteration": 0}\n' + b"\0" * 200_000)
    wanted = int(cfg["iterations"])
    if wanted == 0:
        stage("saving")
        (case / f"{name}_meshed.sim").write_bytes(os.urandom(2_000_000))
        return finish(case, checkpoint, stage)
    solve(case, wanted, done, stage, checkpoint, "[pace] iteration {} of {}", "fail-diverge" in original)
    stage("saving")
    (case / f"{name}_solved.sim").write_bytes(os.urandom(8_000_000))
    results(case)
    finish(case, checkpoint, stage)


def finish(case, checkpoint, stage):
    checkpoint.unlink(missing_ok=True)
    stage("finished")
    (case / "case_finished.flag").write_text("finished\n")
    say("[pace] case finished", "Server process exited with code : 0")


def results(case):
    rng = random.Random(case.name)
    (case / "reports.out").write_text("".join(f"{k}, {v * rng.uniform(.8, 1.2):.6f}, \n" for k, v in FORCES.items()))
    (case / "params.out").write_text("airSpeed, 33.8, m/s\n")
    for plot in ("Residuals", "Cx", "Cz", "Cm_pitch"):
        png(case / f"{plot}.png")


def solve(case, wanted, done, stage, checkpoint, line, diverge=False):
    stage(f"solving\nfrom={done}")
    rng = random.Random(str(case))
    names = list(RESIDUALS) + list(FORCES)
    say(line.format(done, wanted))
    rate = 25 * SPEED                                            # iterations per second
    for i in range(done + 1, wanted + 1):
        if (i - done - 1) % 25 == 0:
            say("     Iteration" + "".join(f"{n:>14}" for n in names))
        values = []
        for floor, width in RESIDUALS.values():
            values.append(10 ** (floor * (1 - math.exp(-i / (wanted * width * .55))) + rng.gauss(0, .012)))
        if diverge and i > wanted * .3:
            values = [10 ** ((i - wanted * .3) / 12)] * len(RESIDUALS)
        values += [v * (1 - math.exp(-i / (wanted * .08))) * (1 + rng.gauss(0, .0006)) for v in FORCES.values()]
        say(f"{i:>14}" + "".join(f"{v:>14.6e}" for v in values))
        if diverge and i > wanted * .3 + 60:
            say("A floating point exception has occurred: floating point exception [Overflow].", "error: Server Error")
            sys.exit(0)
        if i % 10 == 0 or i == wanted:
            say(line.format(i, wanted))
        if i % 100 == 0 and checkpoint and i < wanted:
            tmp = checkpoint.with_name("saving_" + checkpoint.name)
            tmp.write_bytes(json.dumps({"iteration": i}).encode() + b"\n" + b"\0" * 200_000)
            os.replace(tmp, checkpoint)
            say("[pace] checkpoint saved")
        time.sleep(1 / rate)


def rbv(case, folder):
    src = (folder / "run.java").read_text(encoding="utf-8")
    total = sum(int(x) for x in re.search(r"STAGE_ITERS\s*=\s*\{([^}]*)\}", src).group(1).split(","))
    done = 0
    if (case / "resume.flag").exists():
        done = int((case / "resume.flag").read_text().split("=")[1])
        say(f"RESUMING from the autosave at iteration {done} of {total}")
    name = case.name.replace("_", "")
    saved = case / f"{name}_1@{total:05}.sim"
    solve(case, total, done, lambda s: None, None, "    [progress] iteration {} / {}   (1.0 s/iteration average; about 0.5 h left at this pace)")
    say(f"\nStaged run finished after {total} iterations.")
    saved.unlink(missing_ok=True)
    (case / f"{name}_solved.sim").write_bytes(os.urandom(8_000_000))
    results(case)
    (case / "case_finished.flag").write_text("")


def continuation(case, macro):
    src = macro.read_text(encoding="utf-8")
    end, step = (float(re.search(rf"{k}\s*=\s*([-\d.]+)", src).group(1)) for k in ("BETA_END", "D_BETA"))
    with open(case / "beta_results.csv", "w") as f:
        f.write("beta,status,iterations,Cz\n")
        beta = step
        while beta <= end + 1e-9:
            time.sleep(1 / SPEED)
            f.write(f"{beta},converged,825,{-0.34 + beta / 100}\n")
            say(f"BetaContinuation: beta {beta} -> converged after 825 iterations")
            beta += step
    say("BetaContinuation: finished.")


if __name__ == "__main__":
    tool, args = sys.argv[1], sys.argv[2:]
    {"sbatch": sbatch, "squeue": squeue, "sacct": sacct, "scancel": scancel, "srun": srun, "scontrol": scontrol, "python3": python3, "starccm+": starccm}[tool](args)
