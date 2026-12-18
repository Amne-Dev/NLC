import base64
import threading
import zipfile
from unittest.mock import Mock

import pytest
import requests
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from nlc import background_update as u
from nlc import update_keys
from nlc.cdc_engine import build_cdc_index, sign_cdc_index


@pytest.fixture
def release(tmp_path, monkeypatch):
    stage = tmp_path / "stage"
    stage.mkdir()
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(
        update_keys,
        "PATCH_PUBLIC_KEY_B64",
        base64.b64encode(key.public_key().public_bytes_raw()).decode(),
    )
    files = []
    for name in ["agent.exe", "NyLuna.exe", "NLCUpdater.exe"]:
        (stage / name).write_bytes(name.encode())
        files.append(build_cdc_index(stage / name, "4.3.0"))
    manifest = {"format": 1, "platform": "windows", "version": "4.3.0", "files": files}
    sign_cdc_index(manifest, base64.b64encode(key.private_bytes_raw()).decode())
    u.atomic_json(stage / "manifest.json", manifest)
    return stage, manifest


def test_signed_release(release):
    stage, m = release
    assert u.verified(stage, "windows", "4.2.0") == m
    for platform, version in [
        ("windows", "4.3.0"),
        ("windows", "4.4.0"),
        ("linux", "4.2.0"),
    ]:
        with pytest.raises(ValueError):
            u.validate(m, platform, version)
    (stage / "agent.exe").write_bytes(b"changed")
    with pytest.raises(ValueError):
        u.verified(stage, "windows", "4.2.0")
    m["version"] = "99.0.0"
    with pytest.raises(ValueError):
        u.validate(m, "windows", "4.2.0")


@pytest.mark.parametrize("code", [206, 200, 416])
def test_download_resume_and_range_fallback(release, tmp_path, monkeypatch, code):
    stage, m = release
    entry = m["files"][0]
    data = (stage / "agent.exe").read_bytes()
    dest = tmp_path / "part"
    dest.write_bytes(data[:2])

    def response(status):
        r = requests.Response()
        r.status_code = status
        r.headers["Content-Range"] = f"bytes 0-{len(data) - 1}/{len(data)}"
        r._content_consumed = True
        r._content = data
        return r

    get = Mock(side_effect=[response(code), response(200)])
    monkeypatch.setattr(u.requests, "get", get)
    for _ in range(2):
        progress = []
        u.assemble(
            entry, None, dest, "url", lambda: None, lambda n: None, progress.append
        )
        assert sum(progress) == len(data)
        assert dest.read_bytes() == data
    assert get.call_count == (2 if code == 416 else 1)


def test_local_chunk_reuse(release, tmp_path, monkeypatch):
    stage, m = release
    get = Mock(side_effect=AssertionError)
    monkeypatch.setattr(u.requests, "get", get)
    u.assemble(
        m["files"][0],
        stage / "agent.exe",
        tmp_path / "part",
        "url",
        lambda: None,
        Mock(),
        Mock(),
    )
    get.assert_not_called()


def test_runtime_archive_swap_and_rollback(release, tmp_path):
    stage, manifest = release
    runtime = tmp_path / "_nlc_runtime"
    runtime.mkdir()
    dll = runtime / "python.dll"
    dll.write_bytes(b"previous")
    with zipfile.ZipFile(stage / "assets.zip", "w") as archive:
        archive.writestr("_nlc_runtime/python.dll", b"new")
        archive.writestr("_nlc_runtime/package/module.pyd", b"extension")
    manifest["files"].append({"filename": "assets.zip"})
    backup = stage / "backup"
    u.swap(stage, tmp_path, manifest, backup)
    assert dll.read_bytes() == b"new"
    assert (runtime / "package/module.pyd").read_bytes() == b"extension"
    u.rollback(backup, tmp_path)
    assert dll.read_bytes() == b"previous"
    assert not (runtime / "package/module.pyd").exists()


def test_rollback_on_bad_archive(release, tmp_path):
    stage, m = release
    with zipfile.ZipFile(stage / "assets.zip", "w") as z:
        z.writestr("../escape", b"bad")
    m["files"].append({"filename": "assets.zip"})
    backup = stage / "backup"
    (tmp_path / "agent.exe").write_bytes(b"old")
    with pytest.raises(ValueError):
        u.swap(stage, tmp_path, m, backup)
    u.rollback(backup, tmp_path)
    assert (tmp_path / "agent.exe").read_bytes() == b"old"
    assert not (tmp_path / "NyLuna.exe").exists()
    assert not (tmp_path.parent / "escape").exists()


def test_failed_startup_restores_previous(release, tmp_path, monkeypatch):
    stage, _ = release
    monkeypatch.setattr(u, "PLATFORM", "windows")
    (tmp_path / "NyLuna.exe").write_bytes(b"old")
    spawn = Mock()
    spawn.return_value.poll.return_value = 1
    monkeypatch.setattr(u.subprocess, "Popen", spawn)
    assert u.finish([stage, tmp_path, "4.2.0", 0, 0]) == 1
    assert spawn.call_count == 2
    assert (tmp_path / "NyLuna.exe").read_bytes() == b"old"


def test_pause_and_game_grace(tmp_path, monkeypatch):
    active = [1, 2]
    emit = Mock()
    update = u.BackgroundUpdate(
        tmp_path, emit, dict, lambda: active, lambda: False, threading.Lock()
    )
    now = [1.0]
    monkeypatch.setattr(u.time, "monotonic", lambda: now[0])
    update.phase = "ready"
    update.stage = tmp_path
    assert update.command({"op": "install"}) == {}
    assert "warning" in emit.call_args.args[1]
    active.pop()
    assert update.blocked()
    active.clear()
    update.game_ended()
    now[0] += 29
    assert update.blocked()
    now[0] += 1
    assert not update.blocked()
    update.command({"op": "pause"})
    assert update.paused
    update.command({"op": "resume"})
    assert not update.paused


def test_network_failure_is_not_current(monkeypatch):
    from agent import handle_system_check_updates

    monkeypatch.setattr(u.requests, "get", Mock(side_effect=requests.ConnectionError()))
    assert handle_system_check_updates()["status"] == "error"


def test_successful_update_needs_both_versions(release, tmp_path, monkeypatch):
    stage, _ = release
    monkeypatch.setattr(u, "PLATFORM", "windows")
    events = Mock()
    updater = u.BackgroundUpdate(
        tmp_path, events, dict, lambda: False, lambda: False, threading.Lock()
    )
    updater.version = "4.3.0"
    updater.root = tmp_path
    signal = tmp_path / "result.json"

    def restart(*args, **kwargs):
        assert (tmp_path / "agent.exe").read_bytes() == b"agent.exe"
        updater.command({"op": "start", "version": "4.2.0"})
        assert signal.exists()
        updater.command({"op": "start", "version": "4.3.0"})
        assert not signal.exists()
        return Mock()

    monkeypatch.setattr(u.subprocess, "Popen", restart)
    assert u.finish([stage, tmp_path, "4.2.0", 0, 0]) == 0
    assert updater.phase == "installed"
    assert not list(stage.glob("rollback-*"))


def test_background_download_retries_and_verifies(release, tmp_path, monkeypatch):
    stage, manifest = release
    monkeypatch.setattr(u, "PLATFORM", "windows")
    updater = u.BackgroundUpdate(
        tmp_path, Mock(), dict, lambda: False, lambda: False, threading.Lock()
    )
    updater.version = "4.2.0"
    updater.target = tmp_path
    updater.supported = True
    monkeypatch.setattr(
        u,
        "check_release",
        lambda: {
            "latest_version": "4.3.0",
            "release_notes": "",
            "update_available": True,
            "signed": True,
        },
    )
    seen = []

    def get(url, **kwargs):
        name = url.split("/")[-1]
        seen.append(name)
        if name == "nlc-windows.json":
            return Mock(content=b"signed", json=lambda: manifest)
        if name == "NyLuna.exe" and seen.count(name) == 1:
            raise requests.ConnectionError()
        response = requests.Response()
        response.status_code = 200
        response._content_consumed = True
        response._content = (stage / name).read_bytes()
        return response

    monkeypatch.setattr(u.requests, "get", get)
    monkeypatch.setattr(u.time, "sleep", lambda _: None)
    updater.run(False)
    assert updater.phase == "ready"
    assert updater.percent == 100
    assert seen.count("agent.exe") == 1
    assert seen.count("NyLuna.exe") == 2
    assert not (tmp_path / "agent.exe").exists()
    assert u.verified(updater.stage, "windows", "4.2.0") == manifest
