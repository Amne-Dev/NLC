"""Windows launcher comparison. Use an initialized portable Prism and packaged NLC."""
import argparse
import csv
import ctypes
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

from benchmark_launcher import profile, psutil, sample, windows


def measure(exe, folder, mode):
    user = ctypes.windll.user32
    log = folder / "startup.log"
    env = dict(os.environ, APPDATA=str(folder), LOCALAPPDATA=str(folder))
    with log.open("wb") as stream:
        start = time.perf_counter()
        proc = subprocess.Popen([exe], env=env, cwd=exe.parent, stdout=stream,
                                stderr=subprocess.STDOUT)
    try:
        parent = psutil.Process(proc.pid)
        dismissed = False
        while time.perf_counter() - start < 35 and proc.poll() is None:
            views = windows(proc.pid)
            if views:
                title = ctypes.create_unicode_buffer(256)
                user.GetWindowTextW(views[0][0], title, len(title))
                if mode == "prism":
                    if "Quick Setup" in title.value and not dismissed:
                        user.PostMessageW(views[0][0], 16, 0, 0)
                        dismissed = True
                    if "Prism Launcher" in title.value and "Setup" not in title.value:
                        break
                elif b"Startup splash dismissed: Play" in log.read_bytes():
                    break
            time.sleep(.01)
        else:
            raise RuntimeError(f"{mode} main window unavailable")
        ready = time.perf_counter() - start
        user.ShowWindow(views[0][0], 3)
        time.sleep(6)
        views = windows(proc.pid)
        if len(views) != 1 or (mode != "prism" and not any(
                p.name().lower() == "agent.exe" for p in parent.children(recursive=True))):
            raise RuntimeError(f"Unexpected {mode} session {views}")
        rows = [sample(parent)]
        for _ in range(12):
            time.sleep(.5)
            rows.append(sample(parent))
        if len({r[4] for r in rows}) != 1:
            raise RuntimeError("Process tree changed")
        cpu = 100 * (rows[-1][3] - rows[0][3]) / (rows[-1][0] - rows[0][0]) / psutil.cpu_count()
        return [mode, round(ready*1000), round(statistics.mean(r[1] for r in rows), 2),
                round(cpu, 3), rows[0][4], *views[0][1:], int(dismissed)]
    finally:
        for hwnd, *_ in windows(proc.pid):
            user.PostMessageW(hwnd, 16, 0, 0)
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait()
        time.sleep(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nlc", type=Path)
    parser.add_argument("prism", type=Path, nargs="?", help="Omit for a preset-only comparison")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    ctypes.windll.user32.SetProcessDPIAware()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp, args.output.open("x", newline="") as out:
        modes = ["quality", "performance"]
        if args.prism:
            modes.append("prism")
        for mode in modes:
            profile(Path(temp)/mode, mode)
        writer = csv.writer(out)
        writer.writerow(["trial", "mode", "startup_ms", "working_set_MiB", "cpu_percent", "processes", "width", "height", "setup_dismissed"])
        for i in range(7):
            for mode in modes:
                exe = args.prism if mode == "prism" else args.nlc
                row = measure(exe.resolve(), Path(temp)/mode, mode)
                print(i, row, flush=True)
                if i:
                    writer.writerow([i, *row])
                    out.flush()
            modes = modes[1:] + modes[:1]
