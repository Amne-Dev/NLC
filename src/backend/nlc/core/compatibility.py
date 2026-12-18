"""Allowlisted diagnostics. Exclude arbitrary environment values, logs and user paths."""

import importlib
import os
import platform
import re
import shutil
import ssl
import sys
import tempfile
from pathlib import Path

from nlc.storage.paths import get_config_path, get_cache_dir
from .system_info import detect_installed_javas


def writable(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def has_file_chooser():
    for base in os.getenv("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(os.pathsep):
        if not Path(base).is_absolute():
            continue
        for portal in (Path(base) / "xdg-desktop-portal/portals").glob("*.portal"):
            try:
                if "org.freedesktop.impl.portal.FileChooser" in portal.read_text(errors="replace"):
                    return True
            except OSError:
                continue
    return False


def linux_session():
    if os.getenv("WAYLAND_DISPLAY"):
        desktops = os.getenv("XDG_CURRENT_DESKTOP", "").lower().split(":")
        if os.getenv("HYPRLAND_INSTANCE_SIGNATURE") or "hyprland" in desktops:
            return "Hyprland (Wayland)"
        return "Wayland"
    return "X11" if os.getenv("DISPLAY") else "Headless"


def missing_clipboard_package():
    # ImageGrab needs a reader even when copying text already works.
    if os.getenv("WAYLAND_DISPLAY"):
        if not (shutil.which("wl-copy") and shutil.which("wl-paste")):
            return "wl-clipboard"
    elif not shutil.which("xclip"):
        return "xclip"
    return None


def report(root):
    linux = sys.platform.startswith("linux")
    distro = platform.system()
    if linux:
        try:
            info = platform.freedesktop_os_release()
            distro = info.get("ID", "Linux") + " " + info.get("VERSION_ID", "")
        except (OSError, AttributeError):
            pass
    missing = []
    for dep in (
        "sqlcipher3._sqlite3",
        "vodozemac",
        "websocket",
        "dns.resolver",
        "minecraft_launcher_lib",
        "PIL.Image",
        "cryptography",
        "keyring",
    ):
        try:
            importlib.import_module(dep)
        except (ImportError, OSError):
            missing.append(dep)
    try:
        import keyring

        backend = keyring.get_keyring()
        ring = type(backend).__name__ if backend.priority > 0 else "Unavailable"
    except Exception:
        ring = "Unavailable"
    try:
        import certifi

        context = ssl.create_default_context()
        context.load_verify_locations(certifi.where())
        certificates = bool(context.get_ca_certs())
    except (ImportError, OSError):
        certificates = False
    paths = {
        "data": root,
        "config": get_config_path(root).parent,
        "cache": get_cache_dir(root),
    }
    blocked = [name for name, folder in paths.items() if not writable(folder)]
    java = sorted(
        set(
            v
            for item in detect_installed_javas()
            for v in re.findall(r"Java (\d+)", item["label"])
        )
    )
    if linux:
        session = linux_session()
        for tool in ("xdg-open", "zenity"):
            if not shutil.which(tool):
                missing.append(tool)
        clipboard = missing_clipboard_package()
        if clipboard:
            missing.append(clipboard)
        if os.getenv("WAYLAND_DISPLAY"):
            if session.startswith("Hyprland") and not has_file_chooser():
                missing.append("GTK file chooser portal (or equivalent)")
    else:
        session = platform.system()
    install = "Source"
    if getattr(sys, "frozen", False):
        install = (
            "AppImage"
            if os.getenv("APPIMAGE") or os.getenv("APPDIR")
            else "System package"
            if linux
            else "Windows installer"
        )
    lines = [
        f"{distro.strip()} / {platform.machine()} / {session}",
        f"{install} / Backend online / Python {platform.python_version()}",
        "Java: " + (", ".join(java) or "Not detected"),
        "Certificates: "
        + ("Available" if certificates else "Unavailable")
        + " / Keyring: "
        + ring,
        "Storage: " + ("Cannot write " + ", ".join(blocked) if blocked else "Writable"),
        "Missing components: " + (", ".join(missing) or "None"),
    ]
    return {"summary": "\n".join(lines), "missing": missing, "blocked": blocked}
