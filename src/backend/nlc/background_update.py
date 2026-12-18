"""Resumable, signed launcher releases. No live files change during download."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from pathlib import Path


from .version import get_version

REPO = "Amne-Dev/NLC"
RELEASES = f"https://github.com/{REPO}/releases"
PLATFORM = "windows" if sys.platform == "win32" else "linux"
WINDOWS = {"NyLuna.exe", "agent.exe", "NLCUpdater.exe", "libunwind.dll", "assets.zip"}


def version(value):
    if not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise ValueError("Invalid stable release version.")
    return tuple(map(int, value.split(".")))


def check_release():
    import requests
    current = get_version()
    response = requests.get(
        f"https://api.github.com/repos/{REPO}/releases/latest", timeout=(5, 12)
    )
    response.raise_for_status()
    data = response.json()
    tag = data["tag_name"].removeprefix("v")
    if data.get("draft") or data.get("prerelease"):
        raise ValueError("No stable release available.")
    names = {x["name"] for x in data["assets"]}
    return {
        "status": "success",
        "current_version": current,
        "latest_version": tag,
        "update_available": version(tag) > version(current),
        "platform": PLATFORM,
        "release_notes": str(data.get("body") or "")[:8000],
        "download_url": f"{RELEASES}/tag/v{tag}",
        "signed": f"nlc-{PLATFORM}.json" in names,
    }


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate(manifest, platform, current):
    from .cdc_engine import verify_cdc_signature
    verify_cdc_signature(manifest)
    tag = manifest["version"]
    if (
        manifest["format"] != 1
        or manifest["platform"] != platform
        or version(tag) <= version(current)
    ):
        raise ValueError("Release platform or version mismatch.")
    names = set()
    for f in manifest["files"]:
        name = f["filename"]
        if name in names or f["targetVersion"] != tag:
            raise ValueError("Invalid release entry.")
        names.add(name)
        offset = 0
        for part in f["chunks"]:
            if (
                part["offset"] != offset
                or not 0 < part["length"] <= 4194304
                or not re.fullmatch("[0-9a-f]{64}", part["sha256"])
            ):
                raise ValueError("Invalid chunk layout.")
            offset += part["length"]
        if (
            not offset
            or offset != f["targetSize"]
            or not re.fullmatch("[0-9a-f]{64}", f["targetSha256"])
        ):
            raise ValueError("Invalid release size or digest.")
    if platform == "windows":
        if not {"NyLuna.exe", "agent.exe", "NLCUpdater.exe"} <= names <= WINDOWS:
            raise ValueError("Incomplete Windows release.")
    elif names != {f"NewLauncher-{tag}-x86_64.AppImage"}:
        raise ValueError("Invalid AppImage name.")


def atomic_json(path, value):
    tmp = path.with_suffix(".new")
    tmp.write_text(json.dumps(value), encoding="utf-8")
    tmp.replace(path)


def fetch_range(url, start, end, total, gate, consume, write, full=False):
    import requests
    headers = {"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
    if full:
        headers.pop("Range")
    gate()
    with requests.get(url, headers=headers, stream=True, timeout=(6, 16)) as response:
        if not full and (
            response.status_code == 416
            or (
                response.status_code == 206
                and response.headers.get("Content-Range")
                != f"bytes {start}-{end}/{total}"
            )
        ):
            response.close()
            return fetch_range(url, 0, total - 1, total, gate, consume, write, True)
        response.raise_for_status()
        if response.status_code == 206:
            if response.headers.get("Content-Range") != f"bytes {start}-{end}/{total}":
                raise ValueError("Invalid update byte range.")
        elif response.status_code == 200:
            start, end = 0, total - 1
        else:
            raise ValueError("Unexpected download response.")
        pos = start
        for data in response.iter_content(32768):
            gate()
            if pos + len(data) > end + 1:
                raise ValueError("Oversized update response.")
            consume(len(data))
            write(pos, data)
            pos += len(data)
        if pos != end + 1:
            raise requests.ConnectionError("Update download interrupted.")
        return response.status_code == 200


def assemble(entry, old, path, url, gate, consume, progress):
    """Re-hash the partial file on resume. Only complete verified chunks count."""
    from .cdc_engine import iter_cdc_chunks
    parts = entry["chunks"]
    total = entry["targetSize"]
    missing = []
    with path.open("r+b" if path.exists() else "w+b") as out:
        out.truncate(total)
        for part in parts:
            gate()
            out.seek(part["offset"])
            if hashlib.sha256(out.read(part["length"])).hexdigest() == part["sha256"]:
                progress(part["length"])
            else:
                missing.append(part)
        if missing and old and old.is_file():
            wanted = {}
            for part in missing:
                wanted.setdefault(part["sha256"], []).append(part)
            with old.open("rb") as stream:
                for _, _, data, key in iter_cdc_chunks(stream):
                    gate()
                    for part in wanted.pop(key, []):
                        out.seek(part["offset"])
                        out.write(data)
                        progress(len(data))
                    if not wanted:
                        break
            missing = [p for p in missing if p["sha256"] in wanted]

        def write(pos, data):
            out.seek(pos)
            out.write(data)

        i = 0
        while i < len(missing):
            first = i
            start = missing[i]["offset"]
            end = start + missing[i]["length"]
            i += 1
            while (
                i < len(missing)
                and missing[i]["offset"] == end
                and end - start < 2097152
            ):
                end += missing[i]["length"]
                i += 1
            full = fetch_range(url, start, end - 1, total, gate, consume, write)
            if full:
                i = len(missing)
            for part in missing[first:i]:
                gate()
                out.seek(part["offset"])
                if (
                    hashlib.sha256(out.read(part["length"])).hexdigest()
                    != part["sha256"]
                ):
                    raise ValueError("Update chunk verification failed.")
                progress(part["length"])
    gate()
    if digest(path) != entry["targetSha256"]:
        raise ValueError("Update file verification failed.")


def verified(stage, platform, current):
    manifest = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))
    validate(manifest, platform, current)
    for f in manifest["files"]:
        path = stage / f["filename"]
        if path.is_symlink() or digest(path) != f["targetSha256"]:
            raise ValueError("Staged update changed.")
    return manifest


def swap(stage, target, manifest, backup):
    """Keep a durable per-file undo journal until the new UI and backend start."""
    target = target.resolve()
    base = target if manifest["platform"] == "windows" else target.parent
    backup.mkdir(parents=True, exist_ok=False)
    journal = backup / "undo.jsonl"

    def replace(dest, source, mode=None):
        if not dest.resolve().is_relative_to(base) or dest.is_symlink():
            raise ValueError("Unsafe installation path.")
        dest.parent.mkdir(exist_ok=True, parents=True)
        relative = dest.relative_to(base)
        old = backup / relative
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
            tmp = Path(out.name)
            try:
                shutil.copyfileobj(source, out)
            except BaseException:
                out.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            if mode:
                tmp.chmod(mode)
            existed = dest.exists()
            if existed:
                old.parent.mkdir(exist_ok=True, parents=True)
                shutil.copy2(dest, old)
            with journal.open("a", encoding="utf-8") as log:
                log.write(json.dumps([relative.as_posix(), existed]) + "\n")
                log.flush()
                os.fsync(log.fileno())
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)

    for f in manifest["files"]:
        name = f["filename"]
        src = stage / name
        if name == "assets.zip":
            with zipfile.ZipFile(src) as z:
                for info in z.infolist():
                    p = Path(info.filename)
                    if info.is_dir():
                        continue
                    if (
                        p.is_absolute()
                        or ".." in p.parts
                        or ":" in info.filename
                        or p.parts[0] not in ("icons", "assets", "skins", "wallpapers", "_nlc_runtime")
                    ):
                        raise ValueError("Unsafe bundled resource.")
                    with z.open(info) as data:
                        replace(base / p, data)
        else:
            with src.open("rb") as data:
                if manifest["platform"] == "windows":
                    replace(base / name, data)
                else:
                    replace(target, data, 0o755)


def rollback(backup, base):
    journal = backup / "undo.jsonl"
    if not journal.exists():
        return
    for line in reversed(journal.read_text(encoding="utf-8").splitlines()):
        name, existed = json.loads(line)
        dest = base / name
        if not dest.resolve().is_relative_to(base.resolve()) or dest.is_symlink():
            raise ValueError("Invalid recovery path.")
        if existed:
            if dest.is_file() and digest(dest) == digest(backup / name):
                continue
            with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
                path = Path(tmp.name)
            try:
                shutil.copy2(backup / name, path)
                path.replace(dest)
            finally:
                path.unlink(missing_ok=True)
        else:
            dest.unlink(missing_ok=True)


def alive(pid):
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        h = kernel.OpenProcess(0x100000, False, pid)
        if not h:
            return ctypes.get_last_error() == 5
        try:
            return kernel.WaitForSingleObject(wintypes.HANDLE(h), 0) == 258
        finally:
            kernel.CloseHandle(wintypes.HANDLE(h))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def clean_env():
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    for key in ("APPIMAGE", "APPDIR", "_MEIPASS2"):
        env.pop(key, None)
    if sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = env.get("LD_LIBRARY_PATH_ORIG", "")
    return env


def finish(argv):
    stage, target, version_before, launcher, agent = argv
    stage, target = Path(stage), Path(target)
    base = target if PLATFORM == "windows" else target.parent
    app = target / "NyLuna.exe" if PLATFORM == "windows" else target
    backup = None
    signal = stage.parent / "result.json"

    def launch():
        return subprocess.Popen([str(app)], cwd=base, env=clean_env(), close_fds=True)

    deadline = time.monotonic() + 45
    while alive(int(launcher)) or alive(int(agent)):
        if time.monotonic() >= deadline:
            atomic_json(
                signal, {"failed": "Launcher is still open. Close it and retry."}
            )
            return 1
        time.sleep(0.2)
    try:
        manifest = verified(stage, PLATFORM, version_before)
        backup = stage / f"rollback-{time.time_ns()}"
        swap(stage, target, manifest, backup)
        atomic_json(signal, {"pending": manifest["version"], "stage": stage.name})
        child = launch()
    except Exception:  # noqa: BLE001 - any failed swap needs rollback
        if backup and backup.exists():
            rollback(backup, base)
        atomic_json(
            signal,
            {"failed": "Update could not be installed. Previous version retained."},
        )
        launch()
        return 1
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if not signal.exists():
            # The new UI and agent acknowledged the same version. Only discard
            # this attempt's journal and files from the signed manifest.
            shutil.rmtree(backup, ignore_errors=True)
            for entry in manifest["files"]:
                try:
                    (stage / entry["filename"]).unlink(missing_ok=True)
                except OSError:
                    continue  # Windows may still have the running helper open.
            return 0
        if child.poll() is not None:
            rollback(backup, base)
            atomic_json(
                signal,
                {"failed": "New version failed to start. Previous version restored."},
            )
            launch()
            return 1
        time.sleep(0.5)
    return 0


class BackgroundUpdate:
    def __init__(self, folder, emit, config, active, foreground, lock):
        self.emit = emit
        self.config = config
        self.active = active
        self.foreground = foreground
        self.lock = lock
        self.paused = False
        self.installing = False
        self.until = 0.0
        self.worker = None
        self.stage = None
        self.phase = "idle"
        self.limit = 0
        self.next_config = 0
        self.last = 0
        self.version = get_version()
        self.release = ""
        self.target = (
            Path(sys.executable).parent
            if PLATFORM == "windows"
            else Path(os.getenv("APPIMAGE", ""))
        )
        self.root = (
            Path(folder)
            / "updates-v2"
            / hashlib.sha256(os.fsencode(self.target.resolve())).hexdigest()[:16]
        )
        self.supported = getattr(sys, "frozen", False) and (
            (self.target / "NyLuna.exe").is_file()
            if PLATFORM == "windows"
            else self.target.is_file()
        )

    def post(self, phase, detail, **extra):
        self.phase = phase
        self.emit("launcher_update", dict(phase=phase, detail=detail, **extra))

    def game_ended(self):
        self.until = time.monotonic() + 30

    def blocked(self):
        return bool(self.active()) or time.monotonic() < self.until

    def gate(self):
        while self.paused or self.blocked() or self.foreground():
            phase = "paused" if self.paused else "game"
            if self.phase != phase:
                self.post(
                    phase,
                    "Paused"
                    if self.paused
                    else "Waiting for Minecraft or other downloads",
                    percent=self.percent,
                )
            time.sleep(0.15)
        if self.phase in ("paused", "game"):
            self.last = 0

    def consume(self, n):
        now = time.monotonic()
        if now >= self.next_config:
            cfg = self.config()
            enabled = cfg.get(
                "limit_download_speed_enabled", cfg.get("throttle_downloads", False)
            )
            self.limit = (
                max(
                    1,
                    int(
                        cfg.get(
                            "max_download_speed", cfg.get("max_download_speed_kb", 2048)
                        )
                    ),
                )
                * 1024
                if enabled
                else 0
            )
            self.next_config = now + 2
        if self.limit:
            end = now + n / self.limit
            while time.monotonic() < end:
                self.gate()
                time.sleep(max(0, min(end - time.monotonic(), 0.1)))
        self.received += n
        self.progress(0)

    def progress(self, n):
        self.done += n
        now = time.monotonic()
        self.percent = 100 * self.done / max(1, self.total)
        if now - self.last < 0.35:
            return
        speed = (self.received - self.sample) / max(0.1, now - self.sample_time)
        self.sample, self.sample_time, self.last = self.received, now, now
        self.post(
            "downloading",
            f"{self.percent:.0f}% verified • {self.received / 1048576:.1f} MiB transferred • {speed / 1024:.0f} KiB/s",
            percent=self.percent,
        )

    def run(self, manual):
        import requests
        self.percent = 0
        self.received = self.sample = 0
        self.sample_time = time.monotonic()
        try:
            self.gate()
            self.post("checking", "Checking stable releases…")
            release = check_release()
            tag = self.release = release["latest_version"]
            meta = {"version": tag, "notes": release["release_notes"]}
            if not release["update_available"]:
                self.post(
                    "current",
                    f"Version {self.version} is up to date.",
                    manual=manual,
                    **meta,
                )
                return
            base = self.target if PLATFORM == "windows" else self.target.parent
            if (
                not self.supported
                or not release["signed"]
                or not os.access(base, os.W_OK)
            ):
                self.post(
                    "manual",
                    f"Version {tag} requires a manual installation. Open the release in Settings → Updates.",
                    **meta,
                )
                return
            self.post("checking", f"Checking signed release {tag}…", **meta)
            url = f"{RELEASES}/download/v{tag}/"
            self.gate()
            response = requests.get(url + f"nlc-{PLATFORM}.json", timeout=(5, 20))
            response.raise_for_status()
            manifest = response.json()
            validate(manifest, PLATFORM, self.version)
            if manifest["version"] != tag:
                raise ValueError("Unexpected update version.")
            stage = self.root / (
                PLATFORM
                + "-"
                + tag
                + "-"
                + hashlib.sha256(response.content).hexdigest()[:16]
            )
            stage.mkdir(parents=True, exist_ok=True)
            atomic_json(stage / "manifest.json", manifest)
            self.total = sum(f["targetSize"] for f in manifest["files"])
            for retry in range(4):
                try:
                    self.done = 0
                    for f in manifest["files"]:
                        name = f["filename"]
                        old = (
                            self.target / name if PLATFORM == "windows" else self.target
                        )
                        assemble(
                            f,
                            old,
                            stage / name,
                            url + name,
                            self.gate,
                            self.consume,
                            self.progress,
                        )
                    break
                except requests.RequestException:
                    if retry == 3:
                        raise
                    self.post(
                        "downloading",
                        "Connection interrupted. Retrying…",
                        percent=self.percent,
                    )
                    time.sleep(2**retry)
            self.gate()
            self.post("verifying", "Verifying downloaded files…", percent=100)
            verified(stage, PLATFORM, self.version)
            self.gate()
            self.stage = stage
            self.post(
                "ready",
                f"Version {tag} is ready. Restart when convenient.",
                percent=100,
            )
        except requests.RequestException:
            self.post(
                "failed", "Could not reach GitHub. Check your connection and retry."
            )
        except Exception as exc:  # noqa: BLE001 - isolate worker failures from the launcher
            self.post("failed", f"Update stopped safely. {str(exc)[:140]}")

    def command(self, b):
        op = b["op"]
        with self.lock:
            if self.installing:
                return {}
            if op == "start":
                result = self.root / "result.json"
                if result.exists():
                    data = json.loads(result.read_text(encoding="utf-8"))
                    if data.get("pending") == self.version == b.get("version"):
                        result.unlink()
                        self.post(
                            "installed", f"Version {self.version} started successfully."
                        )
                    else:
                        if data.get("failed"):
                            result.unlink()
                        self.post(
                            "failed",
                            data.get(
                                "failed",
                                "Update verification failed. Use the recovery copy in updates-v2.",
                            ),
                        )
                        return {}
                if not b.get("enabled"):
                    return {}
            if op == "manual":
                webbrowser.open(f"{RELEASES}/tag/v{self.release}")
                return {}
            if op in ("pause", "resume"):
                self.paused = op == "pause"
                return {}
            if op == "install":
                if (
                    self.phase != "ready"
                    or not self.stage
                    or self.blocked()
                    or self.foreground()
                ):
                    self.emit(
                        "launcher_update",
                        {
                            "warning": "Wait for Minecraft and active downloads to finish before restarting."
                        },
                    )
                    return {}
                self.installing = True
            elif op in ("check", "start"):
                if self.worker and self.worker.is_alive():
                    return {}
                self.stage = None
                self.paused = False
                self.worker = threading.Thread(
                    target=self.run,
                    args=(op == "check",),
                    daemon=True,
                    name="launcher-update",
                )
                self.worker.start()
                return {}
            else:
                raise ValueError("Unknown updater command.")
        try:
            stage = self.stage
            verified(stage, PLATFORM, self.version)
            helper = stage / "NLCUpdater.exe"
            flags = {}
            if PLATFORM == "windows":
                flags["creationflags"] = (
                    0x01000000
                    | subprocess.DETACHED_PROCESS
                    | subprocess.CREATE_NEW_PROCESS_GROUP
                )
            else:
                helper = stage / "install-agent"
                shutil.copy2(sys.executable, helper)
                runtime = Path(sys.executable).parent / "_nlc_runtime"
                if runtime.is_dir():
                    # The old AppImage may unmount as soon as the parent exits.
                    shutil.copytree(runtime, stage / "_nlc_runtime", symlinks=True, dirs_exist_ok=True)
                flags["start_new_session"] = True
            args = [
                str(helper),
                "--finish-update",
                str(stage),
                str(self.target),
                self.version,
                str(int(b["pid"])),
                str(os.getpid()),
            ]
            subprocess.Popen(
                args,
                cwd=stage,
                env=clean_env(),
                close_fds=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **flags,
            )
            self.post(
                "installing", "Restarting to install the verified update…", percent=100
            )
            return {"exit": True}
        except Exception as exc:  # noqa: BLE001 - isolate worker failures from the launcher
            self.installing = False
            self.post("failed", f"Unable to start the updater. {str(exc)[:120]}")
            return {}


def __getattr__(name):
    # Preserve access for consumers that supply a custom update transport.
    if name == "requests":
        import requests
        return requests
    raise AttributeError(name)
