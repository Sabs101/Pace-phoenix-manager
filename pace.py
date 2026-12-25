"""Starts Pace: a small web server on this computer, opened in the browser.

    python pace.py              the normal way to start it
    python pace.py --practice   connect to the practice PACE instead of the real one
"""
import argparse
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path.home() / ".pace-app"
IDLE_HOURS = 4


def window(kind, title, text):
    """A small message window, for when there is no terminal to print to."""
    try:
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        return getattr(messagebox, kind)(title, text, parent=root)
    except Exception:
        print(f"{title}\n{text}")
        return None


def need_libraries():
    """Offer to install what's missing, so nobody has to open a terminal."""
    try:
        import numpy, pandas, paramiko, starlette, uvicorn  # noqa: F401
        return
    except ImportError as exc:
        missing = exc.name
    if not window("askyesno", "Set up Pace", f"Pace needs a few free Python libraries before it can start ({missing} is missing).\n\n"
                  "Install them now? It takes a few minutes, and Pace opens when it's done."):
        sys.exit(1)
    result = subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(HERE / "requirements.txt")], capture_output=True, text=True)
    if result.returncode:
        window("showerror", "Pace couldn't finish setting up", "Check your internet connection, then start Pace again.\n\n" + result.stderr[-600:])
        sys.exit(1)


def already_running(file):
    """The address of a Pace that is already open, so a second click reuses it."""
    try:
        info = json.loads(file.read_text(encoding="utf-8"))
        connection = http.client.HTTPConnection("127.0.0.1", int(info["port"]), timeout=2)
        connection.request("GET", f"/?key={info['key']}")
        if connection.getresponse().status == 303:
            return f"http://127.0.0.1:{info['port']}/?key={info['key']}"
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        pass
    return None


def main():
    parser = argparse.ArgumentParser(description="Start Pace.")
    parser.add_argument("--practice", nargs="?", type=int, const=2222, metavar="PORT", help="use the practice PACE on this port (2222)")
    parser.add_argument("--port", type=int, default=0, help="use a fixed port instead of any free one")
    parser.add_argument("--no-browser", action="store_true", help="print the address instead of opening it")
    parser.add_argument("--data", default=str(DATA), help=argparse.SUPPRESS)
    options = parser.parse_args()
    data = Path(options.data)
    data.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:                # started without a terminal
        sys.stdout = sys.stderr = open(data / "pace.log", "w", encoding="utf-8", buffering=1)

    running = data / ("running-practice.json" if options.practice else "running.json")
    address = already_running(running)
    if address:
        print(address) if options.no_browser else webbrowser.open(address)
        return
    need_libraries()
    import uvicorn
    sys.path.insert(0, str(HERE))
    from pace_app.server import App, build

    with socket.socket() as s:
        s.bind(("127.0.0.1", options.port))
        port = s.getsockname()[1]
    app = App(data, options.practice)
    server = uvicorn.Server(uvicorn.Config(build(app), host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=3))
    app.quit = lambda: setattr(server, "should_exit", True)
    running.touch(mode=0o600)
    running.write_text(json.dumps({"port": port, "key": app.key, "process": os.getpid()}), encoding="utf-8")
    address = f"http://127.0.0.1:{port}/?key={app.key}"

    def open_when_ready():
        while not server.started and not server.should_exit:
            time.sleep(0.05)
        print(address, flush=True) if options.no_browser else webbrowser.open(address)

    def close_when_forgotten():
        while not server.should_exit:
            time.sleep(60)
            saving = any(t.active for s in list(app.sessions.values()) for t in list(s.transfers.values()))
            if not saving and time.monotonic() - app.last_seen > IDLE_HOURS * 3600:
                app.quit()

    threading.Thread(target=open_when_ready, daemon=True).start()
    threading.Thread(target=close_when_forgotten, daemon=True).start()
    try:
        server.run()
    finally:
        running.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
