"""Delete one confirmed item on PACE scratch. Runs on the cluster via python3 -c.

Never follow a link for deletion. Refuse active Slurm work directories and
fail closed if the queue cannot be checked. This file uses only stdlib.
"""
import json
import os
import shutil
import stat
import subprocess
import sys


def refuse(title, help="", code="bad_path"):
    raise ValueError(json.dumps({"title": title, "help": help, "code": code}))


def within(path, parent):
    try:
        return os.path.commonpath([path, parent]) == parent
    except ValueError:
        return False


def remove(root, requested, expected):
    root = os.path.realpath(root)
    # Resolve only the parent: deleting a symlink unlinks it, not its target.
    parent = os.path.realpath(os.path.dirname(requested))
    path = os.path.join(parent, os.path.basename(requested))
    if not within(path, root) or path == root:
        refuse("That item is outside your scratch folder")
    if path in [os.path.join(root, name) for name in ("pace_runs", "pace_sims")]:
        refuse("This top-level Pace folder is protected", "Open it and delete individual items instead.")
    try:
        initial = os.lstat(path)
        mode = initial.st_mode
    except FileNotFoundError:
        refuse("That item no longer exists", "Refresh the file list.", "missing")
    kind = "link" if stat.S_ISLNK(mode) else "folder" if stat.S_ISDIR(mode) else "file"
    if expected != kind:
        refuse("The selected item has changed", "Refresh the file list and confirm again.", "changed")

    # Query the live queue directly, including pending jobs, jobs from other
    # apps, and the recovery watcher. Do not rely on cached dashboard states.
    try:
        user = os.environ.get("USER") or subprocess.check_output(["id", "-un"]).decode().strip()
        q = subprocess.run(["squeue", "-h", "-r", "-u", user, "-o", "%i|%Z"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if q.returncode != 0:
            raise OSError("squeue failed")
        for line in q.stdout.decode("utf-8", "replace").splitlines():
            if not line.strip():
                continue
            job, sep, workdir = line.partition("|")
            if not sep or not os.path.isabs(workdir):
                raise OSError("unknown work directory")
            workdir = os.path.realpath(workdir)
            target = os.path.realpath(path)
            if (within(path, workdir) or within(workdir, path) or
                    within(target, workdir) or within(workdir, target)):
                refuse("A running or queued job uses this location",
                       "Stop the job or wait for it and any recovery jobs to finish, then try again.", "busy")
    except (OSError, subprocess.SubprocessError):
        refuse("Couldn't verify that the folder is idle", "PACE's queue must be reachable before deleting. Try again.", "busy")

    # rmtree on POSIX unlinks descendant symlinks instead of following them.
    # Refuse a folder delete if its identity changed between check and delete.
    current = os.lstat(path)
    if (current.st_dev, current.st_ino, stat.S_IFMT(current.st_mode)) != (initial.st_dev, initial.st_ino, stat.S_IFMT(mode)):
        refuse("The selected item has changed", "Refresh and confirm again.", "changed")
    if kind == "folder":
        # An in-progress upload would otherwise lose its destination mid-copy.
        for here, dirs, files in os.walk(path, followlinks=False):
            if any(name.endswith(".uploading") for name in files):
                refuse("This folder contains an unfinished upload",
                       "Wait for the upload to finish, or remove the abandoned upload file before retrying.", "busy")
        # Record direct run shortcuts pointing into the deleted subtree while
        # they can still be resolved. Remove only these links after success.
        index = os.path.join(root, "pace_runs")
        aliases = []
        if os.path.isdir(index) and not os.path.islink(index):
            for name in os.listdir(index):
                alias = os.path.join(index, name)
                if os.path.islink(alias) and within(os.path.realpath(alias), path):
                    aliases.append((alias, os.readlink(alias)))
        shutil.rmtree(path)
        for alias, destination in aliases:
            if os.path.islink(alias) and os.readlink(alias) == destination:
                os.unlink(alias)
    else:
        os.unlink(path)
    return {"deleted": kind}


if __name__ == "__main__":
    try:
        result = remove(*sys.argv[1:])
    except ValueError as exc:
        try:
            result = json.loads(str(exc))
        except ValueError:
            result = {"title": "Couldn't delete the item", "help": "Refresh the file list and try again.", "code": "delete_failed"}
    except OSError as exc:
        result = {"title": "PACE couldn't finish deleting the item",
                  "help": "Some files may have been removed. Refresh the file list before retrying.",
                  "code": "delete_failed", "detail": str(exc)[:300]}
    print(json.dumps(result))
