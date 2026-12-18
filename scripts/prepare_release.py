"""Validate downloaded Actions artifacts and stage only public release files."""

import hashlib
import json
import os
import re
import shutil
import tomllib
from pathlib import Path


def prepare(root: Path, tag: str):
    version = (root / "VERSION").read_text().strip()
    cargo = tomllib.loads((root / "src/frontend/Cargo.toml").read_text(encoding="utf-8"))
    if tag != f"v{version}" or cargo["package"]["version"] != version:
        raise ValueError("Tag, VERSION and frontend package version must agree")
    changelog = (root / "docs/CHANGELOG.md").read_text(encoding="utf-8")
    sections = re.split(r"^## ", changelog, flags=re.MULTILINE)
    section, _, notes = sections[1].partition("\n")
    if not section.startswith(f"[{version}] ") or not notes.strip():
        raise ValueError(f"Missing release notes for {tag}")

    windows = root / "windows"
    linux = root / "linux"
    patch, = windows.glob(f"NLCUpdate-*-to-{version}.zip")
    files = [patch, windows / "NLCSetup.exe", windows / "NLCSetup-Offline.exe"]
    digests = {}
    for folder, names in (
        (windows, {"NyLuna.exe", "agent.exe", "NLCUpdater.exe", "libunwind.dll", "assets.zip"}),
        (linux, {f"NewLauncher-{version}-x86_64.AppImage"}),
    ):
        manifest = folder / f"nlc-{folder.name}.json"
        data = json.loads(manifest.read_bytes())
        if data["version"] != version or data["platform"] != folder.name or not data["signature"]:
            raise ValueError(f"Invalid {manifest}")
        entries = {entry["filename"]: entry for entry in data["files"]}
        if entries.keys() != names:
            raise ValueError(f"Unexpected file set in {manifest}")
        files.append(manifest)
        for name, entry in entries.items():
            files.append(folder / name)
            digests[name] = entry["targetSha256"]

    web = windows / "release_manifest.json"
    recipe = json.loads(web.read_bytes())
    if recipe["version"] != version or recipe["assets"]["sha256"] != digests["assets.zip"]:
        raise ValueError("Web installer assets do not match update")
    files.append(web)
    for name in ("NyLuna.exe", "agent.exe", "libunwind.dll"):
        if recipe["files"][name]["sha256"] != digests[name]:
            raise ValueError(f"Web installer mismatch for {name}")
        if name.endswith(".exe"):
            index = windows / f"{name}.cdc.json"
            chunk = json.loads(index.read_bytes())
            if chunk["targetSha256"] != digests[name] or chunk["targetVersion"] != version:
                raise ValueError(f"Stale {index}")
            files.append(index)

    output = root / "release-assets"
    output.mkdir()
    checksums = []
    for path in sorted(files):
        if not path.stat().st_size:
            raise ValueError(f"Empty {path}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != digests.get(path.name, digest):
            raise ValueError(f"Hash mismatch for {path}")
        shutil.copyfile(path, output / path.name)
        checksums.append(f"{digest}  {path.name}\n")
    (output / "SHA256SUMS.txt").write_text("".join(checksums), encoding="ascii")
    (root / "release-notes.md").write_text(notes.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    prepare(Path.cwd(), os.environ["GITHUB_REF_NAME"])
