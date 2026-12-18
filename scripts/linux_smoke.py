"""Exercise the packaged launcher in a disposable profile under Xvfb."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time


def check_agent(binary, work, env, live=False):
    config = (Path(env["APPDATA"]) / ".nlc" if os.name == "nt"
              else Path(env["XDG_CONFIG_HOME"]) / "nlc")
    config.mkdir(parents=True, exist_ok=True)
    (config / "launcher_config.json").write_text(json.dumps({
        "rpc_enabled": False, "profiles": [{"name": "Test", "type": "offline",
        "uuid": "0123456789abcdef0123456789abcdef"}], "active_profile_index": 0,
    }))
    with subprocess.Popen(
        [binary], cwd=work, env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, text=True, encoding="utf-8",
    ) as proc:
        watchdog = threading.Timer(65, proc.kill)
        watchdog.start()
        try:
            def call(action, **payload):
                print("Checking", action, flush=True)
                req = dict(id=1, action=action, payload=payload)
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                for line in proc.stdout:
                    if not line.startswith("{"):
                        continue
                    response = json.loads(line)
                    if response.get("id") == 1:
                        if response.get("error"):
                            raise RuntimeError(action, response["error"])
                        return response["result"]
                raise RuntimeError("No reply to " + action)

            assert call("ping")["data"] == "pong"
            call("config_get")
            info = call("diagnostics_compatibility")
            print(info["summary"])
            assert not info["blocked"] and "Certificates: Available" in info["summary"]
            assert str(work) not in info["summary"]
            optional = {"xdg-open", "zenity", "xclip", "wl-clipboard",
                        "GTK file chooser portal (or equivalent)"}
            assert not set(info["missing"]) - optional, info["missing"]
            # Invalid input exercises native renderer loading without a network call.
            try:
                call("skin_steal_preview", username="../invalid")
            except RuntimeError as exc:
                if "Minecraft username" not in str(exc):
                    raise
            else:
                raise AssertionError("Invalid preview was accepted")
            if live:
                preview = call("skin_steal_preview", username="Notch")
                assert preview["preview_id"] and preview["preview_base64"]
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
            watchdog.cancel()


def check_ui(command, work, env):
    for tab in ("Play", "Locker", "Friends", "Settings", "Modrinth", "Modrinth-Loading",
                "Upgrade-Play", "Onboarding-Step3", "Onboarding-Step4", "Modpacks-Guide"):
        png = work / (tab + ".png")
        args = [*command, "--snapshot-tab", tab, png]
        if env.get("HYPRLAND_INSTANCE_SIGNATURE") and tab == "Play":
            # Query only the temporary launcher's surface in the existing session.
            with subprocess.Popen(args, cwd=work, env=env) as proc:
                matched = False
                try:
                    deadline = time.monotonic() + 30
                    while proc.poll() is None and time.monotonic() < deadline:
                        clients = json.loads(subprocess.check_output(
                            ["hyprctl", "-j", "clients"], timeout=3))
                        matched = any(client["pid"] == proc.pid and
                                      client["class"] == "nlc" and not client["xwayland"]
                                      for client in clients)
                        if matched:
                            break
                        time.sleep(0.04)
                    assert matched, "Hyprland did not report a native nlc surface"
                    assert proc.wait(timeout=60) == 0
                finally:
                    if proc.poll() is None:
                        proc.terminate()
        else:
            subprocess.run(args, cwd=work, env=env, timeout=60, check=True)
        assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    image = args.image.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="NLC test é ") as tmp:
        work = Path(tmp)
        env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=tmp + "/config",
                   XDG_DATA_HOME=tmp + "/data", XDG_CACHE_HOME=tmp + "/cache",
                   SLINT_BACKEND="winit-software")
        subprocess.run([image, "--appimage-extract"], cwd=work, env=env,
                       stdout=subprocess.DEVNULL, timeout=90, check=True)
        root = work / "squashfs-root"
        env["APPDIR"] = str(root)
        check_agent(root / "usr/bin/agent", work, env, args.live)
        check_ui([root / "AppRun"], work, env)


if __name__ == "__main__":
    main()
