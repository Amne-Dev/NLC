"""Windows release benchmark. Requires psutil. Close NLC before starting."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
from ctypes import wintypes

import psutil


def windows(pid):
    user = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(hwnd):
            rect = wintypes.RECT()
            user.GetWindowRect(hwnd, ctypes.byref(rect))
            if rect.right - rect.left > 300 and rect.bottom - rect.top > 200:
                found.append((hwnd, rect.right - rect.left, rect.bottom - rect.top))
        return True

    user.EnumWindows(collect, 0)
    return found


def profile(folder, preset):
    config = folder / ".nlc/launcher_config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({
        "performance_preset": preset,
        "animations_enabled": preset == "quality",
        "enable_walking_mobs": preset == "quality",
        "first_run_completed": True,
        "rpc_enabled": False,
        "check_updates_startup": False,
        "minimize_to_tray": False,
        "modpack_tutorial_completed": True,
        "profiles": [{"type": "offline", "uuid": "0123456789abcdef0123456789abcdef",
                      "name": "Benchmark", "username": "Benchmark"}],
        "active_profile_index": 0,
    }))


def sample(parent):
    rows = []
    for proc in [parent, *parent.children(recursive=True)]:
        try:
            info = proc.memory_info()
            rows.append((info.rss, info.private, sum(proc.cpu_times()[:2])))
        except psutil.NoSuchProcess:
            continue
    return (time.perf_counter(), sum(x[0] for x in rows)/2**20,
            sum(x[1] for x in rows)/2**20, sum(x[2] for x in rows), len(rows))


def trial(exe, folder, seconds):
    env = dict(os.environ, APPDATA=str(folder), LOCALAPPDATA=str(folder))
    for key in ("SLINT_BACKEND", "SLINT_DEBUG_PERFORMANCE"):
        env.pop(key, None)
    log = folder / "startup.log"
    start = time.perf_counter()
    with log.open("wb") as out:
        proc = subprocess.Popen([exe], cwd=exe.parent, stdout=out,
                                stderr=subprocess.STDOUT, env=env)
    try:
        parent = psutil.Process(proc.pid)
        visible = None
        while time.perf_counter() - start < 45 and proc.poll() is None:
            if visible is None and windows(proc.pid):
                visible = time.perf_counter() - start
            if visible and b"Startup splash dismissed: Play" in log.read_bytes():
                break
            time.sleep(.01)
        else:
            raise RuntimeError("Play did not open. Close other instances and verify the build.")
        ready = time.perf_counter() - start
        time.sleep(6)
        views = windows(proc.pid)
        if len(views) != 1 or not any(
            p.name().lower() == "agent.exe" for p in parent.children(recursive=True)
        ):
            raise RuntimeError("Missing backend or unexpected window count")
        series = [sample(parent)]
        for _ in range(seconds * 2):
            time.sleep(.5)
            series.append(sample(parent))
        first, last = series[0], series[-1]
        elapsed = last[0] - first[0]
        if any(x[4] != first[4] for x in series):
            raise RuntimeError("Process mix changed during idle sampling")
        return dict(window_ms=visible*1000, play_ms=ready*1000,
                    rss_mib=statistics.mean(x[1] for x in series),
                    private_mib=statistics.mean(x[2] for x in series),
                    idle_cpu=(last[3]-first[3])/elapsed/psutil.cpu_count(),
                    cpu_s=first[3], processes=last[4], idle_s=elapsed,
                    width=views[0][1], height=views[0][2],
                    rss_start=first[1], rss_end=last[1])
    finally:
        for hwnd, *_ in windows(proc.pid):
            ctypes.windll.user32.PostMessageW(hwnd, 16, 0, 0)
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait()
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pairs", type=int, default=5)
    parser.add_argument("--seconds", type=int, default=6)
    args = parser.parse_args()
    if os.name != "nt" or args.seconds < 1 or args.pairs < 1:
        parser.error("Requires Windows and positive sample counts")
    exe = args.exe.resolve(strict=True)
    if any(p.info["name"] and p.info["name"].lower() in ("nyluna.exe", "nlc-ui.exe")
           for p in psutil.process_iter(["name"])):
        parser.error("Close NLC before starting this isolated benchmark.")
    ctypes.windll.user32.SetProcessDPIAware()
    with args.output.open("x", encoding="utf-8") as result:
        for pair in range(1, args.pairs+1):
            modes = ["quality", "performance"]
            if pair % 2 == 0:
                modes.reverse()
            for preset in modes:
                with tempfile.TemporaryDirectory(prefix="nlc-bench-") as tmp:
                    profile(Path(tmp), preset)
                    for state in ("fresh", "warm"):
                        data = trial(exe, Path(tmp), args.seconds)
                        data.update(pair=pair, preset=preset, profile=state)
                        print(json.dumps(data), file=result, flush=True)
                        print(pair, preset, state, round(data["rss_mib"], 1),
                              round(data["play_ms"]), flush=True)


if __name__ == "__main__":
    main()
