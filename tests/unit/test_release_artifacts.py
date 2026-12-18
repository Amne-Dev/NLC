import base64
import json
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def test_signed_release(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from scripts import generate_release_cdc, generate_update, prepare_release
    from nlc import update_keys

    key = Ed25519PrivateKey.generate()
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    monkeypatch.setattr(update_keys, "PATCH_PUBLIC_KEY_B64", public)
    monkeypatch.setenv("NLC_UPDATE_SIGNING_PRIVATE_KEY_B64", base64.b64encode(key.private_bytes_raw()).decode())
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", "v1.2.3")
    monkeypatch.setattr(generate_update, "ROOT", tmp_path)
    monkeypatch.setattr(generate_release_cdc, "repo_root", tmp_path)
    win = tmp_path / "windows"
    linux = tmp_path / "linux"
    (win / "_nlc_runtime").mkdir(parents=True)
    linux.mkdir()
    (tmp_path / "VERSION").write_text("1.2.3")
    (tmp_path / "src/frontend").mkdir(parents=True)
    (tmp_path / "src/frontend/Cargo.toml").write_text('[package]\nversion = "1.2.3"')
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/CHANGELOG.md").write_text("## [1.2.3] - Unreleased\nNew\n## [1.2.2] - Old\nOld")
    for name in ("NyLuna.exe", "agent.exe", "NLCUpdater.exe", "libunwind.dll",
                 "_nlc_runtime/python312.dll", "NLCSetup.exe", "NLCSetup-Offline.exe",
                 "NLCUpdate-1.2.2-to-1.2.3.zip"):
        (win / name).write_bytes(name.encode())
    image = linux / "NewLauncher-1.2.3-x86_64.AppImage"
    image.write_bytes(b"AppImage")
    monkeypatch.setattr(sys, "argv", ["cdc", "--dir", str(win), "--version", "1.2.3"])
    assert generate_release_cdc.main() == 0
    for folder in (linux, win):
        monkeypatch.setattr(sys, "argv", ["update", "--dir", str(folder), "--platform", folder.name])
        generate_update.main()

    prepare_release.prepare(tmp_path, "v1.2.3")
    assert (tmp_path / "release-notes.md").read_text().strip() == "New"
    output = tmp_path / "release-assets"
    assert len(list(output.iterdir())) == 15
    output.rename(tmp_path / "first")
    image.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="Hash mismatch"):
        prepare_release.prepare(tmp_path, "v1.2.3")

    index = win / "agent.exe.cdc.json"
    data = json.loads(index.read_bytes())
    data["targetVersion"] = "1.2.4"
    index.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="signature"):
        generate_update.main()
    (win / "libunwind.dll").unlink()
    with pytest.raises(SystemExit, match="libunwind.dll"):
        generate_update.main()
