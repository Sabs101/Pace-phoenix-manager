"""A pretend PACE that runs on this computer, for testing the app without the real one.

It is a real SSH and SFTP server with a small stand-in for Slurm and STAR-CCM+.
The app's own job scripts run unchanged; only the solver is faked. It needs Git
Bash on Windows, or any bash on Mac and Linux.

    python practice/practice_pace.py          then start the app with --practice

Sign in with any username and the password: practice
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import paramiko

HERE = Path(__file__).resolve().parent
PASSWORD = "practice"


def find_bash():
    if os.name != "nt":
        return shutil.which("bash")
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", ""), os.environ.get("LOCALAPPDATA", "") + "/Programs"):
        p = Path(base) / "Git/bin/bash.exe"
        if p.is_file():
            return str(p)
    git = shutil.which("git")
    p = Path(git).resolve().parents[1] / "bin/bash.exe" if git else None
    if p and p.is_file():
        return str(p)
    raise SystemExit("Git Bash is needed for the practice PACE. Install Git for Windows first.")


def posix(path):
    """C:\\x\\y -> /c/x/y, the way Git Bash writes it."""
    p = Path(path).resolve().as_posix()
    return f"/{p[0].lower()}{p[2:]}" if os.name == "nt" else p


def native(path):
    if os.name == "nt" and len(path) > 2 and path[0] == "/" and path[2:3] in ("/", ""):
        return f"{path[1].upper()}:{path[2:] or '/'}"
    return path


class World:
    """The pretend cluster's folders, and the jobs in its queue."""

    def __init__(self, root, speed=1.0, slots=3):
        self.root = Path(root).resolve()
        self.bash, self.speed, self.slots = find_bash(), speed, slots
        self.scratch, self.home = self.root / "scratch", self.root / "home"
        self.jobs, self.bin = self.root / "slurm", self.root / "bin"
        for d in (self.scratch, self.home, self.jobs, self.bin):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.processes = {}
        for tool in ("sbatch", "squeue", "sacct", "scancel", "scontrol", "srun", "starccm+", "python3", "flock"):
            body = "exit 0" if tool == "flock" else f'exec "{posix(sys.executable)}" "{Path(HERE / "fake_tools.py").as_posix()}" {tool} "$@"'
            (self.bin / tool).write_text(f"#!/bin/bash\n{body}\n", newline="\n")
            os.chmod(self.bin / tool, 0o755)
        (self.home / ".bash_profile").write_text(f'. "{posix(HERE / "shell_setup.sh")}"\n', newline="\n")
        threading.Thread(target=self._schedule, daemon=True).start()

    def env(self, user, extra=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("SLURM_")}
        e.update(USER=user, HOME=posix(self.home), PACE_PRACTICE=str(self.root), PRACTICE_SPEED=str(self.speed),
                 PRACTICE_BIN=posix(self.bin), PYTHONIOENCODING="utf-8", PYTHONUTF8="1", MSYS="winsymlinks:lnk", MSYS_NO_PATHCONV="1",
                 BASH_ENV=posix(HERE / "shell_setup.sh"))
        e.update(extra or {})
        return e

    def command(self, user, text):
        # Run it the way PACE would, with the pretend tools first on the PATH.
        return subprocess.Popen([self.bash, "-c", f'. "{posix(HERE / "shell_setup.sh")}"; {text}'], env=self.env(user), cwd=self.home,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # ---- the pretend Slurm ------------------------------------------------
    def load(self):
        found = []
        for p in self.jobs.glob("*.json"):
            try:
                found.append((p, json.loads(p.read_text(encoding="utf-8"))))
            except (ValueError, OSError):
                pass                                            # being written right now
        return sorted(found, key=lambda x: (x[1]["array"], x[1]["task"]))

    def save(self, path, job):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job), encoding="utf-8")
        os.replace(tmp, path)

    def _schedule(self):
        while True:
            try:
                with self.lock:
                    self._tick()
            except Exception as exc:
                print("scheduler:", repr(exc), file=sys.stderr, flush=True)
            time.sleep(0.25)

    def _tick(self):
        jobs = self.load()
        by_id = {f"{j['array']}_{j['task']}": j for _, j in jobs}
        running = [j for _, j in jobs if j["state"] == "RUNNING" and not j["tiny"]]
        for path, job in jobs:
            key = f"{job['array']}_{job['task']}"
            if job["state"] == "RUNNING":
                process = self.processes.get(key)
                code = process.poll() if process else 1
                order = self.jobs / f"{key}.order"              # written by scancel, or by a test to interrupt a job
                if order.exists() and not job.get("ending"):
                    job["ending"] = order.read_text().strip() or "CANCELLED"
                    self._terminate(key)
                elif code is None and time.time() - job["started"] > job["limit"]:
                    job["ending"] = job.get("ending") or "TIMEOUT"
                    self._terminate(key)
                if code is not None:
                    job["state"] = job.pop("ending", None) or ("COMPLETED" if code == 0 else "FAILED")
                    job["ended"] = time.time()
                    order.unlink(missing_ok=True)
                self.save(path, job)
            elif job["state"] == "PENDING":
                if (self.jobs / f"{key}.order").exists():
                    job.update(state="CANCELLED", ended=time.time())
                    (self.jobs / f"{key}.order").unlink()
                    self.save(path, job)
                    continue
                parent = by_id.get(job["after"]) if job["after"] else None
                if job["after"] and (parent is None or parent["state"] in ("PENDING", "RUNNING")):
                    continue
                same = sum(1 for _, j in jobs if j["array"] == job["array"] and j["state"] == "RUNNING")
                if not job["tiny"] and (len(running) >= self.slots or same >= job["at_once"] or time.time() - job["submitted"] < 1.5 / self.speed):
                    continue
                self._launch(key, job)
                if not job["tiny"]:
                    running.append(job)
                self.save(path, job)

    def _launch(self, key, job):
        out = Path(native(job["folder"])) / job["output"].replace("%A", str(job["array"])).replace("%a", str(job["task"]))
        out.parent.mkdir(parents=True, exist_ok=True)
        env = self.env(job["user"], {"SLURM_SUBMIT_DIR": job["folder"], "SLURM_JOB_ID": str(job["id"]), "SLURM_ARRAY_JOB_ID": str(job["array"]),
                                     "SLURM_ARRAY_TASK_ID": str(job["task"]), "SLURM_NTASKS": "24", "SLURM_JOB_NODELIST": "practice-1",
                                     "TMPDIR": posix(self.root)})
        pid = posix(self.jobs / f"{key}.pid")
        script = posix(self.jobs / job["script"])
        args = " ".join("'" + a + "'" for a in job["args"])
        with open(out, "ab") as f:
            self.processes[key] = subprocess.Popen(
                [self.bash, "-c", f'. "{posix(HERE / "shell_setup.sh")}"; echo $$ > "{pid}"; cd "{job["folder"]}"; exec bash "{script}" {args}'],
                env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        job.update(state="RUNNING", started=time.time())

    def _terminate(self, key):
        pid = self.jobs / f"{key}.pid"
        if pid.exists():
            subprocess.run([self.bash, "-c", f"kill -TERM {pid.read_text().strip()}"], capture_output=True)


class Server(paramiko.ServerInterface):
    def __init__(self, world):
        self.world, self.user = world, ""

    def check_auth_password(self, username, password):
        base, _, factor = password.rpartition(",")
        if base == PASSWORD and factor and factor != "000000":
            self.user = username
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command):
        threading.Thread(target=self._run, args=(channel, command.decode("utf-8")), daemon=True).start()
        return True

    def _run(self, channel, command):
        process = self.world.command(self.user, command)

        def pump(stream, send):
            for block in iter(lambda: stream.read1(32768), b""):
                try:
                    send(block)
                except OSError:
                    break
        errors = threading.Thread(target=pump, args=(process.stderr, channel.sendall_stderr), daemon=True)
        errors.start()
        pump(process.stdout, channel.sendall)
        errors.join()
        try:
            channel.send_exit_status(process.wait())
            channel.close()
        except (OSError, EOFError):
            pass


class Handle(paramiko.SFTPHandle):
    def stat(self):
        return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))


class Files(paramiko.SFTPServerInterface):
    def _do(self, action):
        try:
            result = action()
            return paramiko.SFTP_OK if result is None else result
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    def list_folder(self, path):
        def work():
            out = []
            for entry in os.scandir(native(path)):
                try:
                    a = paramiko.SFTPAttributes.from_stat(entry.stat())
                except OSError:
                    continue
                a.filename = entry.name
                out.append(a)
            return out
        return self._do(work)

    def stat(self, path):
        return self._do(lambda: paramiko.SFTPAttributes.from_stat(os.stat(native(path))))

    lstat = stat

    def open(self, path, flags, attr):
        def work():
            mode = ("r+b" if flags & os.O_WRONLY or flags & os.O_RDWR else "rb")
            if flags & os.O_CREAT and (flags & os.O_TRUNC or not os.path.exists(native(path))):
                mode = "w+b"
            f = open(native(path), mode)
            handle = Handle(flags)
            handle.filename, handle.readfile, handle.writefile = path, f, f
            return handle
        return self._do(work)

    def remove(self, path):
        return self._do(lambda: os.remove(native(path)))

    def rename(self, old, new):
        return self._do(lambda: os.replace(native(old), native(new)))

    posix_rename = rename

    def mkdir(self, path, attr):
        return self._do(lambda: os.mkdir(native(path)))

    def rmdir(self, path):
        return self._do(lambda: os.rmdir(native(path)))

    def symlink(self, target, path):
        def work():
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(native(target).replace("/", "\\"), native(path).replace("/", "\\"))
            else:
                os.symlink(target, path)
        return self._do(work)

    def canonicalize(self, path):
        return os.path.normpath(path).replace("\\", "/")


def serve(world, port):
    key_file = world.root / "host_key"
    if not key_file.exists():
        paramiko.RSAKey.generate(2048).write_private_key_file(str(key_file))
    key = paramiko.RSAKey(filename=str(key_file))
    listener = socket.socket()
    if os.name != "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", port))
    listener.listen(20)
    print(f"Practice PACE is ready on port {listener.getsockname()[1]}. Password: {PASSWORD}", flush=True)
    while True:
        connection, _ = listener.accept()
        transport = paramiko.Transport(connection)
        transport.add_server_key(key)
        transport.set_subsystem_handler("sftp", paramiko.SFTPServer, Files)
        try:
            transport.start_server(server=Server(world))
        except (paramiko.SSHException, EOFError, OSError):
            pass                                                # a reachability check connects and hangs up


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, default=2222)
    parser.add_argument("--folder", default=str(Path.home() / ".pace-app" / "practice"))
    parser.add_argument("--speed", type=float, default=1.0, help="10 runs the pretend solver ten times faster")
    options = parser.parse_args()
    serve(World(options.folder, options.speed), options.port)
