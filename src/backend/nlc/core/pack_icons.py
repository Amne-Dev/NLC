"""Repair legacy modpack thumbnails without importing Pillow for valid PNGs."""
import logging
from pathlib import Path
import tempfile
import threading

_lock = threading.Lock()
_checked = set()


def repair_once(directory: Path):
    with _lock:
        if directory in _checked or not directory.is_dir():
            return
        try:
            icons = list(directory.glob("*/icon.png"))
        except OSError:
            return
        for icon in icons:
            if icon.is_symlink() or icon.parent.is_symlink():
                continue
            try:
                with icon.open("rb") as stream:
                    if stream.read(8) == bytes.fromhex("89504e470d0a1a0a"):
                        continue
                from PIL import Image
                with tempfile.TemporaryDirectory(dir=icon.parent) as work:
                    output = Path(work) / "converted.png"
                    with Image.open(icon) as image:
                        image.convert("RGBA").save(output)
                    output.replace(icon)
            except Exception as exc:
                logging.getLogger("agent").warning("Modpack icon repair failed for %s: %s", icon.parent.name, exc)
        _checked.add(directory)
