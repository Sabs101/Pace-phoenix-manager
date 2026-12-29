"""python -m unittest discover tests     (the job-script tests need bash and flock, so they skip on Windows)"""
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path, PurePosixPath
from unittest import mock

import numpy as np
import paramiko
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pace_app import engine, practice, preset_import, remote, results, runs, server                # noqa: E402
from pace_app.cluster import Cluster, PaceError                                           # noqa: E402

SPEC = {"name": "test run", "sim": "pace_sims/practice_wing.sim", "email": "a@gatech.edu"}
SWEEP = {**SPEC, "kind": "sweep", "columns": ["alpha"], "at_once": 2}
read = lambda **k: runs.read_spec({**SPEC, **k})


class Settings(unittest.TestCase):
    def test_continuation_never_turns_a_ramp_into_a_fixed_cfl(self):
        with self.assertRaises(PaceError) as c:
            read(kind="continuation", cfl="ramp")
        self.assertEqual(c.exception.detail, "cfl")
        files, *_ = runs.build_files(read(kind="continuation"))
        self.assertNotIn("CONSTANT_CFL", files["BetaContinuation.java"])

    def test_every_kind_builds_complete_valid_scripts(self):
        kinds = [dict(kind="single", cfl="ramp"), dict(kind="mesh"), dict(kind="continuation", beta_start=0, outer_name="alpha"),
                 dict(kind="sweep", columns=["alpha"], rows=[["1"], ["2"]])]
        kinds += [json.loads(p.read_text(encoding="utf-8"))["spec"] for p in (ROOT / "presets").glob("*.json")]
        for k in kinds:
            for name, text in runs.build_files(read(**k))[0].items():
                self.assertNotIn("@@", text, name)
                if name.endswith(".sbatch") and shutil.which("bash") and os.name != "nt":
                    self.assertEqual(subprocess.run(["bash", "-n"], input=text, text=True, capture_output=True).stderr, "")


class Convergence(unittest.TestCase):
    def frame(self, lift):
        i = np.arange(1, len(lift) + 1)
        return pd.DataFrame({"Continuity": 1.0 / i, "Lift Monitor": lift, "Solver Elapsed Time": i * 3.0}, index=i)

    def test_settled_moving_and_invalid(self):
        flat, rng = 0.5 + np.exp(-np.arange(1000) / 60), np.random.default_rng(1)
        self.assertEqual(results.judge(self.frame(flat + rng.normal(0, 1e-4, 1000)))["state"], "settled")
        self.assertEqual([m["name"] for m in results.judge(self.frame(flat + np.arange(1000) * 5e-4))["monitors"]], ["Lift Monitor"])
        bad = flat.copy(); bad[-5:] = np.inf
        self.assertEqual(results.judge(self.frame(bad))["state"], "invalid")

    def test_a_moment_that_should_be_zero_is_settled(self):
        noise = np.exp(-np.arange(1000) / 60) * .02 + np.random.default_rng(2).normal(0, 1e-7, 1000)
        self.assertEqual(results.judge(self.frame(noise))["state"], "settled")

    def test_a_monitor_missing_from_the_new_log_is_not_a_nan(self):
        df = self.frame(np.full(400, .5)); df.loc[390:, "Lift Monitor"] = np.nan
        self.assertNotEqual((results.judge(df) or {}).get("state"), "invalid")

    def test_printed_nan_is_recognised(self):
        df = engine.parse_residual_log("  Iteration    Continuity\n" + "".join(f"{i:>11}{v:>14}\n" for i, v in [(1, "1.0"), (2, "NaN")]))
        self.assertEqual(results.judge(df)["state"], "invalid")


class Status(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); (self.d / "case_0").mkdir()
        self.addCleanup(shutil.rmtree, self.d)

    def test_continuation_reports_its_angles(self):
        c = self.d / "case_0"
        (c / "starccm_1_r0_try1.log").write_text("x")
        (c / "beta_results.csv").write_text("beta,status,iterations,CL\n0.0,converged,900,0.1\n1.0,converged,900,0.2\n1.0,converged,900,0.25\n")
        spec = {"beta_start": 0, "beta_end": 9, "beta_step": 1, "beta_name": "Beta"}
        case = remote.case_state(str(self.d), 0, "continuation", True, spec)
        case["job"] = {"state": "RUNNING", "live": True}
        seen = runs.describe(case, {"kind": "continuation"}, time.time())
        self.assertEqual((seen["state"], seen["progress"]), ("solving", .2))
        table = engine.parse_points((c / "beta_results.csv").read_text(), spec)
        self.assertEqual((table["columns"][0], len(table["rows"]), table["rows"][-1][-1]), ("Beta", 2, .25))

    def test_nan_reports_are_flagged_but_unavailable_ones_are_not(self):
        c = self.d / "case_0"
        for f, t in {"case_finished.flag": "x", "case0_solved.sim": "x", "reports.out": "CL, NaN, \nCustom, NaN, ERROR\nCD, 0.02, \n"}.items():
            (c / f).write_text(t)
        case = remote.case_state(str(self.d), 0, "single", True, {})
        self.assertEqual(case["invalid"], ["CL"])
        self.assertIn("invalid", runs.describe(case, {}, time.time())["label"])

    def test_slurm_history_is_found_after_the_folder_is_renamed(self):
        d = self.d / "pace_runs" / "new"
        (d / "case_0").mkdir(parents=True)
        (d / "run.json").write_text(json.dumps({"name": "old", "kind": "single", "cases": [0], "spec": SPEC, "folder": "pace_runs/old"}))
        (d / "case_0" / ".pace_last_job").write_text("77_0")
        said = []
        history = f"77_0|pace|TIMEOUT|08:00:00|{self.d}/pace_runs/old"
        with mock.patch.object(remote, "command", lambda a: (history if a[0] == "sacct" else "", "")), mock.patch.object(remote, "print", said.append, create=True):
            remote.status(str(self.d / "pace_runs"))
        run = json.loads(said[0])["runs"][0]
        self.assertEqual((run["name"], run["cases"][0]["job"]["state"]), ("new", "TIMEOUT"))
        self.assertFalse(run["cases"][0]["submission_pending"])

    def test_finished_runs_never_ask_the_accounting_database(self):
        root = self.d / "pace_runs"
        for name, done in (("a", True), ("b", False)):
            (root / name / "case_0").mkdir(parents=True)
            (root / name / "run.json").write_text(json.dumps({"name": name, "kind": "single", "cases": [0], "spec": SPEC}))
            (root / name / "case_0" / ".pace_last_job").write_text("77_0")
            if done:
                (root / name / "case_0" / "case_finished.flag").touch(); (root / name / "case_0" / "case0_solved.sim").write_text("x")
        for only, expected in (("a", 0), ("b", 1), ("", 1)):
            asked = []
            with mock.patch.object(remote, "command", lambda a: (asked.append(a), ("", ""))[1]), mock.patch.object(remote, "print", lambda *_: None, create=True):
                remote.status(str(root), only)
            sacct = [a for a in asked if a[0] == "sacct"]
            self.assertEqual(len(sacct), expected)
            self.assertTrue(all("77_0" in a for a in sacct))


FAKE = r'''#!/usr/bin/env python3
import fcntl, json, os, re, sys
db = os.environ["FAKE_DB"]; me = os.path.basename(sys.argv[0]); a = sys.argv[1:]
lock = open(db + ".lock", "w"); fcntl.flock(lock, fcntl.LOCK_EX)
d = json.load(open(db))
opt = lambda k: next((x.split("=", 1)[1] for x in a if x.startswith(k + "=")), "")
if me == "sbatch":
    if "--test-only" in a: sys.exit(0)
    script = next(x for x in a if x.endswith(".sbatch")); text = open(script).read()
    array = opt("--array") or re.search(r"--array=(\S+)", text)[1]
    tasks = []
    for part in array.split("%")[0].split(","):
        lo, _, hi = part.partition("-"); tasks += range(int(lo), int(hi or lo) + 1)
    d["n"] += 1
    for i in tasks:
        d["jobs"].append(dict(id="%d_%d" % (d["n"], i), name=re.search(r"--job-name=(\S+)", text)[1], state="PENDING", dir=os.getcwd(), dep=opt("--dependency")))
    print(d["n"] if "--parsable" in a else "Submitted")
elif me == "squeue":
    f = a[a.index("-o") + 1]
    for j in d["jobs"]:
        if j["state"] in ("PENDING", "RUNNING"):
            print(f.replace("%i", j["id"]).replace("%T", j["state"]).replace("%Z", j["dir"]).replace("%j", j["name"]))
elif me == "sacct":
    for j in d["jobs"]:
        if j["id"] == a[a.index("-j") + 1]: print(j["id"] + "|" + j["state"])
elif me == "scancel":
    for j in d["jobs"]:
        if j["id"] in a: j["state"] = "CANCELLED"
elif me == "scontrol":
    d["throttle"].append(" ".join(a))
json.dump(d, open(db, "w"))
'''


@unittest.skipUnless(shutil.which("flock") and os.name != "nt", "needs a Linux shell")
class JobScripts(unittest.TestCase):
    """The real shell commands, run against a stand-in for Slurm."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, self.d)
        (self.d / "bin").mkdir(); (self.d / "db").write_text(json.dumps({"n": 100, "jobs": [], "throttle": []}))
        for n in ("sbatch", "squeue", "sacct", "scancel", "scontrol"):
            p = self.d / "bin" / n; p.write_text(FAKE); p.chmod(p.stat().st_mode | stat.S_IXUSR)
        self.env = {**os.environ, "PATH": f"{self.d}/bin:{os.environ['PATH']}", "FAKE_DB": str(self.d / "db"), "USER": "me"}
        self.c = practice.PracticeCluster("me", self.d / "scratch"); self.c.connect("")
        self.c.advance = lambda: None
        def run(command, timeout=60):
            r = subprocess.run(["bash", "-c", command], capture_output=True, text=True, env=self.env, timeout=timeout)
            return r.stdout, r.stderr, r.returncode
        self.c.run = run

    db = property(lambda self: json.loads((self.d / "db").read_text()))

    def change(self, **states):
        d = self.db
        for j in d["jobs"]:
            j["state"] = states.get("j" + j["id"], j["state"])
        (self.d / "db").write_text(json.dumps(d))

    def recover(self, folder, job, case):
        script = "recover.sbatch" if (folder / "recover.sbatch").exists() else "rbv_recovery.sbatch"
        return subprocess.run(["bash", script, job, str(case)], cwd=folder, capture_output=True, text=True, env={**self.env, "SLURM_SUBMIT_DIR": str(folder)})

    def test_large_sweep_registers_every_recovery_job(self):
        run = runs.submit(self.c, runs.read_spec({**SWEEP, "rows": [[str(i)] for i in range(40)]}))
        watchers = [j for j in self.db["jobs"] if j["name"] == "pace-recover"]
        self.assertEqual(sorted(j["dep"] for j in watchers), sorted(f"afterany:101_{i}" for i in range(40)))
        self.assertFalse(list((self.d / "scratch/pace_runs" / run).glob("case_*/.pace_watcher_missing")))

    def test_recovery_stays_inside_the_limit(self):
        for spec in (runs.read_spec({**SWEEP, "rows": [[str(i)] for i in range(6)]}),
                     runs.read_spec({**SWEEP, "name": "staged", "kind": "rbv", "stages": [[1, 10, False]], "rows": [[str(i)] for i in range(6)]})):
            folder = self.d / "scratch/pace_runs" / runs.submit(self.c, spec)
            first = next(j["id"].split("_")[0] for j in reversed(self.db["jobs"]) if not j["name"].startswith("pace-") )
            (folder / "case_0" / "x@100.sim").write_text("save")
            self.change(**{f"j{first}_0": "PREEMPTED", f"j{first}_1": "RUNNING", f"j{first}_2": "RUNNING"})
            done = self.recover(folder, f"{first}_0", 0)
            self.assertEqual(done.returncode, 0, done.stderr)
            again = [j for j in self.db["jobs"] if j["dir"] == str(folder) and not j["name"].startswith("pace-") and not j["id"].startswith(first)]
            self.assertEqual(len(again), 1)
            self.assertEqual(again[0]["dep"], f"afterany:{first}_1")               # waits for a slot
            self.assertEqual(self.db["throttle"][-1], f"update JobId={first} ArrayTaskThrottle=1")
            self.change(**{"j" + again[0]["id"]: "COMPLETED"})                      # and gives the share back
            self.recover(folder, again[0]["id"], 0)
            self.assertEqual(self.db["throttle"][-1], f"update JobId={first} ArrayTaskThrottle=2")

    def test_a_helper_never_gives_up_too_early(self):
        run = runs.submit(self.c, runs.read_spec({**SWEEP, "at_once": 1, "rows": [["0"]]})); folder = self.d / "scratch/pace_runs" / run
        text = (folder / "recover.sbatch").read_text(); (folder / "recover.sbatch").write_text(text.replace("sleep 5", "sleep 0"))
        job, solver = "101_0", lambda: [j for j in self.db["jobs"] if j["name"] != "pace-recover"]
        for state in ("PENDING", "RUNNING"):                      # Slurm put the case back itself: keep watching
            self.change(**{f"j{job}": state}); before = len(self.db["jobs"])
            self.assertEqual(self.recover(folder, job, 0).returncode, 0)
            added = self.db["jobs"][before:]
            self.assertEqual([(j["name"], j["dep"]) for j in added], [("pace-recover", f"afterany:{job}")])
        for i in range(25):                                       # kicked off again and again, but always further along
            (folder / "case_0/case0_checkpoint.sim").write_text("x" * (i + 1))
            self.change(**{f"j{job}": "PREEMPTED"}); self.recover(folder, job, 0)
            self.assertEqual(len(solver()), i + 2)
            job = solver()[-1]["id"]
        for i in range(12):                                       # no new save any more: ten tries, then stop
            self.change(**{f"j{job}": "TIMEOUT"}); self.recover(folder, job, 0); job = solver()[-1]["id"]
        self.assertEqual(len(solver()), 1 + 25 + 9)          # the tenth run in a row without progress is the last
        self.change(**{f"j{job}": "FAILED"}); n = len(self.db["jobs"])
        self.recover(folder, job, 0); self.assertEqual(len(self.db["jobs"]), n)

    def test_paid_queue_is_resubmitted_twice_at_most(self):
        run = runs.submit(self.c, runs.read_spec({**SPEC, "queue": "inferno"})); folder = self.d / "scratch/pace_runs" / run
        solver = lambda: [j for j in self.db["jobs"] if j["name"] != "pace-recover"]
        for i in range(5):
            (folder / "case_0/case0_checkpoint.sim").write_text("x" * (i + 1))
            job = solver()[-1]["id"]; self.change(**{f"j{job}": "TIMEOUT"}); self.recover(folder, job, 0)
        self.assertEqual(len(solver()), 3)

    def test_an_older_run_gets_the_new_helper_when_restarted(self):
        run = runs.submit(self.c, runs.read_spec({**SWEEP, "rows": [["0"]]})); folder = self.d / "scratch/pace_runs" / run
        (folder / "recover.sbatch").write_text("#!/bin/bash\n#SBATCH --qos=embers\n#SBATCH --time=00:05:00\necho old\n")
        runs.stop(self.c, run); runs.restart(self.c, run, [0])
        text = (folder / "recover.sbatch").read_text()
        self.assertIn("PACE_RECOVER_V2", text); self.assertIn("--time=00:05:00", text); self.assertNotIn("echo old", text)

    def test_stop_then_restart(self):
        run = runs.submit(self.c, runs.read_spec({**SWEEP, "rows": [["0"], ["4"]]}))
        runs.stop(self.c, run)
        self.assertTrue(all(j["state"] == "CANCELLED" for j in self.db["jobs"]))
        runs.restart(self.c, run, [0, 1], {"hours": 3})
        self.assertEqual(sum(j["state"] == "PENDING" for j in self.db["jobs"]), 4)


def macro(name, body):
    return f"package macro;\nimport star.common.*;\npublic class {name} extends StarMacro {{\n  public void execute() {{ {body} }}\n}}\n"


class Imports(unittest.TestCase):
    """Whatever a teammate changes must be what runs."""
    standard = {n: engine.job_file(n) for n in engine.RBV_MACROS} | {"userParamsSweep.csv": "ID,alpha\n0,2\n1,4\n"}

    def read(self, files):
        return preset_import.inspect_files({PurePosixPath("team/" + n): t for n, t in files.items()})["candidates"][0]

    def test_an_edited_script_is_used_not_translated(self):
        edited = self.standard["run.java"].replace("{1000, 500, 1500}", "{800, 500, 1500}").replace("PROGRESS_EVERY = 50", "PROGRESS_EVERY = 25")
        c = self.read({**self.standard, "run.java": edited})
        self.assertEqual((c["spec"]["kind"], c["entry"], c["changed"]), ("scripts", "mainScript.java", ["run.java"]))
        self.assertIn({"file": "run.java", "name": "STAGE_ITERS", "value": "{800, 500, 1500}"}, c["found"])
        files, job, _ = runs.build_files(read(**c["spec"]))
        self.assertEqual(files["team_scripts/run.java"], edited)
        self.assertIn("PaceScripts.java", files[job]); self.assertNotIn("@@", files[job])
        self.assertIn('"1" = 1 ]', files[job])                    # these scripts can resume

    def test_a_new_macro_is_run_first(self):
        c = self.read({**self.standard, "Turbulence.java": macro("Turbulence", "")})
        self.assertEqual(c["spec"]["custom_macros"], ["Turbulence.java"])
        self.assertIn("custom_macros=Turbulence.java", runs.build_files(read(**c["spec"]))[0]["pace_case.properties"])

    def test_one_loose_macro_joins_a_normal_run(self):
        c = self.read({"SolverSettings.java": macro("SolverSettings", "")})
        self.assertEqual((c["spec"]["kind"], c["spec"]["custom_macros"]), ("single", ["SolverSettings.java"]))

    def test_any_names_work_and_nothing_is_lost_silently(self):
        c = self.read({"go.java": macro("go", 'play("grid.java"); play("solve.java");'), "grid.java": macro("grid", "generateVolumeMesh();"),
                       "solve.java": macro("solve", "getSimulationIterator().step(40);"), "second.java": macro("second", "getSimulationIterator().run();"),
                       "my notes.txt": "x", "job.slurm": "#!/bin/bash\n#SBATCH -t 90\n#SBATCH --mem-per-cpu=8G\n#SBATCH --exclusive\nmodule load starccmplus/19.06\n"})
        self.assertEqual((c["entry"], c["spec"]["hours"], c["spec"]["memory"], c["spec"]["module"]), ("go.java", 2, 8192, "starccmplus/19.06"))
        notes = " ".join(c["notes"])
        self.assertIn("my notes.txt", c["spec"]["custom_scripts"])
        for word in ("second.java", "--exclusive", "start"):
            self.assertIn(word, notes)

    def test_the_person_decides_when_it_is_not_clear_what_starts(self):
        two = {n + ".java": macro(n, "getSimulationIterator().step(9);") for n in ("one", "two")} | {"inlet profile.tbl": "1 2"}
        c = self.read(two)
        self.assertTrue(c["unclear"]); self.assertEqual(c["options"], ["one.java", "two.java"])
        again = preset_import.reread({"files": c["spec"]["custom_scripts"], "folder": "x", "entry": "two.java"})
        self.assertEqual((again["unclear"], again["entry"], again["spec"]["kind"]), (False, "two.java", "scripts"))
        self.assertIn("inlet profile.tbl", again["spec"]["custom_scripts"])

    def test_a_job_script_that_does_more_is_run_itself(self):
        c = self.read({"solve.java": macro("solve", "getSimulationIterator().run();"), "prep.py": "print(1)",
                       "go.sh": "#!/bin/bash\n#SBATCH -t 2:00:00\npython3 prep.py\nstarccm+ -power -batch solve.java wing.sim\n"})
        self.assertEqual((c["entry"], c["spec"]["kind"]), ("go.sh", "scripts"))
        files, job, _ = runs.build_files(read(**c["spec"]))
        self.assertIn("PROGRAM=go.sh", files[job]); self.assertIn("for name in wing.sim;", files[job]); self.assertNotIn("@@", files[job])
        if shutil.which("bash") and os.name != "nt":
            self.assertEqual(subprocess.run(["bash", "-n"], input=files[job], text=True, capture_output=True).stderr, "")

    def test_parts_in_separate_folders_stay_together(self):
        got = preset_import.inspect_files({PurePosixPath("p/macros/run.java"): macro("run", "getSimulationIterator().run();"), PurePosixPath("p/slurm/job.sh"): "#SBATCH -N 2\n",
                                           PurePosixPath("p/data/in.xy"): "1"}, {PurePosixPath("p/data/part.dbs"): "not a text file"})["candidates"]
        self.assertEqual((len(got), got[0]["entry"], got[0]["spec"]["nodes"]), (1, "macros/run.java", 2))
        self.assertIn("part.dbs", got[0]["notes"][-1])

    def test_macros_with_no_mesh_step_get_the_mesh_macro_first(self):
        c = self.read({"solve.java": macro("solve", "getSimulationIterator().run();"), "mesh.java": macro("mesh", "generateVolumeMesh();"), "Tune.java": macro("Tune", "")})
        self.assertEqual((c["entry"], c["spec"]["custom_macros"]), ("solve.java", ["Tune.java", "mesh.java"]))


class _Ssh(paramiko.ServerInterface):
    def check_auth_password(self, *_): return paramiko.AUTH_SUCCESSFUL
    def check_channel_request(self, *_): return paramiko.OPEN_SUCCEEDED
    def check_channel_exec_request(self, channel, command):
        def work():
            r = subprocess.run(["bash", "-c", command.decode()], capture_output=True)
            channel.sendall(r.stdout); channel.sendall_stderr(r.stderr); channel.send_exit_status(r.returncode); channel.close()
        threading.Thread(target=work, daemon=True).start()
        return True


class _Sftp(paramiko.SFTPServerInterface):
    opened = 0
    def __init__(self, *a, **k): super().__init__(*a, **k); type(self).opened += 1
    def stat(self, path):
        try: return paramiko.SFTPAttributes.from_stat(os.stat(path))
        except OSError as e: return paramiko.SFTPServer.convert_errno(e.errno)
    def open(self, path, flags, attr):
        h = paramiko.SFTPHandle(flags); h.readfile = open(path, "rb"); h.stat = lambda: self.stat(path); return h


@unittest.skipUnless(shutil.which("bash") and os.name != "nt", "needs bash")
class Connection(unittest.TestCase):
    """The real SSH code, against a real SSH server on this computer."""

    def test_commands_and_shared_file_channels(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d)
        listen = socket.create_server(("127.0.0.1", 0)); self.addCleanup(listen.close)
        def serve():
            t = paramiko.Transport(listen.accept()[0]); t.add_server_key(paramiko.RSAKey.generate(2048))
            t.set_subsystem_handler("sftp", paramiko.SFTPServer, _Sftp); t.start_server(server=_Ssh())
            self.addCleanup(t.close)
        c = Cluster("me", "127.0.0.1", listen.getsockname()[1], Path(d) / "known"); c._find_scratch = lambda: d
        self.addCleanup(c.close)
        with mock.patch.object(c, "check_reachable"):
            threading.Thread(target=serve, daemon=True).start(); c.connect("x")
        for size in (0, 5, 300_000):                              # nothing may be lost when output and exit arrive together
            for _ in range(8):
                self.assertEqual(len(c.run(f"head -c {size} /dev/zero | tr '\\0' x")[0]), size)
        # The quick shell answers like the login shell, and steps aside for good if it can't find something.
        with mock.patch.dict(os.environ, {"USER": "me"}):
            (Path(d) / "pace_runs").mkdir()
            for search_path, after in ((os.environ["PATH"], os.environ["PATH"]), ("/nowhere", "")):
                c._search_path = search_path
                self.assertEqual(runs.on_pace(c, ["folders", d], "failed"), {"folders": []})
                self.assertEqual(c._search_path, after)
        (Path(d) / "f").write_text("hello")
        for _ in range(5):
            with c.sftp() as s:
                self.assertEqual(s.open(f"{d}/f").read(), b"hello")
        with self.assertRaises(FileNotFoundError), c.sftp() as s:
            s.stat(f"{d}/missing")
        self.assertEqual(_Sftp.opened, 1)
        with c.sftp(fresh=True), c.sftp():
            pass
        self.assertEqual(_Sftp.opened, 2)
        with self.assertRaises(OSError), c.sftp() as s:
            raise OSError("broken off")
        with c.sftp() as s:                                       # a channel that failed is never reused
            s.stat(f"{d}/f")
        self.assertEqual(_Sftp.opened, 3)


class Practice(unittest.TestCase):
    """Whole runs through the web app's own functions, with the clock wound forward."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d)
        self.app, self.s = server.App(self.d, True), server.Session()
        self.s.cluster = practice.PracticeCluster("me", self.d / "practice").connect("")

    def request(self, path=None, **query):
        return mock.Mock(path_params=path or {}, query_params=query)

    def finish(self, **spec):
        run = runs.submit(self.s.cluster, read(**spec))
        real, base = time.time, time.time()
        for later in (5, 12, 60, 130, 260, 400):
            with mock.patch.object(practice.time, "time", lambda: base + later):
                self.s.cluster.advance()
        self.s.status.clear()
        return run

    def case(self, run, **query):
        return server.get_case(self.app, self.s, self.request({"run": run, "case": 0}, **query), None)

    def csv(self, run):
        return server.results_csv(self.app, self.s, self.request({"run": run}), None).body.decode()

    def folder(self, name, manifest=None):
        d = Path(self.s.cluster.scratch) / name
        (d / "case_0").mkdir(parents=True); (d / "case_1").mkdir()
        if manifest:
            (d / "run.json").write_text(json.dumps(manifest))
        return d

    def listed(self):
        data = runs.fetch(self.s.cluster)
        return {r["id"]: (r["name"], r["where"]) for r in data["runs"]}, data["lost"]

    def rename(self, path, name, kind="folder"):
        return server.rename_file(self.app, self.s, None, {"path": path, "kind": kind, "name": name})

    def test_a_folder_renamed_outside_the_app_stays_listed(self):
        d, c = self.folder("RBV"), self.s.cluster
        before = self.listed()[0]
        self.assertEqual(runs.adopt(c, "RBV"), "RBV")
        d = d.rename(d.with_name("RBV Landing"))
        found, lost = self.listed()
        self.assertEqual(found["RBV"], ("RBV Landing", "RBV Landing"))
        self.assertEqual(lost, [])
        self.assertEqual(runs.adopt(c, "RBV Landing"), "RBV")                # one entry, not two
        self.assertEqual(len(self.listed()[0]), len(before) + 1)
        # Another folder now takes the old name: it must not open the first one's results.
        self.folder("RBV")
        self.assertEqual(runs.adopt(c, "RBV"), "RBV_2")
        self.assertEqual(self.listed()[0]["RBV_2"], ("RBV", "RBV"))

    def test_adding_a_folder_whose_old_shortcut_is_dead(self):
        d, c = self.folder("RBVcruise"), self.s.cluster
        runs.adopt(c, "RBVcruise")
        (d / "run.json").unlink(); d = d.rename(d.with_name("moved"))
        self.assertEqual([x["id"] for x in self.listed()[1]], ["RBVcruise"])
        self.folder("RBVcruise")
        self.assertEqual(runs.adopt(c, "RBVcruise"), "RBVcruise")            # used to fail
        self.assertEqual(self.listed()[1], [])
        d.rename(d.with_name("RBV cruise 2"))
        self.assertEqual(runs.adopt(c, "RBV cruise 2"), "RBV_cruise_2")

    def test_cases_kept_in_a_results_folder(self):
        c, scratch = self.s.cluster, Path(self.s.cluster.scratch)
        self.folder("RBVcruise/Results")
        self.assertEqual(runs.adopt(c, "RBVcruise"), "RBVcruise")            # used to say there were no case folders
        (scratch / "RBVcruise").rename(scratch / "RBV cruise")
        self.assertEqual(self.listed()[0]["RBVcruise"], ("RBV cruise", "RBV cruise/Results"))
        self.assertEqual(runs.adopt(c, "RBV cruise"), "RBVcruise")
        self.folder("Results")                                               # at the top of scratch it's just a name
        self.assertEqual(runs.adopt(c, "Results"), "Results")
        self.assertEqual(self.listed()[0]["Results"][0], "Results")

    def test_rename(self):
        c, scratch = self.s.cluster, Path(self.s.cluster.scratch)
        self.folder("sets/wing"); runs.adopt(c, "sets/wing")
        self.rename("sets", "old sets")                                      # a parent of a listed run
        self.assertEqual(self.listed()[0]["wing"], ("wing", "old sets/wing"))
        self.rename("old sets/wing", "wing-b")
        self.assertEqual(self.listed()[0]["wing"], ("wing-b", "old sets/wing-b"))
        (scratch / "a.sim").write_text("x"); (scratch / "b.sim").write_text("y")
        self.rename("a.sim", "c.sim", "file")
        self.assertEqual((scratch / "c.sim").read_text(), "x")
        for path, name, kind in (("c.sim", "b.sim", "file"), ("c.sim", "../x", "file"), ("c.sim", "", "file"), ("c.sim", ".hidden", "file"),
                                 ("pace_runs", "x", "folder"), ("old sets/wing-b/case_0", "case_9", "folder"),
                                 ("old sets/wing-b/run.json", "x", "file"), ("gone", "x", "file"), ("../practice", "x", "folder")):
            with self.assertRaises(PaceError, msg=(path, name)):
                self.rename(path, name, kind)
        self.assertEqual((scratch / "b.sim").read_text(), "y")

    def test_a_run_in_use_keeps_its_name_and_a_finished_one_can_change(self):
        run = runs.submit(self.s.cluster, read(name="busy"))
        with self.assertRaises(PaceError) as e:
            self.rename(f"pace_runs/{run}", "other")
        self.assertEqual(e.exception.code, "busy")
        run = self.finish(name="done")
        self.rename(f"pace_runs/{run}", "done-again")
        found = self.listed()[0]
        self.assertEqual(found["done-again"][0], "done-again"); self.assertNotIn(run, found)
        with self.assertRaises(PaceError):
            self.rename("pace_runs/done-again", "with space")

    def test_results_folders_and_missing_simulation(self):
        self.folder("one"); self.folder("deep/two"); (Path(self.s.cluster.scratch) / "empty").mkdir()
        runs.adopt(self.s.cluster, "one")
        found = {f["path"]: (f["cases"], f["added"]) for f in server.find_results(self.app, self.s, None, None)["folders"]}
        self.assertEqual(found, {"one": (2, True), "deep/two": (2, False)})
        (Path(self.s.cluster.scratch) / "one" / "run.json").unlink()          # copied back without the app's own file
        self.assertFalse(any(f["added"] for f in server.find_results(self.app, self.s, None, None)["folders"]))
        self.assertEqual(runs.adopt(self.s.cluster, "one"), "one")
        self.assertIn("one", self.listed()[0])
        with self.assertRaises(PaceError) as e:
            runs.submit(self.s.cluster, read(name="x", sim="gone.sim"))
        self.assertIn("gone.sim", e.exception.title)

    def test_kinds(self):
        rbv = dict(kind="rbv", columns=["alpha"], rows=[["0"]], stages=[[10, 300, False], [15, 400, False]])
        for spec, state in ((dict(kind="single", iterations=600), "settled"), (dict(kind="single", name="drift", iterations=600), "moving"), (rbv, "settled")):
            got = self.case(self.finish(**spec))
            self.assertEqual((got["case"]["state"], got["health"]["state"]), ("finished", state), got["health"])
        run = self.finish(kind="single", name="diverge", iterations=600)
        self.assertEqual(len(self.case(run)["case"]["invalid"]), 3)
        self.assertIn("not a number", self.csv(run))
        self.assertEqual(self.case(self.finish(kind="single", name="fail"))["failure"]["title"], "No STAR-CCM+ license was free")

    def test_two_parameter_continuation_fills_the_results_table(self):
        run = self.finish(kind="continuation", beta_start=0, beta_end=3, beta_step=1, outer_name="alpha", outer_start=0, outer_end=5, outer_step=5)
        lines = self.csv(run).splitlines()
        self.assertEqual(lines[0].split(",")[:5], ["case", "status", "alpha", "Beta", "point_status"])
        self.assertEqual(len(lines), 9)

    def test_unchanged_curves_are_not_sent_twice(self):
        run = self.finish(kind="single", iterations=600)
        version = self.case(run)["plots"]["version"]
        self.assertEqual(self.case(run, have=version)["plots"], {"version": version, "same": True})


if __name__ == "__main__":
    unittest.main()
