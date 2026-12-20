"""The web server: who may talk to it, and moving files. Uses the practice PACE."""
import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import quote

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "practice"), str(REPO / "tests")]

import uvicorn  # noqa: E402
import practice_pace  # noqa: E402
from pace_app import server  # noqa: E402
from test_app import free_port  # noqa: E402


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(cls.tmp.name)
        cls.world = practice_pace.World(root / "pace", speed=8)
        pace, cls.port = free_port(), free_port()
        threading.Thread(target=practice_pace.serve, args=(cls.world, pace), daemon=True).start()
        cls.app = server.App(root / "data", pace)
        cls.uvicorn = uvicorn.Server(uvicorn.Config(server.build(cls.app), host="127.0.0.1", port=cls.port, log_level="error"))
        threading.Thread(target=cls.uvicorn.run, daemon=True).start()
        while not cls.uvicorn.started:
            time.sleep(0.02)
        status, headers, _ = cls.ask("GET", f"/?key={cls.app.key}", cookie="")
        cls.cookie = headers["set-cookie"].split(";")[0]
        cls.cookie_flags = headers["set-cookie"].lower()
        assert status == 303
        while cls.ask("POST", "/api/reachable", {})[0] != 200:
            time.sleep(0.1)
        status, _, data = cls.ask("POST", "/api/connect", {"username": "student", "password": "practice", "duo": "123456"})
        assert status == 200, data

    @classmethod
    def tearDownClass(cls):
        cls.uvicorn.should_exit = True

    @classmethod
    def ask(cls, method, path, body=None, cookie=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=60)
        send = {"Cookie": cls.cookie if cookie is None else cookie, "X-Pace": "1", **(headers or {})}
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body)
        connection.request(method, path, data, send)
        response = connection.getresponse()
        raw = response.read()
        try:
            return response.status, dict((k.lower(), v) for k, v in response.getheaders()), json.loads(raw)
        except ValueError:
            return response.status, dict((k.lower(), v) for k, v in response.getheaders()), raw

    def test_other_pages_and_programs_are_turned_away(self):
        self.assertEqual(self.ask("GET", "/", cookie="")[0], 403)
        self.assertEqual(self.ask("GET", "/?key=wrong", cookie="")[0], 403)
        self.assertEqual(self.ask("GET", "/api/runs", cookie="")[0], 403)
        self.assertEqual(self.ask("GET", "/api/runs", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.ask("POST", "/api/disconnect", {}, headers={"X-Pace": "no"})[0], 403)
        self.assertIn("httponly", self.cookie_flags)
        self.assertIn("samesite=strict", self.cookie_flags)

    def test_password_is_never_written_down(self):
        saved = "".join(p.read_text(errors="replace") for p in self.app.data.glob("*") if p.is_file())
        self.assertIn("student", saved)
        self.assertNotIn("practice,", saved)
        self.assertNotIn("123456", saved)

    def test_upload_download_replace_and_delete(self):
        content = bytes(range(256)) * 9000
        status, _, data = self.ask("POST", "/api/upload?name=" + quote("../we ird;$(x).sim"), content)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["path"].startswith("pace_sims/"))
        self.assertNotRegex(data["name"], r"[;$/\\]")
        path = quote(data["path"])
        self.assertEqual(self.ask("GET", f"/api/download?path={path}")[2], content)
        again = self.ask("POST", "/api/upload?name=" + quote(data["name"]), b"new")
        self.assertEqual((again[0], again[2]["code"]), (400, "exists"))
        self.assertEqual(self.ask("POST", "/api/upload?replace=1&name=" + quote(data["name"]), b"new")[0], 200)
        self.assertEqual(self.ask("GET", f"/api/download?path={path}")[2], b"new")
        self.assertIn(data["path"], [s["path"] for s in self.ask("GET", "/api/sims")[2]["sims"]])
        self.assertEqual(self.ask("POST", "/api/files/delete", {"path": data["path"]})[0], 200)
        self.assertEqual(self.ask("GET", f"/api/download?path={path}")[0], 400)
        self.assertFalse(list((self.world.scratch / "pace_sims").glob("*.uploading")))

    def test_saved_cases_are_remembered_while_the_folder_exists(self):
        folder = self.app.data / "somewhere"
        (folder / "case_2").mkdir(parents=True)
        self.assertEqual(self.app.saved_cases("run-x", {"2": str(folder), "3": str(folder)}), {"2": str(folder)})
        (folder / "case_2").rmdir()
        self.assertEqual(self.app.saved_cases("run-x"), {})

    def test_nothing_outside_scratch_can_be_touched(self):
        for path in ("../home/.bash_profile", "..", "pace_sims/../../slurm"):
            self.assertEqual(self.ask("GET", "/api/files?path=" + quote(path))[2].get("code"), "bad_path")
            self.assertEqual(self.ask("POST", "/api/files/delete", {"path": path})[0], 400)
        self.assertEqual(self.ask("POST", "/api/files/delete", {"path": ""})[0], 400)
        self.assertEqual(self.ask("GET", "/api/runs/..%2f..%2fhome")[0] in (400, 404), True)

    def test_paid_queue_needs_a_yes(self):
        (self.world.scratch / "pace_sims").mkdir(exist_ok=True)
        (self.world.scratch / "pace_sims" / "a.sim").write_bytes(b"\0" * 300_000)
        spec = {"name": "Paid", "sim": "pace_sims/a.sim", "email": "a@b.co", "queue": "inferno"}
        status, _, data = self.ask("POST", "/api/runs", spec)
        self.assertEqual((status, data["code"]), (400, "paid"))
        self.assertNotIn("Paid", [r["name"] for r in self.ask("GET", "/api/runs?fresh=1")[2]["runs"]])

    def test_a_test_case_remembers_the_whole_table(self):
        (self.world.scratch / "pace_sims").mkdir(exist_ok=True)
        (self.world.scratch / "pace_sims" / "b.sim").write_bytes(b"\0" * 300_000)
        spec = {"name": "Try one", "sim": "pace_sims/b.sim", "email": "a@b.co", "kind": "sweep", "columns": ["alpha"], "rows": [["0"]],
                "planned": [["0"], ["4"], ["8"]], "iterations": 50}
        status, _, data = self.ask("POST", "/api/runs", spec)
        self.assertEqual(status, 200, data)
        run = self.ask("GET", f"/api/runs/{data['run']}")[2]
        self.assertEqual((len(run["cases"]), run["spec"]["planned"]), (1, spec["planned"]))
        self.ask("POST", f"/api/runs/{data['run']}/stop", {})


if __name__ == "__main__":
    unittest.main()
