"""LLM-RASPA desktop launcher for Windows (run with pythonw, so no console window appears).

Starts the LLM-RASPA server inside WSL (where RASPA runs), opens the app in its own Microsoft Edge
app window, and stops the server again when the window closes (asking first if a simulation is
still running).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path, PureWindowsPath

PORT = int(os.environ.get("LLMRASPA_PORT", "8765"))
URL = f"http://127.0.0.1:{PORT}"
RASPA_ENV = os.environ.get("LLMRASPA_WSL_ENV", "~/micromamba/envs/raspa")
PROJECT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LLM-RASPA"
LOG = DATA / "server.log"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW

EDGE_CANDIDATES = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
]


def wsl_path(p: Path) -> str:
    w = PureWindowsPath(p)
    drive = w.drive.rstrip(":").lower()
    return f"/mnt/{drive}/" + "/".join(w.parts[1:])


def get_json(path: str, timeout: float = 1.5):
    with urllib.request.urlopen(URL + path, timeout=timeout) as r:
        return json.loads(r.read().decode())


def post(path: str) -> None:
    req = urllib.request.Request(URL + path, method="POST", data=b"")
    urllib.request.urlopen(req, timeout=5).close()


def server_up() -> bool:
    try:
        get_json("/api/status")
        return True
    except Exception:
        return False


def start_server() -> subprocess.Popen:
    DATA.mkdir(parents=True, exist_ok=True)
    log = open(LOG, "a", encoding="utf-8")
    log.write(f"\n===== starting LLM-RASPA server {time.ctime()} =====\n")
    log.flush()
    cmd = f"cd '{wsl_path(PROJECT)}' && exec {RASPA_ENV}/bin/llmraspa-web --host 127.0.0.1 --port {PORT}"
    return subprocess.Popen(["wsl.exe", "-e", "bash", "-lc", cmd], stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)


def stop_server() -> None:
    # The Linux process outlives wsl.exe, so stop it by name inside WSL.
    subprocess.run(["wsl.exe", "-e", "pkill", "-f", f"llmraspa-web --host 127.0.0.1 --port {PORT}"],
                   creationflags=NO_WINDOW, capture_output=True, timeout=30)


def ask(title: str, message: str) -> bool | None:
    import tkinter
    from tkinter import messagebox

    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return messagebox.askyesnocancel(title, message, parent=root)
    finally:
        root.destroy()


def error(message: str) -> None:
    import tkinter
    from tkinter import messagebox

    root = tkinter.Tk()
    root.withdraw()
    messagebox.showerror("LLM-RASPA", message, parent=root)
    root.destroy()


def wait_with_splash(timeout: float) -> bool:
    """Small borderless 'Starting…' window, shown until the server answers. True if it came up."""
    import threading
    import tkinter

    ready = {"ok": False}
    done = threading.Event()

    def poll() -> None:
        end = time.time() + timeout
        while time.time() < end:
            if server_up():
                ready["ok"] = True
                break
            time.sleep(0.25)
        done.set()

    threading.Thread(target=poll, daemon=True).start()
    root = tkinter.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    w, h = 340, 150
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 2}")
    root.configure(bg="#202020")
    tkinter.Label(root, text="LLM-RASPA", fg="white", bg="#202020", font=("Segoe UI Semibold", 18)).pack(pady=(30, 4))
    status = tkinter.Label(root, text="Starting the simulation server…", fg="#c5c5c5", bg="#202020", font=("Segoe UI", 10))
    status.pack()
    started = time.time()

    def tick() -> None:
        if done.is_set():
            root.destroy()
            return
        status.config(text=f"Starting the simulation server… {int(time.time() - started)} s")
        root.after(250, tick)

    root.after(250, tick)
    root.mainloop()
    return ready["ok"]


def main() -> int:
    edge = next((p for p in EDGE_CANDIDATES if p.exists()), None)
    if edge is None:
        error("Microsoft Edge was not found. Open http://127.0.0.1:%d in a browser after starting the server." % PORT)
        return 1

    started_here = False
    if not server_up():
        launched = time.time()
        start_server()
        started_here = True
        # Wait here behind a native splash window. (A file:// splash page cannot poll localhost:
        # Edge's Private Network Access rules block it, which left the old splash stuck.)
        if not wait_with_splash(timeout=120):
            stop_server()
            error(f"The LLM-RASPA server did not start within 2 minutes.\n\nSee the log:\n{LOG}")
            return 1
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(f"server ready after {time.time() - launched:.1f} s\n")

    profile = DATA / "window-profile"  # separate profile: the window is its own process we can wait on
    while True:
        subprocess.Popen([
            str(edge), f"--app={URL}/", f"--user-data-dir={profile}", "--window-size=1320,880",
            "--no-first-run", "--no-default-browser-check", "--disable-features=Translate",
        ]).wait()

        if not started_here:
            return 0  # a server someone started elsewhere (e.g. from a terminal): leave it alone
        try:
            running = get_json("/api/active", timeout=3)
        except Exception:
            running = []
        if not running:
            break
        names = ", ".join(j["framework"] for j in running)
        answer = ask("LLM-RASPA",
                     f"A simulation is still running ({names}).\n\n"
                     "Yes: keep it running in the background (reopen LLM-RASPA to see the result).\n"
                     "No: stop the simulation and quit.\n"
                     "Cancel: reopen the window.")
        if answer is None:
            continue
        if answer:
            return 0
        for job in running:
            try:
                post(f"/api/jobs/{job['id']}/cancel")
            except Exception:
                pass
        for _ in range(20):
            try:
                if not get_json("/api/active", timeout=2):
                    break
            except Exception:
                break
            time.sleep(1)
        break
    stop_server()
    return 0


if __name__ == "__main__":
    sys.exit(main())
