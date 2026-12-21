"""End-to-end tests against the practice PACE. No real cluster, no password.

    python -m unittest discover tests -v
"""
import json
import shlex
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "practice")]

import practice_pace  # noqa: E402
from pace_app import engine, failures, runs, transfers  # noqa: E402
from pace_app.cluster import Cluster, PaceError  # noqa: E402

EMAIL = {"email": "student@example.edu"}


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PracticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name)
        cls.world = practice_pace.World(cls.root / "pace", speed=8, slots=4)
        cls.port = free_port()
        threading.Thread(target=practice_pace.serve, args=(cls.world, cls.port), daemon=True).start()
        sims = cls.world.scratch / "pace_sims"
        sims.mkdir(parents=True)
        for name in ("kestrel.sim", "has space.sim", "fail-mesh.sim", "fail-license.sim", "fail-diverge.sim", "capital-alpha.sim"):
            (sims / name).write_bytes(b"\0" * 300_000)
        cls.cluster = cls.sign_in()

    @classmethod
    def sign_in(cls, password="practice"):
        deadline = time.monotonic() + 10
        while True:
            c = Cluster("student", "127.0.0.1", cls.port, cls.root / "known_hosts")
            try:
                return c.connect(password)
            except PaceError as exc:
                if exc.code != "unreachable" or time.monotonic() > deadline:
                    raise

    def spec(self, **changes):
        return runs.read_spec({"name": "Test run", "sim": "pace_sims/kestrel.sim", "iterations": 200, **EMAIL, **changes})

    def one(self, run_id):
        found = runs.fetch(self.cluster, run_id)["runs"]
        self.assertEqual(len(found), 1)
        return found[0]

    def wait(self, run_id, states, seconds=60, during=None):
        deadline, seen = time.monotonic() + seconds, []
        while time.monotonic() < deadline:
            run = self.one(run_id)
            if not seen or seen[-1] != run["label"]:
                seen.append(run["label"])
            if during:
                during(run)
            if run["state"] in states:
                return run, seen
            time.sleep(0.3)
        log = "\n".join(p.name + ":\n" + p.read_text(errors="replace")[-1500:] for p in self.folder(run_id).glob("case_0/*.out"))
        self.fail(f"never reached {states}; saw {seen}\n{log}")

    def quiet(self, run_id, seconds=40):
        """Wait until nothing from this run is queued or running, recovery jobs included."""
        deadline = time.monotonic() + seconds
        while any(Path(j["folder"]).name == run_id and j["state"] in ("PENDING", "RUNNING") for _, j in self.world.load()):
            self.assertLess(time.monotonic(), deadline, "jobs never settled")
            time.sleep(0.2)

    def folder(self, run_id):
        return self.world.scratch / "pace_runs" / run_id

    # ---- signing in
    def test_wrong_password_and_unreachable_are_told_apart(self):
        with self.assertRaises(PaceError) as caught:
            self.sign_in("wrong")
        self.assertEqual(caught.exception.code, "auth")
        with self.assertRaises(PaceError) as caught:
            self.sign_in("practice,1")                         # the old app's habit: Duo part typed into the password
        self.assertEqual(caught.exception.code, "auth")
        self.assertIn("leave that off", caught.exception.help)
        with self.assertRaises(PaceError) as caught:
            Cluster("student", "127.0.0.1", free_port(), self.root / "known_hosts").connect("practice")
        self.assertEqual(caught.exception.code, "unreachable")
        self.assertIn("VPN", caught.exception.help)

    def test_missing_home_folder_is_explained(self):
        c = Cluster("student", "127.0.0.1", self.port, self.root / "known_hosts")
        c.run = lambda command: ("no home: /storage/home/hcodaman1/student\n\n", "", 0)   # what PACE gives a half-made account
        with self.assertRaises(PaceError) as caught:
            c._find_scratch()
        self.assertEqual(caught.exception.title, "Your PACE account isn't fully set up yet")
        self.assertIn("pace-support@oit.gatech.edu", caught.exception.help)
        c.run = lambda command: ("\n", "", 0)                                                # home exists, scratch doesn't
        with self.assertRaises(PaceError) as caught:
            c._find_scratch()
        self.assertEqual(caught.exception.title, "Couldn't find your scratch folder on PACE")

    def test_a_changed_server_identity_is_refused(self):
        import paramiko
        other = self.root / "other_hosts"
        keys = paramiko.HostKeys()
        keys.add(f"[127.0.0.1]:{self.port}", "ssh-rsa", paramiko.RSAKey.generate(2048))
        keys.save(str(other))
        c = Cluster("student", "127.0.0.1", self.port, other)
        with self.assertRaises(PaceError) as caught:
            c.connect("practice")
        self.assertEqual(caught.exception.code, "host_changed")
        c.forget_identity()
        c.connect("practice").close()

    def test_paths_cannot_leave_scratch(self):
        with self.assertRaises(PaceError):
            self.cluster.path("../../etc/passwd")

    # ---- one simulation
    def test_single_run_finishes_and_saves(self):
        run_id = runs.submit(self.cluster, self.spec(name="Kestrel alpha 12", sim="pace_sims/has space.sim"))
        progress = []
        run, seen = self.wait(run_id, ("finished", "failed"), during=lambda r: progress.append((r["progress"], r["minutes_left"])))
        self.assertEqual(run["state"], "finished", seen)
        log = next((self.folder(run_id) / "case_0").glob("starccm_*.log")).read_text()
        self.assertLess(log.index("[pace] stage meshing"), log.index("[pace] stage solving"))
        self.assertLess(log.index("[pace] stage solving"), log.index("[pace] stage saving"))
        self.assertTrue(any(0 < p < 1 for p, _ in progress), seen)
        self.assertEqual([f["name"] for f in run["cases"][0]["results"]], ["case0_solved.sim"])

        with self.cluster.sftp() as sftp:
            remote = self.cluster.path(f"pace_runs/{run_id}")
            files = transfers.wanted_files(sftp, remote, [0], ["solved", "plots", "numbers", "logs"])
            logs = [a for a in sftp.listdir_attr(remote + "/case_0") if a.filename.startswith("starccm_")]
            history = engine.update_case_history(sftp, remote + "/case_0", logs, None)
        self.assertEqual((history["df"].index[0], history["df"].index[-1]), (1, 200))
        self.assertIn("Continuity", history["df"].columns)

        # a save that stopped part way carries on from what it has
        target = self.root / "laptop" / "Kestrel alpha 12"
        solved = next(f for f in files if f[1].endswith("_solved.sim"))
        part = target / (solved[1] + ".part")
        part.parent.mkdir(parents=True)
        original = (self.folder(run_id) / "case_0/case0_solved.sim").read_bytes()
        part.write_bytes(original[:3_000_000])
        t = transfers.Transfer(self.cluster, "x", files, target).start()
        t.thread.join(60)
        self.assertEqual((t.state, t.done, t.error), ("finished", t.total, ""))
        self.assertLess(t._fresh, t.total - 2_900_000)
        self.assertEqual((target / solved[1]).read_bytes(), original)
        self.assertFalse(part.exists())
        self.assertNotIn("userParams.csv", [f[1] for f in files])

    def test_mesh_only(self):
        run_id = runs.submit(self.cluster, self.spec(kind="mesh"))
        run, _ = self.wait(run_id, ("finished", "failed"))
        self.assertEqual([f["name"] for f in run["cases"][0]["results"]], ["case0_meshed.sim"])

    def test_interrupted_run_continues_by_itself(self):
        run_id = runs.submit(self.cluster, self.spec(iterations=900))
        case = self.folder(run_id) / "case_0"
        interrupted = []

        def interrupt(run):
            it = run["cases"][0].get("iteration") or 0
            if not interrupted and it > 250:
                job = run["cases"][0]["job"]["id"]
                (self.world.jobs / f"{job}.order").write_text("PREEMPTED")
                interrupted.append(it)
        run, seen = self.wait(run_id, ("finished", "failed"), 90, interrupt)
        self.assertEqual(run["state"], "finished", seen)
        self.assertTrue(interrupted)
        self.assertEqual(run["cases"][0]["restarts"], 1)
        self.assertEqual(len(list(case.glob("starccm_*.log"))), 2)
        second = max(case.glob("starccm_*.log"), key=lambda p: p.stat().st_mtime).read_text()
        self.assertIn("resuming from the last checkpoint", second)
        self.assertNotIn("Executing Mesh", second)

    def test_stopped_run_stays_stopped_until_started_again(self):
        run_id = runs.submit(self.cluster, self.spec(iterations=900))
        self.wait(run_id, ("solving",))
        runs.stop(self.cluster, run_id)
        self.wait(run_id, ("stopped",))
        self.quiet(run_id)                                      # the recovery job has had its say
        self.assertEqual(self.one(run_id)["state"], "stopped")
        runs.restart(self.cluster, run_id, [0], {"hours": 5})
        self.assertIn("--time=5:00:00", (self.folder(run_id) / "run.sbatch").read_text())
        run, seen = self.wait(run_id, ("finished", "failed"), 90)
        self.assertEqual(run["state"], "finished", seen)

    def test_two_runs_never_share_scripts(self):
        a = runs.submit(self.cluster, self.spec(name="First", iterations=120))
        b = runs.submit(self.cluster, self.spec(name="Second", iterations=160, cfl="ramp"))
        for run_id, want in ((a, "iterations=120"), (b, "iterations=160")):
            self.assertIn(want, (self.folder(run_id) / "case_0/pace_case.properties").read_text())
        self.assertFalse((self.folder(a) / "SolverControls.java").exists())
        self.assertFalse(list(self.world.scratch.glob("*.java")))
        self.wait(a, ("finished",)), self.wait(b, ("finished",))

    def test_a_run_can_go_in_a_chosen_folder(self):
        run_id = runs.submit(self.cluster, self.spec(name="Flap sweep", folder="Wing/flaps", iterations=60))
        real = self.world.scratch / "Wing" / "flaps" / run_id
        self.assertTrue(run_id.startswith("Flap_sweep"))
        self.assertTrue((real / "run.json").exists())
        self.assertTrue((self.folder(run_id) / "run.json").exists())       # listed with the other runs
        self.assertEqual(self.one(run_id)["where"], f"Wing/flaps/{run_id}")
        self.assertEqual(self.wait(run_id, ("finished", "failed"))[0]["state"], "finished")
        again = runs.submit(self.cluster, self.spec(name="Flap sweep", folder="Wing/flaps", iterations=60))
        self.assertNotEqual(again, run_id)                                   # a second run never reuses the folder
        self.wait(again, ("finished", "failed"))
        for bad in ("../elsewhere", "Wing/../..", "a b"):
            with self.assertRaises(PaceError) as caught:
                self.spec(folder=bad)
            self.assertEqual(caught.exception.detail, "folder")

    def test_jobs_started_elsewhere_are_listed(self):
        old = self.world.scratch / "OldWing"
        (old / "case_0").mkdir(parents=True, exist_ok=True)
        (old / "job.sh").write_text("#!/bin/bash\n#SBATCH --account=paceship-rbp\n#SBATCH --job-name=oldWing\n#SBATCH --qos=embers\n"
                                    "#SBATCH --time=1:00:00\nsleep 30\n", encoding="utf-8", newline="\n")
        _, err, status = self.cluster.run(f"cd {shlex.quote(self.cluster.path('OldWing'))} && sbatch job.sh")
        self.assertEqual(status, 0, err)
        try:
            group = next(g for g in runs.fetch(self.cluster)["others"] if g["where"] == "OldWing")
            self.assertEqual(group["add"], "OldWing")
            self.assertEqual(group["jobs"][0]["name"], "oldWing")
            runs.adopt(self.cluster, group["add"])
            self.assertFalse(any(g["where"] == "OldWing" for g in runs.fetch(self.cluster)["others"]))
        finally:
            self.cluster.run("ids=$(squeue -h -u \"$USER\" -o '%i|%j' | awk -F'|' '$2==\"oldWing\" {print $1}'); [ -z \"$ids\" ] || scancel $ids")

    # ---- sweeps and the advanced kinds
    def test_sweep_gives_each_case_its_own_row(self):
        run_id = runs.submit(self.cluster, self.spec(kind="sweep", columns=["ID", "alpha", "beta"], rows=[[0, 0, 0], [1, 4, 0], [2, 8, -7]], at_once=2))
        run, seen = self.wait(run_id, ("finished", "failed"), 90)
        self.assertEqual(run["counts"], {"total": 3, "finished": 3, "failed": 0}, seen)
        self.assertEqual((self.folder(run_id) / "case_2/userParams.csv").read_text(), "ID,alpha,beta\n2,8,-7\n")

    def test_rbv_and_continuation_still_run(self):
        rbv = runs.submit(self.cluster, self.spec(kind="rbv", columns=["alpha", "beta"], rows=[["0", "0"]], stages=[[10, 100, False], [15, 60, True]]))
        beta = runs.submit(self.cluster, self.spec(kind="continuation", beta_start=0, beta_end=4, beta_step=2))
        self.assertIn("STAGE_ITERS = {100, 60}", (self.folder(rbv) / "run.java").read_text().replace("   ", " ").replace("  ", " "))
        self.assertNotIn("SolverControls", (self.folder(rbv) / "mainScript.java").read_text())
        self.assertEqual(self.wait(rbv, ("finished", "failed"))[0]["state"], "finished")
        # the continuation script insists on a real, converged sim (over 10 MB) before it starts
        run, _ = self.wait(beta, ("finished", "failed"))
        self.assertEqual(run["state"], "failed")
        self.assertIn("no mesh/solution", next((self.folder(beta) / "case_0").glob("slurm-*.out")).read_text())

    def test_rbv_can_set_the_cfl(self):
        files, _, _ = runs.build_files(self.spec(kind="rbv", columns=["alpha"], rows=[["0"]], cfl="fixed", cfl_value=20))
        self.assertIn('play("SolverControls.java")', files["mainScript.java"])
        self.assertIn("CFL = 20.0;", files["SolverControls.java"])
        self.assertIn("RAMP = false;", files["SolverControls.java"])
        files, _, _ = runs.build_files(self.spec(kind="rbv", columns=["alpha"], rows=[["0"]], cfl="ramp", cfl_value=50, cfl_ramp=300))
        self.assertIn("RAMP_ITERATIONS = 300;", files["SolverControls.java"])

    # ---- when things go wrong
    def test_failures_are_explained(self):
        for sim, words in (("fail-mesh", "isn't in the .sim"), ("fail-license", "license"), ("fail-diverge", "unstable")):
            run_id = runs.submit(self.cluster, self.spec(sim=f"pace_sims/{sim}.sim"))
            run, _ = self.wait(run_id, ("failed", "finished"))
            self.assertEqual(run["state"], "failed")
            log = "\n".join(p.read_text() for p in (self.folder(run_id) / "case_0").glob("starccm_*.log"))
            self.assertIn(words, failures.explain(log)["title"])

    def test_a_wrong_column_name_stops_the_case_before_it_solves(self):
        run_id = runs.submit(self.cluster, self.spec(kind="sweep", sim="pace_sims/capital-alpha.sim", columns=["alpha"], rows=[[4]]))
        run, seen = self.wait(run_id, ("failed", "finished"))
        self.assertEqual(run["state"], "failed", seen)
        log = "".join(p.read_text() for p in (self.folder(run_id) / "case_0").glob("starccm_*.log"))
        self.assertNotIn("Executing Mesh", log)
        told = failures.explain(log)
        self.assertEqual((told["title"], told["fix"]), ("A column in your case table isn't in the .sim", "settings"))
        self.assertIn("'alpha'", told["line"])
        self.assertIn("alpha", next(i["title"] for i in runs.check(self.cluster, self.spec(kind="sweep", columns=["alpha"], rows=[[4]])) if "names" in i["title"]))

    def test_start_again_can_change_cores_and_memory(self):
        run_id = runs.submit(self.cluster, self.spec(sim="pace_sims/fail-mesh.sim"))
        self.wait(run_id, ("failed",))
        runs.restart(self.cluster, run_id, [0], {"cores": 12, "memory": 15000})
        script = (self.folder(run_id) / "run.sbatch").read_text()
        self.assertIn("--ntasks-per-node=12\n", script)
        self.assertIn("--mem-per-cpu=15000M\n", script)
        self.quiet(run_id)

    def test_a_refused_job_leaves_nothing_behind(self):
        before = {p.name for p in (self.world.scratch / "pace_runs").glob("*")} if (self.world.scratch / "pace_runs").exists() else set()
        with self.assertRaises(PaceError) as caught:
            runs.submit(self.cluster, self.spec(account="someone-else"))
        self.assertIn("account", caught.exception.help)
        self.assertEqual({p.name for p in (self.world.scratch / "pace_runs").glob("*")}, before)
        self.assertEqual([p for p in (self.world.scratch / "pace_runs").glob("*/run.json.new")], [])

    def test_checks_catch_problems_first(self):
        titles = lambda **c: {i["state"]: i["title"] for i in runs.check(self.cluster, self.spec(**c))}
        self.assertIn("isn't on PACE", titles(sim="pace_sims/nope.sim")["stop"])
        self.assertIn("288 GB", titles(memory=12000)["warn"])
        self.assertIn("accept", titles(hours=20)["stop"])
        self.assertNotIn("stop", titles())


class SettingsTests(unittest.TestCase):
    def test_plain_messages_for_bad_settings(self):
        good = {"name": "A", "sim": "a.sim", **EMAIL}
        for change, field in (({"name": " "}, "name"), ({"sim": "a.txt"}, "sim"), ({"iterations": "lots"}, "iterations"), ({"email": "me"}, "email"),
                              ({"account": "x; rm -rf /"}, "account"), ({"kind": "sweep", "columns": ["alpha"], "rows": [["abc"]]}, "rows")):
            with self.assertRaises(PaceError) as caught:
                runs.read_spec({**good, **change})
            self.assertEqual((caught.exception.code, caught.exception.detail), ("field", field))

    def test_defaults_fit_a_standard_node(self):
        self.assertLessEqual(runs.DEFAULTS["cores"] * runs.DEFAULTS["memory"], runs.NODE_MEMORY_MB)
        self.assertEqual(runs.DEFAULTS["queue"], "embers")

    def test_healthy_log_lines_are_not_blamed(self):
        healthy = 'Cannot evaluate expression "(${charlength})" on ReynoldsN\n   error: Server Error\nSaving solved sim'
        self.assertFalse(failures.explain(healthy)["known"])

    def test_each_stage_has_a_plain_label(self):
        run, job = {"kind": "single", "created": 0}, {"id": "1_0", "state": "RUNNING", "live": True}
        label = lambda **case: runs.describe({"job": job, **case}, run, 1e6)["label"]
        self.assertEqual([label(), label(stage="meshing"), label(stage="solving", iteration=5, iterations=10), label(stage="saving")],
                         ["Starting", "Meshing", "Solving", "Saving"])
        waiting = {**job, "state": "PENDING"}
        self.assertEqual(label(job=waiting), "Waiting for a computer")
        self.assertEqual(label(job=waiting, stage="solving", restarts=1), "Interrupted, waiting to continue")
        self.assertEqual(label(job={**job, "state": "TIMEOUT", "live": False}, stage="solving", watched=True), "Time limit reached, restarting")
        self.assertEqual(label(job={**job, "state": "FAILED", "live": False}, stage="meshing"), "Failed while meshing")

    def test_time_left(self):
        case = {"iteration": 600, "iterations": 1000, "from": 200, "stage_at": 0, "log_at": 4000}
        self.assertEqual(runs.minutes_left(case), 67)

    def test_presets_are_valid(self):
        for path in (REPO / "presets").glob("*.json"):
            spec = json.loads(path.read_text(encoding="utf-8"))["spec"]
            table = {"columns": ["alpha"], "rows": [["0"]]} if not spec.get("rows") else {}
            runs.read_spec({**table, **spec, "name": path.stem, "sim": "a.sim", **EMAIL})


if __name__ == "__main__":
    unittest.main()
