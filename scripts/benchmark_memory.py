"""Windows UI memory regression test with offline profiles and simulated session events.

Supply two directories, each containing nlc-ui.exe, agent.py and the nlc package.
Run in the launcher Python environment with psutil installed. No Minecraft is started.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import psutil
from PIL import Image

from benchmark_launcher import profile, windows


FIXTURE = """
import os, sys, threading, time
from pathlib import Path
sys.path.insert(0, os.environ["NLC_TEST_SOURCE"])
import agent
def search(payload):
    return [dict(project_id=str(i), title=f"Project {i}", project_type="mod",
                 icon_path=str(Path(os.environ["APPDATA"]) / ".minecraft/screenshots" / f"{i}.png"))
            for i in range(20)]
agent.ACTION_HANDLERS["modrinth_search"] = search
def sessions():
    marker = Path(os.environ["APPDATA"]) / "state"
    previous = ""
    while True:
        time.sleep(.1)
        if marker.exists():
            state = marker.read_text()
            if state in ("running", "exited") and state != previous:
                agent.emit_event("launch_state_changed", {"state":state,
                    "instance_name":"Memory test","launch_id":"fixture","version":"1.21"})
                previous = state
threading.Thread(target=sessions, daemon=True).start()
agent.main()
"""


def wait_for(check):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(.025)
    raise RuntimeError("Launcher did not reach expected state")


def measure(parent):
    # Ignore game processes even when a Java runtime is a child of the agent.
    children = []
    pending = parent.children()
    while pending:
        child = pending.pop()
        if child.name().lower().removesuffix(".exe") in {"java", "javaw"}:
            continue
        children.append(child)
        pending.extend(child.children())
    if not children:
        raise RuntimeError("Missing agent")
    processes = [parent, *children]
    info = [p.memory_info() for p in processes]
    private = sum(m.private for m in info) if os.name == "nt" else None
    pss = None
    if sys.platform.startswith("linux"):
        try:
            pss = sum(p.memory_full_info().pss for p in processes) / 2**20
        except (psutil.AccessDenied, AttributeError):
            pass
    return (time.perf_counter(), info[0].rss / 2**20,
            sum(m.rss for m in info[1:]) / 2**20,
            private / 2**20 if private is not None else None,
            sum(sum(p.cpu_times()[:2]) for p in processes), pss)


def trial(source, pair, build, preset, folder, output, cycles):
    profile(folder, preset)
    gallery = folder / ".minecraft/screenshots"
    gallery.mkdir(parents=True)
    for i in range(20):
        Image.new("RGB", (640, 360), (i*12, 120, 180)).save(gallery / f"{i}.png")
    config = folder / ".nlc/launcher_config.json"
    config.write_text(json.dumps(dict(json.loads(config.read_text()),
                                      post_launch_action="do_nothing")))
    exe = folder / "nlc-ui.exe"
    shutil.copyfile(source / exe.name, exe)
    (folder / "agent.py").write_text(FIXTURE)
    log = folder / "startup.log"
    env = dict(os.environ, APPDATA=str(folder), LOCALAPPDATA=str(folder),
               PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
               NLC_TEST_SOURCE=str(source))
    env.pop("SLINT_BACKEND", None)
    user = ctypes.windll.user32
    with log.open("wb") as stream:
        proc = subprocess.Popen([exe, "--snapshot-tab"], env=env, cwd=folder,
                                stdout=stream, stderr=subprocess.STDOUT)
    try:
        parent = psutil.Process(proc.pid)
        wait_for(lambda: b"Startup splash dismissed: Play" in log.read_bytes())
        hwnd = wait_for(lambda: windows(proc.pid))[0][0]
        user.ShowWindow(hwnd, 9)
        user.SetWindowPos(hwnd, 0, 50, 50, 1080, 720, 0x14)

        def record(stage, delay=1, latency=None):
            samples = [measure(parent)]
            for _ in range(round(delay * 5)):
                time.sleep(.2)
                samples.append(measure(parent))
            t, ui, agent, private, cpu, pss = samples[-1]
            data = dict(pair=pair, build=build, preset=preset, stage=stage,
                        ui=ui, agent=agent, private=private, latency=latency, pss=pss,
                        peak=max(s[1] + s[2] for s in samples),
                        cpu=(cpu - samples[0][4]) / (t - samples[0][0]))
            print(json.dumps(data), file=output, flush=True)

        def restore():
            start = time.perf_counter()
            user.ShowWindow(hwnd, 9)
            wait_for(lambda: not user.IsIconic(hwnd))
            return (time.perf_counter() - start) * 1000

        def click(x, y):
            for msg, button in [(512, 0), (513, 1), (514, 0)]:
                user.PostMessageW(hwnd, msg, button, x | (y << 16))
                time.sleep(.06)

        record("Play", 4)
        click(85, 362)
        record("Locker", 3)
        click(86, 88)
        wait_for(lambda: b"Left Locker tab" in log.read_bytes())
        click(85, 278)
        record("Modrinth", 2)
        wait_for(lambda: b"Modrinth search:" in log.read_bytes())
        click(85, 88)
        click(85, 632)
        record("Screenshots", 2)
        wait_for(lambda: b"Screenshots gallery refresh requested" in log.read_bytes())
        click(86, 88)
        record("Back on Play", 2)
        user.ShowWindow(hwnd, 6)
        wait_for(lambda: user.IsIconic(hwnd))
        record("Minimized", 2)
        restore()
        (folder / "state").write_text("running")
        wait_for(lambda: b"Executing post-launch behavior" in log.read_bytes())
        for cycle in range(1, cycles + 1):
            user.ShowWindow(hwnd, 6)
            wait_for(lambda: user.IsIconic(hwnd))
            record(f"Game hidden {cycle}", 1 if cycle > 1 else 3)
            record(f"Restored {cycle}", 1, restore())
        (folder / "state").write_text("exited")
        record("After exit", 2)
        user.PostMessageW(hwnd, 16, 0, 0)
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass  # Only the disposable fixture process is terminated below.
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--sample-pid"]:
        process = psutil.Process(int(sys.argv[2]))
        while process.is_running():
            try:
                print(json.dumps(dict(zip(
                    ("time", "ui_mib", "children_mib", "private_mib", "cpu_seconds", "pss_mib"),
                    measure(process),
                ))), flush=True)
            except psutil.NoSuchProcess:
                if not process.is_running():
                    break
            time.sleep(.5)
        sys.exit(0)
    if os.name != "nt":
        sys.exit("Use --sample-pid PID for a live Linux launcher.")
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("before", "after", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--pairs", type=int, default=5)
    parser.add_argument("--cycles", type=int, default=20)
    args = parser.parse_args()
    ctypes.windll.user32.SetProcessDPIAware()
    with args.output.open("x") as output:
        for pair in range(1, args.pairs + 1):
            for preset in ("performance", "quality"):
                for build in (["before", "after"] if pair % 2 else ["after", "before"]):
                    print(pair, preset, build, flush=True)
                    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                        trial(getattr(args, build).resolve(), pair, build, preset,
                              Path(tmp), output, args.cycles if pair == 1 else 1)
